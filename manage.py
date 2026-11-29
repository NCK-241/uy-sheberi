import argparse
import sys
from getpass import getpass

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.database import Base, SessionLocal, engine
from app.models import User
from app.schemas import ClientCreate
from app.security import hash_password


def main() -> None:
    parser = argparse.ArgumentParser(description="Үй Шебері қызметкерінің тіркелгісін жасау")
    parser.add_argument("role", choices=("admin", "master"))
    parser.add_argument("email")
    parser.add_argument("full_name")
    parser.add_argument("phone")
    args = parser.parse_args()
    password = getpass("Құпиясөз: ")
    if password != getpass("Құпиясөзді қайталаңыз: "):
        parser.error("Құпиясөздер сәйкес келмейді.")
    try:
        data = ClientCreate(
            full_name=args.full_name, email=args.email, phone=args.phone, password=password
        )
    except ValidationError as exc:
        fields = ", ".join(str(error["loc"][0]) for error in exc.errors())
        parser.error(f"Мына өрістерді тексеріңіз: {fields}")
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        if db.scalar(select(User.id).where(User.email == data.email)):
            parser.error("Осы электрондық пошта тіркелген.")
        db.add(User(
            full_name=data.full_name, email=data.email, phone=data.phone,
            password_hash=hash_password(data.password), role=args.role,
        ))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            parser.error("Тіркелгіні сақтау мүмкін болмады.")
    print(f"Тіркелгі жасалды: {data.email}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
