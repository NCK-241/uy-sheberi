from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .accounts import create_client
from .auth import authenticate, current_user, oauth2_scheme, require_api_admin, require_api_user
from .catalog import active_categories, active_services, public_catalog
from .database import get_db
from .models import Category, RepairRequest, Service, User
from .reviews import (
    MasterDetail,
    MasterRead,
    ReviewConflictError,
    ReviewCreate,
    ReviewPermissionError,
    ReviewRead,
    create_review,
    get_master,
    list_masters,
    list_reviews,
)
from .schemas import (
    CategoryRead,
    ClientCreate,
    ClientRead,
    FormModel,
    RepairCreate,
    RepairRead,
    ServicePage,
    ServiceRead,
    StaffRepairUpdate,
    Status,
    TokenRead,
    TrackCreate,
    TrackRead,
)
from .security import create_access_token
from .workflow import can_view, create_repair, update_repair


router = APIRouter(prefix="/api/v1")
MAX_ID = 2**63 - 1
MAX_PRICE = 10_000_000
Db = Annotated[Session, Depends(get_db)]
ApiUser = Annotated[User, Depends(require_api_user)]
Viewer = Annotated[User | None, Depends(current_user)]
OAuthToken = Annotated[str | None, Depends(oauth2_scheme)]
ItemId = Annotated[int, Path(ge=1, le=MAX_ID)]
PageLimit = Annotated[int, Query(ge=1, le=100)]
PageOffset = Annotated[int, Query(ge=0, le=MAX_ID)]


def require_bearer_user(request: Request, db: Db, token: OAuthToken) -> User:
    return require_api_user(current_user(request, db, token) if token else None)


BearerUser = Annotated[User, Depends(require_bearer_user)]


def require_bearer_admin(user: BearerUser) -> User:
    return require_api_admin(user)


BearerAdmin = Annotated[User, Depends(require_bearer_admin)]


def check_client(user: User) -> None:
    if user.role != "client":
        raise HTTPException(403, "Бұл әрекет клиенттерге арналған.")


def check_staff(user: User) -> None:
    if user.role not in {"admin", "master"}:
        raise HTTPException(403, "Бұл бөлім қызметкерлерге арналған.")


@router.post("/auth/token", response_model=TokenRead, tags=["Тіркелгі"])
def issue_token(form: Annotated[OAuth2PasswordRequestForm, Depends()], db: Db, response: Response):
    user = authenticate(db, form.username, form.password)
    if user is None:
        raise HTTPException(401, "Электрондық пошта немесе құпиясөз қате.", headers={"WWW-Authenticate": "Bearer"})
    response.headers["Cache-Control"] = "no-store"
    return TokenRead(access_token=create_access_token(user))


@router.post("/auth/register", response_model=ClientRead, status_code=201, tags=["Тіркелгі"])
def register(payload: ClientCreate, db: Db):
    try:
        return create_client(db, payload)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@router.get("/auth/me", response_model=ClientRead, tags=["Тіркелгі"])
def read_profile(user: ApiUser):
    return user


@router.get("/categories", response_model=list[CategoryRead], tags=["Каталог"])
def list_categories(db: Db):
    return active_categories(db)


@router.get("/categories/{slug}", response_model=CategoryRead, tags=["Каталог"])
def get_category(slug: str, db: Db):
    category = db.scalar(select(Category).where(Category.slug == slug, Category.is_active))
    if category is None:
        raise HTTPException(404, "Санат табылмады.")
    return category


@router.get("/services", response_model=ServicePage, tags=["Каталог"])
def list_services(
    db: Db,
    category: Annotated[str, Query(max_length=60)] = "",
    q: Annotated[str, Query(max_length=100)] = "",
    max_price: Annotated[int | None, Query(ge=0, le=MAX_PRICE)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
):
    services, total, page, pages = public_catalog(db, category=category, max_price=max_price, q=q.strip(), page=page)
    return {"items": services, "total": total, "page": page, "pages": pages}


@router.get("/services/{item_id}", response_model=ServiceRead, tags=["Каталог"])
def get_service(item_id: ItemId, db: Db):
    service = db.scalar(active_services().where(Service.id == item_id))
    if service is None:
        raise HTTPException(404, "Қызмет табылмады.")
    return service


@router.post("/track", response_model=TrackRead, tags=["Өтінімдер"], openapi_extra={"security": [{}]})
def track_request(payload: TrackCreate, db: Db, response: Response, viewer: Viewer):
    statement = select(RepairRequest).where(
        RepairRequest.code == payload.code, RepairRequest.phone == payload.phone,
    )
    if viewer is not None and viewer.role == "master":
        statement = statement.where(RepairRequest.master_id == viewer.id)
    repair = db.scalar(statement)
    if repair is None:
        raise HTTPException(404, "Осы нөмір мен телефонға сәйкес өтінім табылмады.")
    response.headers["Cache-Control"] = "no-store"
    return repair


def get_visible_repair(db: Session, code: str, user: User) -> RepairRequest:
    repair = db.scalar(select(RepairRequest).where(RepairRequest.code == code.strip().upper()))
    if repair is None or not can_view(repair, user):
        raise HTTPException(404, "Өтінім табылмады.")
    return repair


def read_request_list(db: Session, statement, status: Status | None, limit: int, offset: int) -> list[RepairRequest]:
    if status is not None:
        statement = statement.where(RepairRequest.status == status)
    statement = statement.order_by(RepairRequest.created_at.desc(), RepairRequest.id.desc()).limit(limit).offset(offset)
    return list(db.scalars(statement))


@router.post("/requests", response_model=RepairRead, status_code=201, tags=["Өтінімдер"])
def submit_request(payload: RepairCreate, db: Db, user: BearerUser, response: Response):
    check_client(user)
    if any(item.service_id > MAX_ID for item in payload.items):
        raise HTTPException(422, "Тізімде қолжетімсіз қызмет бар. Қызметтерді қайта таңдаңыз.")
    try:
        repair = create_repair(db, payload, user)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    response.headers["Location"] = f"/api/v1/requests/{repair.code}"
    return repair


@router.get("/requests", response_model=list[RepairRead], tags=["Өтінімдер"])
def own_requests(db: Db, user: ApiUser, status: Status | None = None, limit: PageLimit = 50, offset: PageOffset = 0):
    check_client(user)
    statement = select(RepairRequest).where(RepairRequest.user_id == user.id)
    return read_request_list(db, statement, status, limit, offset)


@router.get("/requests/{code}", response_model=RepairRead, tags=["Өтінімдер"])
def request_detail(code: str, db: Db, user: ApiUser):
    return get_visible_repair(db, code, user)


@router.post("/requests/{code}/cancel", response_model=RepairRead, tags=["Өтінімдер"])
def cancel_request(code: str, db: Db, user: BearerUser):
    check_client(user)
    repair = get_visible_repair(db, code, user)
    try:
        return update_repair(db, repair, user, status="cancelled", master_id=repair.master_id,
                             price_estimate=repair.price_estimate)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@router.post("/requests/{code}/review", response_model=ReviewRead, status_code=201, tags=["Пікірлер"])
def submit_review(code: str, payload: ReviewCreate, db: Db, user: BearerUser):
    check_client(user)
    repair = get_visible_repair(db, code, user)
    try:
        return create_review(db, repair, payload, user=user)
    except ReviewPermissionError as error:
        raise HTTPException(403, str(error)) from error
    except ReviewConflictError as error:
        raise HTTPException(409, str(error)) from error


@router.get("/masters", response_model=list[MasterRead], tags=["Шеберлер"])
def public_masters(db: Db):
    return list_masters(db)


@router.get("/masters/{item_id}", response_model=MasterDetail, tags=["Шеберлер"])
def public_master(item_id: ItemId, db: Db):
    master = get_master(db, item_id)
    if master is None:
        raise HTTPException(404, "Шебер табылмады.")
    return MasterDetail(
        **MasterRead.model_validate(master).model_dump(),
        reviews=[ReviewRead.model_validate(review) for review in list_reviews(db, master_id=master.id)],
    )


@router.get("/reviews", response_model=list[ReviewRead], tags=["Пікірлер"])
def public_reviews(
    db: Db,
    master_id: Annotated[int | None, Query(ge=1, le=MAX_ID)] = None,
    limit: PageLimit = 20,
    offset: PageOffset = 0,
):
    return list_reviews(db, master_id=master_id, limit=limit, offset=offset)


@router.get("/staff/requests", response_model=list[RepairRead], tags=["Қызметкерлер"])
def staff_requests(db: Db, user: ApiUser, status: Status | None = None, limit: PageLimit = 50, offset: PageOffset = 0):
    check_staff(user)
    statement = select(RepairRequest)
    if user.role == "master":
        statement = statement.where(RepairRequest.master_id == user.id)
    return read_request_list(db, statement, status, limit, offset)


@router.patch("/staff/requests/{code}", response_model=RepairRead, tags=["Қызметкерлер"])
def revise_request(code: str, payload: StaffRepairUpdate, db: Db, user: BearerUser):
    check_staff(user)
    repair = get_visible_repair(db, code, user)
    new_master = payload.master_id if "master_id" in payload.model_fields_set else repair.master_id
    new_price = payload.price_estimate if "price_estimate" in payload.model_fields_set else repair.price_estimate
    if user.role != "admin" and new_master != repair.master_id:
        raise HTTPException(403, "Шеберді тек әкімші тағайындай алады.")
    if new_master is not None and new_master > MAX_ID:
        raise HTTPException(422, "Белсенді шеберді таңдаңыз.")
    try:
        return update_repair(db, repair, user, status=payload.status, master_id=new_master,
                             price_estimate=new_price, note=payload.note)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


class CategoryWrite(FormModel):
    slug: str = Field(min_length=2, max_length=60, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    name: str = Field(min_length=2, max_length=100)
    description: str = Field(default="", max_length=300)
    icon: str = Field(default="other", max_length=30, pattern=r"^[a-z0-9-]+$")
    is_active: bool = True


class ServiceWrite(FormModel):
    category_id: int = Field(ge=1, le=MAX_ID)
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=1500)
    price_from: int = Field(ge=0, le=MAX_PRICE)
    is_active: bool = True


class AdminCategoryRead(CategoryRead):
    is_active: bool


class AdminServiceRead(ServiceRead):
    category: AdminCategoryRead
    is_active: bool


def catalog_category(db: Session, item_id: int) -> Category:
    category = db.get(Category, item_id)
    if category is None:
        raise HTTPException(404, "Санат табылмады.")
    return category


def catalog_service(db: Session, item_id: int) -> Service:
    service = db.get(Service, item_id)
    if service is None:
        raise HTTPException(404, "Қызмет табылмады.")
    return service


def save_catalog(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(409, "Каталог өзгерісі сақталмады. Санат коды бұрын қолданылған болуы мүмкін.") from error


@router.get("/admin/categories", response_model=list[AdminCategoryRead], tags=["Каталогты басқару"])
def admin_categories(db: Db, _admin: BearerAdmin):
    return list(db.scalars(select(Category).order_by(Category.id)))


@router.post("/admin/categories", response_model=AdminCategoryRead, status_code=201, tags=["Каталогты басқару"])
def add_category(payload: CategoryWrite, db: Db, _admin: BearerAdmin):
    category = Category(**payload.model_dump())
    db.add(category)
    save_catalog(db)
    return category


@router.put("/admin/categories/{item_id}", response_model=AdminCategoryRead, tags=["Каталогты басқару"])
def revise_category(item_id: ItemId, payload: CategoryWrite, db: Db, _admin: BearerAdmin):
    category = catalog_category(db, item_id)
    category.slug = payload.slug
    category.name = payload.name
    category.description = payload.description
    category.icon = payload.icon
    if "is_active" in payload.model_fields_set:
        category.is_active = payload.is_active
    save_catalog(db)
    return category


@router.delete("/admin/categories/{item_id}", status_code=204, tags=["Каталогты басқару"])
def archive_category(item_id: ItemId, db: Db, _admin: BearerAdmin):
    category = catalog_category(db, item_id)
    category.is_active = False
    save_catalog(db)
    return Response(status_code=204)


@router.get("/admin/services", response_model=list[AdminServiceRead], tags=["Каталогты басқару"])
def admin_services(db: Db, _admin: BearerAdmin):
    return list(db.scalars(select(Service).order_by(Service.id)))


@router.post("/admin/services", response_model=AdminServiceRead, status_code=201, tags=["Каталогты басқару"])
def add_service(payload: ServiceWrite, db: Db, _admin: BearerAdmin):
    category = catalog_category(db, payload.category_id)
    if not category.is_active:
        raise HTTPException(422, "Жаңа қызметке белсенді санатты таңдаңыз.")
    service = Service(category=category, **payload.model_dump(exclude={"category_id"}))
    db.add(service)
    save_catalog(db)
    return service


@router.put("/admin/services/{item_id}", response_model=AdminServiceRead, tags=["Каталогты басқару"])
def revise_service(item_id: ItemId, payload: ServiceWrite, db: Db, _admin: BearerAdmin):
    service = catalog_service(db, item_id)
    category = catalog_category(db, payload.category_id)
    restoring = "is_active" in payload.model_fields_set and payload.is_active and not service.is_active
    if not category.is_active and (category.id != service.category_id or restoring):
        raise HTTPException(422, "Белсенді санатты таңдаңыз немесе осы санатты қалпына келтіріңіз.")
    service.category = category
    service.name = payload.name
    service.description = payload.description
    service.price_from = payload.price_from
    if "is_active" in payload.model_fields_set:
        service.is_active = payload.is_active
    save_catalog(db)
    return service


@router.delete("/admin/services/{item_id}", status_code=204, tags=["Каталогты басқару"])
def archive_service(item_id: ItemId, db: Db, _admin: BearerAdmin):
    service = catalog_service(db, item_id)
    service.is_active = False
    save_catalog(db)
    return Response(status_code=204)
