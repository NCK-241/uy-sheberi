import os
from collections.abc import Iterator
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from sqlalchemy import URL, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


PROJECT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("UY_SHEBERI_DATA") or PROJECT_DIR / "data").expanduser().resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "uy-sheberi.sqlite3"
DEMO_DB_PATH = PROJECT_DIR / "demo" / "uy-sheberi.sqlite3"

engine = create_engine(
    URL.create("sqlite+pysqlite", database=str(DB_PATH)),
    connect_args={"check_same_thread": False, "timeout": 15},
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@event.listens_for(engine, "connect")
def configure_connection(connection, _connection_record) -> None:
    connection.execute("PRAGMA foreign_keys=ON")
    connection.create_function(
        "uy_casefold", 1, lambda value: value.casefold() if isinstance(value, str) else "",
        deterministic=True,
    )


class Base(DeclarativeBase):
    pass


def initialize_schema() -> None:
    install_demo_database()
    with engine.begin() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        Base.metadata.create_all(connection)
        columns = connection.exec_driver_sql("PRAGMA table_info(repair_requests)").all()
        if "preferred_master_id" not in {column.name for column in columns}:
            connection.exec_driver_sql(
                "ALTER TABLE repair_requests ADD COLUMN preferred_master_id INTEGER REFERENCES users(id)"
            )


def install_demo_database() -> None:
    if os.environ.get("UY_SHEBERI_DEMO") != "1" or DB_PATH.exists() or not DEMO_DB_PATH.is_file():
        return
    with TemporaryDirectory(dir=DATA_DIR) as directory:
        staged = Path(directory) / DB_PATH.name
        copyfile(DEMO_DB_PATH, staged)
        try:
            if os.name == "nt":
                staged.rename(DB_PATH)
            else:
                DB_PATH.hardlink_to(staged)
        except FileExistsError:
            pass


def get_db() -> Iterator[Session]:
    with SessionLocal() as db:
        yield db
