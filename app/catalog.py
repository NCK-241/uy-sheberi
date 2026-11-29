from math import ceil

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Category, Service

PAGE_SIZE = 9
MAX_LINES = 12
MAX_QUANTITY = 10


def active_categories(db: Session) -> list[Category]:
    return list(db.scalars(select(Category).where(Category.is_active).order_by(Category.id)))


def active_services():
    return select(Service).join(Service.category).where(Service.is_active, Category.is_active)


def public_catalog(
    db: Session, *, category: str = "", max_price: int | None = None, q: str = "", page: int = 1
) -> tuple[list[Service], int, int, int]:
    statement = active_services()
    if category:
        statement = statement.where(Category.slug == category)
    if max_price is not None:
        statement = statement.where(Service.price_from <= max_price)
    if q:
        q = q.casefold()
        statement = statement.where(
            func.uy_casefold(Service.name).contains(q, autoescape=True)
            | func.uy_casefold(Category.name).contains(q, autoescape=True)
        )
    total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
    page_count = max(1, ceil(total / PAGE_SIZE))
    page = min(page_count, max(1, page))
    services = list(db.scalars(
        statement.order_by(Category.id, Service.id).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)
    ))
    return services, total, page, page_count


def read_cart(session: dict) -> dict[int, int]:
    return {int(key): value for key, value in session.get("cart", {}).items()}


def cart_lines(db: Session, session: dict) -> list[dict]:
    quantities = read_cart(session)
    services = {item.id: item for item in db.scalars(active_services().where(Service.id.in_(quantities)))}
    if len(services) != len(quantities):
        save_cart(session, {key: value for key, value in quantities.items() if key in services})
    return [
        {"service": services[key], "quantity": quantity, "subtotal": services[key].price_from * quantity}
        for key, quantity in quantities.items() if key in services
    ]


def save_cart(session: dict, quantities: dict[int, int]) -> None:
    session["cart"] = {str(key): quantity for key, quantity in quantities.items()}
