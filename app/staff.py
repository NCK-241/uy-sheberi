from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, noload, selectinload
from starlette.datastructures import FormData

from .auth import current_user
from .database import get_db
from .models import Category, RepairRequest, Service, User
from .security import verify_csrf
from .views import flash, render
from .workflow import METHOD_LABELS, STATUS_LABELS, allowed_statuses, update_repair


router = APIRouter(prefix="/staff", include_in_schema=False)
DB = Annotated[Session, Depends(get_db)]
STAFF_ROLES = {"admin", "master"}
CLOSED_STATUSES = ("completed", "cancelled")
PAGE_SIZE = 15
MAX_PRICE = 10_000_000
MAX_DB_ID = 9_223_372_036_854_775_807


def staff_user(user: Annotated[User | None, Depends(current_user)]) -> User:
    if user is None:
        raise HTTPException(303, headers={"Location": "/login"})
    if user.role not in STAFF_ROLES or not user.is_active:
        raise HTTPException(403, "Бұл бөлім қызметкерлерге арналған.")
    return user


StaffUser = Annotated[User, Depends(staff_user)]


def admin_user(user: StaffUser) -> User:
    if user.role != "admin":
        raise HTTPException(403, "Каталогты тек әкімші басқарады.")
    return user


AdminUser = Annotated[User, Depends(admin_user)]


def check_form(request: Request, csrf_token: str) -> None:
    if not verify_csrf(request, csrf_token):
        raise HTTPException(403, "Пішіннің жарамдылық мерзімі аяқталды. Бетті жаңартыңыз.")


def repair_scope(query, user: User):
    if user.role == "master":
        query = query.where(RepairRequest.master_id == user.id)
    return query


def staff_repair(db: Session, user: User, code: str) -> RepairRequest:
    repair = db.scalar(repair_scope(select(RepairRequest), user).where(RepairRequest.code == code.strip().upper()).options(
        selectinload(RepairRequest.items), selectinload(RepairRequest.events),
    ))
    if repair is None:
        raise HTTPException(404, "Өтінім табылмады.")
    return repair


@router.get("")
def index(
    request: Request,
    db: DB,
    user: StaffUser,
    q: Annotated[str, Query(max_length=100)] = "",
    status: Annotated[str, Query(max_length=25)] = "",
    page: Annotated[int, Query(ge=1)] = 1,
):
    query = repair_scope(select(RepairRequest), user)
    status_query = select(RepairRequest.status, func.count()).group_by(RepairRequest.status)
    counts = {key: 0 for key in STATUS_LABELS}
    counts.update(db.execute(repair_scope(status_query, user)).all())

    search = q.strip().casefold()
    status = status if status in STATUS_LABELS else ""
    if status:
        query = query.where(RepairRequest.status == status)
    if search:
        query = query.where(or_(*(func.uy_casefold(field).contains(search, autoescape=True) for field in (
            RepairRequest.code, RepairRequest.contact_name, RepairRequest.phone, RepairRequest.brand, RepairRequest.model,
        ))))
    filtered_total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    pages = max(1, (filtered_total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages)
    start = (page - 1) * PAGE_SIZE
    sort = (RepairRequest.created_at.desc(), RepairRequest.id.desc())
    if user.role == "master":
        sort = (RepairRequest.status.in_(CLOSED_STATUSES).asc(), *sort)
    repairs = db.scalars(query.options(selectinload(RepairRequest.items), noload(RepairRequest.events))
                         .order_by(*sort)
                         .offset(start).limit(PAGE_SIZE)).all()
    if user.role == "master":
        active_repairs = [repair for repair in repairs if repair.status not in CLOSED_STATUSES]
        closed_repairs = [repair for repair in repairs if repair.status in CLOSED_STATUSES]
        return render(request, "staff_master.html", user=user, active_repairs=active_repairs,
                      closed_repairs=closed_repairs, q=q.strip(), selected_status=status,
                      statuses=STATUS_LABELS, methods=METHOD_LABELS, counts=counts,
                      filtered_total=filtered_total, page=page, pages=pages)
    return render(request, "staff.html", user=user, repairs=repairs,
                  q=q.strip(), selected_status=status, statuses=STATUS_LABELS, counts=counts,
                  total=sum(counts.values()), filtered_total=filtered_total, page=page, pages=pages)


def render_repair(request: Request, db: Session, user: User, repair: RepairRequest, *,
                  error: str | None = None, fields: FormData | None = None):
    masters = []
    preferred_master = None
    if user.role == "admin":
        masters = db.scalars(select(User).where(User.role == "master", User.is_active.is_(True))
                             .order_by(User.full_name, User.id)).all()
        preferred_master = repair.preferred_master
    events = sorted(repair.events, key=lambda item: (item.created_at, item.id), reverse=True)
    return render(request, "staff_detail.html", user=user, repair=repair, events=events,
                  masters=masters, preferred_master=preferred_master, statuses=STATUS_LABELS, methods=METHOD_LABELS,
                  choices=allowed_statuses(repair, user), max_price=MAX_PRICE,
                  error=error, fields=fields if fields is not None else {}, status_code=422 if error else 200)


@router.get("/requests/{code}")
def detail(request: Request, code: str, db: DB, user: StaffUser):
    return render_repair(request, db, user, staff_repair(db, user, code))


def optional_integer(value: str, label: str, minimum: int, maximum: int) -> int | None:
    value = value.strip()
    if not value:
        return None
    if len(value) > len(str(maximum)) or not value.isascii() or not value.isdecimal():
        raise ValueError(f"{label} бүтін сан болуы керек.")
    number = int(value)
    if not minimum <= number <= maximum:
        raise ValueError(f"{label} {minimum} мен {maximum} аралығында болуы керек.")
    return number


async def update_fields(request: Request) -> FormData:
    return await request.form()


@router.post("/requests/{code}/update")
def update_request(
    request: Request,
    code: str,
    db: DB,
    user: StaffUser,
    fields: Annotated[FormData, Depends(update_fields)],
    csrf_token: Annotated[str, Form()] = "",
    status: Annotated[str, Form(max_length=25)] = "",
    master_id: Annotated[str | None, Form(max_length=24)] = None,
    note: Annotated[str, Form(max_length=600)] = "",
    price_estimate: Annotated[str | None, Form(max_length=16)] = None,
):
    check_form(request, csrf_token)
    repair = staff_repair(db, user, code)
    try:
        new_master = repair.master_id
        if "master_id" in fields:
            selected_master = optional_integer(master_id or "", "Шебер нөмірі", 1, MAX_DB_ID)
            if user.role == "admin":
                new_master = selected_master
            elif selected_master != repair.master_id:
                raise ValueError("Шеберді тек әкімші тағайындайды.")

        price = repair.price_estimate
        if "price_estimate" in fields:
            entered_price = optional_integer(price_estimate or "", "Жөндеу бағасы", 0, MAX_PRICE)
            if entered_price is not None or user.role == "admin":
                price = entered_price
        update_repair(db, repair, user, status=status.strip() or None, master_id=new_master,
                      note=note.strip(), price_estimate=price)
    except ValueError as error:
        db.rollback()
        current_repair = staff_repair(db, user, code)
        return render_repair(request, db, user, current_repair, error=str(error), fields=fields)
    flash(request, "Өтінім жаңартылды.")
    return RedirectResponse(f"/staff/requests/{repair.code}", status_code=303)


@router.get("/catalog")
def catalog(request: Request, db: DB, user: AdminUser):
    categories = db.scalars(select(Category).order_by(Category.is_active.desc(), Category.name)).all()
    services = db.scalars(select(Service).options(joinedload(Service.category))
                         .order_by(Service.is_active.desc(), Service.name)).all()
    return render(request, "staff_catalog.html", user=user, categories=categories,
                  services=services, max_price=MAX_PRICE)


def catalog_saved(request: Request, db: Session, message: str):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Өзгеріс сақталмады. Осындай код қолданыста болуы мүмкін.") from None
    flash(request, message)
    return RedirectResponse("/staff/catalog", status_code=303)


def catalog_item(db: Session, model: type[Category] | type[Service], item_id: int):
    item = db.get(model, item_id) if 0 < item_id <= MAX_DB_ID else None
    if item is None:
        raise HTTPException(404, "Каталог жазбасы табылмады.")
    return item


NameField = Annotated[str, Form(min_length=2, max_length=120)]
DescriptionField = Annotated[str, Form(max_length=1500)]
CategoryName = Annotated[str, Form(min_length=2, max_length=100)]
CategoryDescription = Annotated[str, Form(max_length=300)]
SlugField = Annotated[str, Form(min_length=2, max_length=60, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]
IconField = Annotated[str, Form(max_length=30, pattern=r"^[a-z0-9_-]+$")]
CategoryField = Annotated[int, Form(ge=1, le=MAX_DB_ID)]
PriceField = Annotated[int, Form(ge=0, le=MAX_PRICE)]


def normalize_name(value: str) -> str:
    value = value.strip()
    if len(value) < 2:
        raise HTTPException(422, "Атау кемінде екі таңбадан тұруы керек.")
    return value


@router.post("/catalog/categories")
def create_category(request: Request, db: DB, user: AdminUser, name: CategoryName, slug: SlugField,
                    description: CategoryDescription = "", icon: IconField = "other",
                    csrf_token: Annotated[str, Form()] = ""):
    check_form(request, csrf_token)
    category = Category(name=normalize_name(name), slug=slug, description=description.strip(), icon=icon, is_active=True)
    db.add(category)
    return catalog_saved(request, db, "Санат қосылды.")


@router.post("/catalog/categories/{item_id}")
def edit_category(request: Request, db: DB, user: AdminUser, item_id: int, name: CategoryName, slug: SlugField,
                  description: CategoryDescription = "", icon: IconField = "other",
                  csrf_token: Annotated[str, Form()] = ""):
    check_form(request, csrf_token)
    category = catalog_item(db, Category, item_id)
    category.name = normalize_name(name)
    category.slug = slug
    category.description = description.strip()
    category.icon = icon
    return catalog_saved(request, db, "Санат жаңартылды.")


@router.post("/catalog/services")
def create_service(request: Request, db: DB, user: AdminUser, name: NameField,
                   category_id: CategoryField, price_from: PriceField, description: DescriptionField = "",
                   csrf_token: Annotated[str, Form()] = ""):
    check_form(request, csrf_token)
    category = catalog_item(db, Category, category_id)
    if not category.is_active:
        raise HTTPException(422, "Жаңа қызметке белсенді санатты таңдаңыз.")
    service = Service(name=normalize_name(name), category=category, description=description.strip(),
                      price_from=price_from, is_active=True)
    db.add(service)
    return catalog_saved(request, db, "Қызмет қосылды.")


@router.post("/catalog/services/{item_id}")
def edit_service(request: Request, db: DB, user: AdminUser, item_id: int, name: NameField,
                 category_id: CategoryField, price_from: PriceField, description: DescriptionField = "",
                 csrf_token: Annotated[str, Form()] = ""):
    check_form(request, csrf_token)
    service = catalog_item(db, Service, item_id)
    category = catalog_item(db, Category, category_id)
    if service.category_id != category.id and not category.is_active:
        raise HTTPException(422, "Қызметті белсенді санатқа ауыстырыңыз.")
    service.name = normalize_name(name)
    service.category = category
    service.description = description.strip()
    service.price_from = price_from
    return catalog_saved(request, db, "Қызмет жаңартылды.")


@router.post("/catalog/{collection}/{item_id}/{action}")
def change_catalog_visibility(request: Request, db: DB, user: AdminUser, collection: str,
                              item_id: int, action: str, csrf_token: Annotated[str, Form()] = ""):
    check_form(request, csrf_token)
    model = {"categories": Category, "services": Service}.get(collection)
    if model is None or action not in {"archive", "restore"}:
        raise HTTPException(404, "Каталог әрекеті табылмады.")
    item = catalog_item(db, model, item_id)
    if action == "restore" and model is Service and not item.category.is_active:
        raise HTTPException(422, "Алдымен қызметтің санатын қалпына келтіріңіз.")
    item.is_active = action == "restore"
    message = "Жазба қалпына келтірілді." if item.is_active else "Жазба мұрағатқа жіберілді."
    return catalog_saved(request, db, message)
