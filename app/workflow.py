from secrets import token_hex
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .models import RepairEvent, RepairLine, RepairRequest, Service, User, utc_now
from .schemas import RepairCreate

LOCAL_ZONE = ZoneInfo("Asia/Qyzylorda")
STATUS_LABELS = {
    "new": "Жаңа",
    "accepted": "Қабылданды",
    "in_progress": "Жөнделіп жатыр",
    "ready": "Дайын",
    "completed": "Аяқталды",
    "cancelled": "Бас тартылды",
}
METHOD_LABELS = {"home": "Үйге шебер шақыру", "workshop": "Шеберханаға жеткізу"}
NEXT_STATUS = {
    "new": "accepted",
    "accepted": "in_progress",
    "in_progress": "ready",
    "ready": "completed",
}


def allowed_statuses(repair: RepairRequest, user: User) -> tuple[str, ...]:
    next_status = NEXT_STATUS.get(repair.status)
    if not next_status:
        return ()
    if user.role == "admin":
        return next_status, "cancelled"
    if user.role == "master" and repair.master_id == user.id and repair.status != "new":
        return (next_status,)
    if user.role == "client" and repair.user_id == user.id and repair.status in {"new", "accepted"}:
        return ("cancelled",)
    return ()


def can_view(repair: RepairRequest, user: User) -> bool:
    return (
        user.role == "admin"
        or (user.role == "master" and repair.master_id == user.id)
        or (user.role == "client" and repair.user_id == user.id)
    )


def create_repair(db: Session, payload: RepairCreate, user: User | None) -> RepairRequest:
    service_ids = [item.service_id for item in payload.items]
    available = db.scalars(
        select(Service)
        .where(Service.id.in_(service_ids), Service.is_active, Service.category.has(is_active=True))
    )
    services = {service.id: service for service in available}
    if len(services) != len(service_ids):
        raise ValueError("Тізімде қолжетімсіз қызмет бар. Қызметтерді қайта таңдаңыз.")
    if payload.preferred_master_id and not db.scalar(
        select(User.id).where(User.id == payload.preferred_master_id, User.role == "master", User.is_active)
    ):
        raise ValueError("Бұл шебер қазір қолжетімсіз. Басқа шеберді таңдаңыз.")
    now = utc_now()
    values = payload.model_dump(exclude={"items"})
    if values["method"] == "workshop":
        values["address"] = ""
    repair = RepairRequest(
        code=f"US-{token_hex(4).upper()}",
        user_id=user.id if user and user.role == "client" else None,
        **values,
    )
    repair.items = [
        RepairLine(
            service_id=item.service_id,
            service_name=services[item.service_id].name,
            quantity=item.quantity,
            unit_price=services[item.service_id].price_from,
        )
        for item in payload.items
    ]
    repair.events.append(RepairEvent(
        status="new", note="Өтінім жіберілді.", actor_id=repair.user_id, created_at=now
    ))
    db.add(repair)
    db.commit()
    return repair


def update_repair(
    db: Session,
    repair: RepairRequest,
    user: User,
    *,
    status: str | None,
    master_id: int | None,
    note: str = "",
    price_estimate: int | None,
) -> RepairRequest:
    if not can_view(repair, user):
        raise ValueError("Бұл өтінімді өзгертуге рұқсат жоқ.")
    if repair.status in {"completed", "cancelled"}:
        raise ValueError("Жабылған өтінімді өзгертуге болмайды.")
    status = status or repair.status
    note = note.strip()
    if status != repair.status and status not in allowed_statuses(repair, user):
        raise ValueError("Өтінімді осы мәртебеге ауыстыру мүмкін емес.")
    if user.role != "admin" and master_id != repair.master_id:
        raise ValueError("Шеберді тек әкімші тағайындай алады.")
    if user.role == "client" and (
        status != "cancelled" or price_estimate != repair.price_estimate or note
    ):
        raise ValueError("Клиент өтінімнен бас тарта алады.")
    if price_estimate is not None and not 0 <= price_estimate <= 10_000_000:
        raise ValueError("Баға 0 мен 10 000 000 теңгенің аралығында болуы керек.")
    if len(note) > 600:
        raise ValueError("Жазба 600 таңбадан аспауы керек.")
    if status in {"accepted", "in_progress", "ready", "completed"} and master_id is None:
        raise ValueError("Алдымен өтінімге шебер тағайындаңыз.")
    details = [note] if note else []
    if master_id != repair.master_id:
        master = db.get(User, master_id) if master_id else None
        if master_id is not None and (not master or master.role != "master" or not master.is_active):
            raise ValueError("Белсенді шеберді таңдаңыз.")
        details.append(f"Шебер тағайындалды: {master.full_name}." if master else "Шебер алынып тасталды.")
    if price_estimate != repair.price_estimate:
        details.append(
            f"Жөндеу бағасы: {price_estimate:,} ₸.".replace(",", " ")
            if price_estimate is not None else "Жөндеу бағасы алынып тасталды."
        )
    if status == repair.status and not details:
        return repair
    version = repair.version
    result = db.execute(
        update(RepairRequest)
        .where(RepairRequest.id == repair.id, RepairRequest.version == version)
        .values(status=status, master_id=master_id, price_estimate=price_estimate, version=version + 1)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.rollback()
        raise ValueError("Өтінім жаңартылды. Бетті қайта ашып, өзгерісті қайталаңыз.")
    db.add(RepairEvent(
        repair_id=repair.id, actor_id=user.id, status=status,
        note=" ".join(details)[:600] or f"Мәртебе өзгерді: {STATUS_LABELS[status]}.",
    ))
    db.commit()
    db.refresh(repair)
    return repair
