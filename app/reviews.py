import re
from dataclasses import dataclass
from datetime import datetime
from unicodedata import normalize

from pydantic import Field, field_validator
from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import RepairRequest, Review, User
from .schemas import FormModel, OrmModel, normalize_phone


class ReviewCreate(FormModel):
    stars: int = Field(ge=1, le=5)
    comment: str = Field(min_length=5, max_length=1000)

    @field_validator("stars", mode="before")
    @classmethod
    def check_stars(cls, value):
        if isinstance(value, (bool, float)):
            raise ValueError("Бағаны 1 мен 5 аралығындағы бүтін санмен енгізіңіз.")
        return value

    @field_validator("comment")
    @classmethod
    def check_comment(cls, value: str) -> str:
        if re.search(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            raise ValueError("Пікірге электрондық пошта мекенжайын қоспаңыз.")
        for match in re.finditer(r"(?<!\w)\+?[0-9][0-9 ()\-]{8,20}[0-9](?!\w)", value):
            try:
                normalize_phone(match[0])
            except ValueError:
                continue
            raise ValueError("Пікірге телефон нөмірін қоспаңыз.")
        return value


class ReviewRead(OrmModel):
    master_id: int
    master_name: str
    reviewer_name: str
    service_names: list[str]
    stars: int
    comment: str
    created_at: datetime


class MasterRead(OrmModel):
    id: int
    full_name: str
    average_rating: float | None
    review_count: int


class MasterDetail(MasterRead):
    reviews: list[ReviewRead]


@dataclass(frozen=True)
class MasterRating:
    id: int
    full_name: str
    average_rating: float | None
    review_count: int


class ReviewPermissionError(ValueError):
    pass


class ReviewConflictError(ValueError):
    pass


def _owns_repair(repair: RepairRequest, user: User | None, *, verified_guest: bool) -> bool:
    if user is not None and (not user.is_active or user.role != "client"):
        return False
    if repair.user_id is None:
        return verified_guest
    return user is not None and repair.user_id == user.id


def can_submit_review(repair: RepairRequest, user: User | None, *, verified_guest: bool = False) -> bool:
    return (
        _owns_repair(repair, user, verified_guest=verified_guest)
        and repair.status == "completed"
        and repair.master_id is not None
    )


def get_review(db: Session, repair_id: int) -> Review | None:
    return db.scalar(select(Review).where(Review.repair_id == repair_id))


def _reviewer_display_name(name: str) -> str:
    parts = normalize("NFC", name).split(maxsplit=1)
    if parts:
        first_name = parts[0][:100]
        if first_name[0].isalpha() and all(letter.isalpha() or letter in "-'’." for letter in first_name):
            return first_name
    return "Клиент"


def create_review(
    db: Session,
    repair: RepairRequest,
    payload: ReviewCreate,
    *,
    user: User | None = None,
    verified_guest: bool = False,
) -> Review:
    duplicate_message = "Бұл өтінімге пікір қалдырылған."
    if not _owns_repair(repair, user, verified_guest=verified_guest):
        raise ReviewPermissionError("Бұл өтінімге пікір қалдыруға рұқсат жоқ.")
    master = repair.master
    if repair.status != "completed" or master is None:
        raise ReviewConflictError("Жөндеу аяқталғаннан кейін пікір қалдыра аласыз.")
    repair_id = repair.id
    if get_review(db, repair_id) is not None:
        raise ReviewConflictError(duplicate_message)
    reviewer_name = user.full_name if repair.user_id is not None and user is not None else repair.contact_name
    review = Review(
        repair_id=repair_id,
        master_id=master.id,
        master_name=master.full_name,
        reviewer_name=_reviewer_display_name(reviewer_name),
        service_names=[item.service_name for item in repair.items],
        stars=payload.stars,
        comment=payload.comment,
    )
    db.add(review)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if get_review(db, repair_id) is None:
            raise
        raise ReviewConflictError(duplicate_message) from error
    return review


def _master_ratings():
    return (
        select(User.id, User.full_name, func.round(func.avg(Review.stars), 1).label("average_rating"),
               func.count(Review.id).label("review_count"))
        .outerjoin(Review, Review.master_id == User.id)
        .where(User.role == "master", User.is_active)
        .group_by(User.id, User.full_name)
    )


def list_masters(db: Session) -> list[MasterRating]:
    rows = db.execute(_master_ratings().order_by(
        desc("average_rating").nulls_last(), desc("review_count"), func.uy_casefold(User.full_name), User.id,
    ))
    return [MasterRating(*row) for row in rows]


def get_master(db: Session, master_id: int) -> MasterRating | None:
    row = db.execute(_master_ratings().where(User.id == master_id)).one_or_none()
    return MasterRating(*row) if row is not None else None


def list_reviews(db: Session, *, master_id: int | None = None, limit: int = 20, offset: int = 0) -> list[Review]:
    statement = select(Review)
    if master_id is not None:
        statement = statement.where(Review.master_id == master_id)
    return list(db.scalars(statement.order_by(Review.created_at.desc(), Review.id.desc()).limit(limit).offset(offset)))
