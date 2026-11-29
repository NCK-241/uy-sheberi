from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .auth import find_user
from .models import User
from .schemas import ClientCreate
from .security import hash_password


def create_client(db: Session, payload: ClientCreate) -> User:
    duplicate_message = "Бұл электрондық пошта бұрын тіркелген."
    if find_user(db, payload.email) is not None:
        raise ValueError(duplicate_message)

    user = User(
        full_name=payload.full_name,
        email=payload.email,
        phone=payload.phone,
        password_hash=hash_password(payload.password),
        role="client",
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if find_user(db, payload.email) is None:
            raise
        raise ValueError(duplicate_message) from error
    return user
