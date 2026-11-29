import os
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from .catalog import read_cart
from .security import csrf_token
from .workflow import LOCAL_ZONE, METHOD_LABELS, STATUS_LABELS

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def date_kk(value) -> str:
    if not value:
        return "–"
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc).astimezone(LOCAL_ZONE).strftime("%d.%m.%Y, %H:%M")
    return value.strftime("%d.%m.%Y")


def money(value: int | None) -> str:
    return f"{value:,} ₸".replace(",", " ") if value is not None else "–"


templates.env.filters.update(date_kk=date_kk, money=money)


def flash(request: Request, message: str) -> None:
    request.session["_flash"] = message


def render(request: Request, template: str, user=None, status_code: int = 200, **context):
    response = templates.TemplateResponse(
        request=request,
        name=template,
        status_code=status_code,
        context={
            "user": user,
            "csrf_token": csrf_token(request),
            "status_labels": STATUS_LABELS,
            "method_labels": METHOD_LABELS,
            "cart_count": sum(read_cart(request.session).values()),
            "demo_mode": os.environ.get("UY_SHEBERI_DEMO") == "1",
            "flash": request.session.pop("_flash", None),
            **context,
        },
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def form_error(error) -> str:
    item = error.errors(include_input=False, include_url=False)[0]
    message = item["msg"].removeprefix("Value error, ")
    if item["type"] == "value_error":
        return message
    field = item["loc"][0] if item["loc"] else ""
    labels = {
        "full_name": "Атыңызды жазыңыз (2–100 таңба).",
        "contact_name": "Атыңызды жазыңыз (2–100 таңба).",
        "email": "Электрондық пошта мекенжайын тексеріңіз.",
        "phone": "Телефонды +7 700 000 00 00 үлгісімен енгізіңіз.",
        "brand": "Техниканың маркасын жазыңыз (80 таңбаға дейін).",
        "model": "Модель атауы 80 таңбадан аспауы керек.",
        "description": "Ақауды 10–1200 таңбамен сипаттаңыз.",
        "method": "Қызмет көрсету түрін таңдаңыз.",
        "address": "Мекенжай 300 таңбадан аспауы керек.",
        "preferred_date": "Күнді дұрыс енгізіңіз.",
        "items": "Кемінде бір қызметті таңдаңыз.",
        "preferred_master_id": "Тізімнен қолжетімді шеберді таңдаңыз.",
        "stars": "1 мен 5 аралығында баға беріңіз.",
        "comment": "Пікірді 5–1000 таңбамен жазыңыз.",
        "code": "Өтінім нөмірін US-A1B2C3D4 үлгісімен енгізіңіз.",
    }
    return labels.get(field, "Енгізілген деректерді тексеріңіз.")
