from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.datastructures import FormData

from .accounts import create_client
from .auth import authenticate, current_user
from .catalog import MAX_LINES, MAX_QUANTITY, active_categories, active_services, cart_lines, public_catalog, read_cart, save_cart
from .database import get_db
from .models import RepairRequest, Service, User
from .reviews import (
    ReviewConflictError, ReviewCreate, ReviewPermissionError, can_submit_review, create_review,
    get_master, get_review, list_masters, list_reviews,
)
from .schemas import ClientCreate, RepairCreate, TrackCreate
from .security import clear_auth_cookie, create_access_token, set_auth_cookie, verify_csrf
from .views import flash, form_error, render
from .workflow import allowed_statuses, can_view, create_repair, update_repair

router = APIRouter(include_in_schema=False)
Db = Annotated[Session, Depends(get_db)]
Viewer = Annotated[User | None, Depends(current_user)]


async def read_form(request: Request) -> FormData:
    return await request.form(max_files=0, max_fields=30)


FormInput = Annotated[FormData, Depends(read_form)]


def redirect(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


def form_values(form: FormData, keys: tuple[str, ...]) -> dict[str, str]:
    return {key: str(form.get(key, "")).strip() for key in keys}


def check_csrf(request: Request, form: FormData) -> None:
    token = form.get("csrf_token")
    if not isinstance(token, str) or not verify_csrf(request, token):
        raise HTTPException(403, "Бетті жаңартып, әрекетті қайталаңыз.")


def find_repair(db: Session, code: str) -> RepairRequest | None:
    return db.scalar(select(RepairRequest).where(RepairRequest.code == code.upper()))


def require_repair(request: Request, db: Session, code: str, user: User | None) -> RepairRequest:
    repair = find_repair(db, code)
    if repair and (
        (user and can_view(repair, user))
        or (
            repair.user_id is None
            and (user is None or user.role == "client")
            and request.session.get("guest_receipt") == repair.code
        )
    ):
        return repair
    raise HTTPException(404, "Өтінім табылмады.")


@router.get("/")
def home(request: Request, db: Db, user: Viewer):
    masters = list_masters(db)
    return render(
        request, "home.html", user, categories=active_categories(db),
        masters=masters[:3], reviews=list_reviews(db, limit=3),
        active_master_ids={master.id for master in masters},
    )


@router.get("/masters")
def masters_page(request: Request, db: Db, user: Viewer):
    return render(request, "masters.html", user, masters=list_masters(db))


@router.get("/masters/{master_id}")
def master_page(request: Request, master_id: int, db: Db, user: Viewer):
    master = get_master(db, master_id) if 0 < master_id < 2**63 else None
    if master is None:
        raise HTTPException(404, "Шебер табылмады.")
    return render(
        request, "master_detail.html", user, master=master,
        reviews=list_reviews(db, master_id=master_id), active_master_ids={master_id},
    )


@router.get("/reviews")
def reviews_page(request: Request, db: Db, user: Viewer):
    return render(
        request, "reviews.html", user, reviews=list_reviews(db),
        active_master_ids={master.id for master in list_masters(db)},
    )


@router.get("/services")
def services(
    request: Request, db: Db, user: Viewer,
    category: str = "", max_price: str = "", q: str = "", page: str = "1",
):
    q = q.strip()[:100]
    category = category.strip()[:60]
    price = int(max_price) if max_price.isascii() and max_price.isdigit() and len(max_price) <= 8 else None
    page_number = int(page) if page.isascii() and page.isdigit() and len(page) <= 7 else 1
    items, total, page_number, page_count = public_catalog(
        db, category=category, max_price=price, q=q, page=page_number
    )
    filters = {"category": category, "max_price": str(price) if price is not None else "", "q": q}

    def page_url(target: int) -> str:
        parameters = {key: value for key, value in filters.items() if value}
        return f"/services?{urlencode({**parameters, 'page': target})}"

    return render(
        request, "services.html", user, categories=active_categories(db), services=items, filters=filters,
        page=page_number, page_count=page_count, total=total, page_url=page_url,
    )


@router.get("/services/{service_id}")
def service_detail(request: Request, service_id: int, db: Db, user: Viewer):
    service = db.scalar(active_services().where(Service.id == service_id))
    if not service:
        raise HTTPException(404, "Қызмет табылмады.")
    return render(request, "service_detail.html", user, service=service)


@router.get("/cart")
def cart(request: Request, db: Db, user: Viewer):
    lines = cart_lines(db, request.session)
    return render(request, "cart.html", user, lines=lines, total=sum(line["subtotal"] for line in lines))


@router.post("/cart/{action}")
def change_cart(request: Request, action: str, form: FormInput, db: Db):
    check_csrf(request, form)
    if action not in {"add", "update", "remove"}:
        raise HTTPException(404)
    try:
        service_id = int(str(form.get("service_id", "")))
        quantity = int(str(form.get("quantity", "1")))
    except ValueError:
        raise HTTPException(422, "Қызмет пен санын тексеріңіз.") from None
    quantities = read_cart(request.session)
    if action == "remove":
        quantities.pop(service_id, None)
    elif not 1 <= quantity <= MAX_QUANTITY:
        flash(request, "Қызмет саны 1 мен 10 арасында болуы керек.")
        return redirect("/cart")
    elif not db.scalar(active_services().where(Service.id == service_id)):
        flash(request, "Қызмет қазір қолжетімсіз.")
        return redirect("/cart")
    elif action == "add":
        if service_id not in quantities and len(quantities) >= MAX_LINES:
            flash(request, "Тізімге 12 түрлі қызметке дейін қосуға болады.")
            return redirect("/cart")
        new_quantity = quantities.get(service_id, 0) + quantity
        if new_quantity > MAX_QUANTITY:
            flash(request, "Әр қызметті 10 ретке дейін қосуға болады.")
            return redirect("/cart")
        quantities[service_id] = new_quantity
        flash(request, "Қызмет өтінім тізіміне қосылды.")
    elif service_id in quantities:
        quantities[service_id] = quantity
    save_cart(request.session, quantities)
    return redirect("/cart")


REPAIR_FIELDS = (
    "service_id", "brand", "model", "description", "contact_name", "phone", "method", "address",
    "preferred_date", "preferred_master_id",
)


def repair_form(
    request: Request, db: Session, user: User | None, values: dict, lines: list, error: str = "",
    status_code: int = 200,
):
    return render(
        request, "request_form.html", user, status_code=status_code, values=values, error=error,
        services=list(db.scalars(active_services().order_by(Service.category_id, Service.id))),
        cart_lines=lines, masters=list_masters(db),
    )


@router.get("/requests/new")
def request_form(request: Request, db: Db, user: Viewer, service: str = "", cart: bool = False, master: str = ""):
    lines = cart_lines(db, request.session) if cart else []
    if cart and not lines:
        return redirect("/cart")
    values = {
        "service_id": service, "method": "workshop", "preferred_master_id": master,
        "contact_name": user.full_name if user else "", "phone": user.phone if user else "",
    }
    return repair_form(request, db, user, values, lines)


@router.post("/requests/new")
def submit_request(request: Request, form: FormInput, db: Db, user: Viewer):
    check_csrf(request, form)
    values = form_values(form, REPAIR_FIELDS)
    using_cart = form.get("cart") == "1"
    quantities = read_cart(request.session)
    lines = cart_lines(db, request.session) if using_cart else []
    if using_cart and not lines:
        flash(request, "Өтінім жіберу үшін тізімге қызмет қосыңыз.")
        return redirect("/cart")
    if using_cart and len(quantities) != len(lines):
        return repair_form(request, db, user, values, lines, "Тізім жаңартылды. Қалған қызметтерді тексеріңіз.", 422)
    items = [
        {"service_id": line["service"].id, "quantity": line["quantity"]} for line in lines
    ] if using_cart else [{"service_id": values["service_id"], "quantity": 1}]
    payload = dict(values)
    payload.pop("service_id")
    payload["preferred_date"] = values["preferred_date"] or None
    payload["preferred_master_id"] = values["preferred_master_id"] or None
    try:
        validated = RepairCreate(items=items, **payload)
        repair = create_repair(db, validated, user)
    except ValidationError as exc:
        return repair_form(request, db, user, values, lines, form_error(exc), 422)
    except ValueError as exc:
        return repair_form(request, db, user, values, lines, str(exc), 422)
    if using_cart:
        request.session.pop("cart", None)
    if repair.user_id is None:
        request.session["guest_receipt"] = repair.code
    return redirect(f"/requests/{repair.code}?created=1")


@router.get("/track")
def track_page(request: Request, user: Viewer):
    return render(request, "track.html", user, values={}, repair=None, error="", can_review=False)


@router.post("/track")
def track_request(request: Request, form: FormInput, db: Db, user: Viewer):
    check_csrf(request, form)
    request.session.pop("guest_review", None)
    values = form_values(form, ("code", "phone"))
    try:
        payload = TrackCreate(**values)
    except ValidationError as exc:
        return render(
            request, "track.html", user, 422, values=values, repair=None, error=form_error(exc), can_review=False,
        )
    statement = select(RepairRequest).where(
        RepairRequest.code == payload.code, RepairRequest.phone == payload.phone,
    )
    if user and user.role == "master":
        statement = statement.where(RepairRequest.master_id == user.id)
    repair = db.scalar(statement)
    verified_guest = bool(repair and repair.user_id is None and user is None)
    review_allowed = bool(
        repair and can_submit_review(repair, user, verified_guest=verified_guest) and not get_review(db, repair.id)
    )
    if review_allowed and verified_guest:
        request.session["guest_review"] = repair.code
    return render(
        request, "track.html", user, values=values, repair=repair, can_review=review_allowed,
        error="" if repair else "Осы нөмір мен телефонға сәйкес өтінім табылмады.",
    )


@router.get("/login")
def login_page(request: Request, user: Viewer):
    if user:
        return redirect("/cabinet" if user.role == "client" else "/staff")
    return render(request, "login.html", values={}, error="")


@router.post("/login")
def login(request: Request, form: FormInput, db: Db):
    check_csrf(request, form)
    values = form_values(form, ("email",))
    user = authenticate(db, values["email"], str(form.get("password", "")))
    if not user:
        return render(request, "login.html", status_code=401, values=values, error="Пошта немесе құпиясөз дұрыс емес.")
    request.session.pop("csrf_token", None)
    if user.role != "client":
        request.session.pop("guest_receipt", None)
        request.session.pop("guest_review", None)
    response = redirect("/cabinet" if user.role == "client" else "/staff")
    set_auth_cookie(response, create_access_token(user))
    return response


@router.get("/register")
def register_page(request: Request, user: Viewer):
    if user:
        return redirect("/cabinet" if user.role == "client" else "/staff")
    return render(request, "register.html", values={}, error="")


@router.post("/register")
def register(request: Request, form: FormInput, db: Db):
    check_csrf(request, form)
    values = form_values(form, ("full_name", "email", "phone"))
    try:
        payload = ClientCreate(password=str(form.get("password", "")), **values)
        user = create_client(db, payload)
    except ValidationError as exc:
        return render(request, "register.html", status_code=422, values=values, error=form_error(exc))
    except ValueError as exc:
        return render(request, "register.html", status_code=409, values=values, error=str(exc))
    request.session.pop("csrf_token", None)
    flash(request, "Тіркелгі жасалды.")
    response = redirect("/cabinet")
    set_auth_cookie(response, create_access_token(user))
    return response


@router.post("/logout")
def logout(request: Request, form: FormInput):
    check_csrf(request, form)
    request.session.clear()
    response = redirect("/")
    clear_auth_cookie(response)
    return response


@router.get("/cabinet")
def cabinet(request: Request, db: Db, user: Viewer):
    if not user:
        return redirect("/login")
    if user.role != "client":
        return redirect("/staff")
    repairs = list(db.scalars(
        select(RepairRequest).where(RepairRequest.user_id == user.id).order_by(RepairRequest.id.desc())
    ))
    return render(request, "my_requests.html", user, repairs=repairs)


@router.get("/requests/{code}")
def repair_detail(request: Request, code: str, db: Db, user: Viewer, created: bool = False):
    repair = require_repair(request, db, code, user)
    can_cancel = bool(
        user and user.role == "client" and "cancelled" in allowed_statuses(repair, user)
    )
    review = get_review(db, repair.id)
    verified_guest = request.session.get("guest_receipt") == repair.code
    return render(
        request, "request_detail.html", user, repair=repair, created=created, can_cancel=can_cancel,
        review=review, can_review=not review and can_submit_review(repair, user, verified_guest=verified_guest),
    )


def review_access(request: Request, code: str, db: Session, user: User | None) -> tuple[RepairRequest, bool]:
    repair = find_repair(db, code)
    if repair is None:
        raise HTTPException(404, "Өтінім табылмады.")
    verified_guest = repair.user_id is None and (
        (user is None and request.session.get("guest_review") == repair.code)
        or ((user is None or user.role == "client") and request.session.get("guest_receipt") == repair.code)
    )
    client_owner = user and user.role == "client" and repair.user_id == user.id
    if not verified_guest and not client_owner:
        raise HTTPException(404, "Өтінім табылмады.")
    return repair, verified_guest


@router.get("/requests/{code}/review")
def review_form(request: Request, code: str, db: Db, user: Viewer):
    repair, verified_guest = review_access(request, code, db, user)
    review = get_review(db, repair.id)
    if not review and not can_submit_review(repair, user, verified_guest=verified_guest):
        raise HTTPException(409, "Жөндеу аяқталғаннан кейін пікір қалдыра аласыз.")
    return render(request, "review_form.html", user, repair=repair, values={}, error="", review=review)


@router.post("/requests/{code}/review")
def submit_review(request: Request, code: str, form: FormInput, db: Db, user: Viewer):
    check_csrf(request, form)
    repair, verified_guest = review_access(request, code, db, user)
    values = form_values(form, ("stars", "comment"))
    try:
        payload = ReviewCreate(**values)
        create_review(db, repair, payload, user=user, verified_guest=verified_guest)
    except ValidationError as exc:
        return render(
            request, "review_form.html", user, 422, repair=repair, values=values, error=form_error(exc), review=None,
        )
    except ReviewPermissionError as exc:
        raise HTTPException(403, str(exc)) from None
    except ReviewConflictError as exc:
        return render(
            request, "review_form.html", user, 409, repair=repair, values=values, error=str(exc),
            review=get_review(db, repair.id),
        )
    flash(request, "Пікіріңіз жарияланды.")
    if repair.user_id is not None or request.session.get("guest_receipt") == repair.code:
        return redirect(f"/requests/{repair.code}")
    return redirect(f"/requests/{repair.code}/review")


@router.post("/requests/{code}/cancel")
def cancel_request(request: Request, code: str, form: FormInput, db: Db, user: Viewer):
    check_csrf(request, form)
    if not user:
        return redirect("/login")
    repair = require_repair(request, db, code, user)
    if user.role != "client" or "cancelled" not in allowed_statuses(repair, user):
        raise HTTPException(403, "Бұл өтінімнен бас тарту мүмкін емес.")
    try:
        update_repair(db, repair, user, status="cancelled", master_id=repair.master_id,
                      price_estimate=repair.price_estimate)
    except ValueError as exc:
        flash(request, str(exc))
    else:
        flash(request, "Өтінімнен бас тартылды.")
    return redirect(f"/requests/{repair.code}")
