import re
from datetime import date, datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Status = Literal["new", "accepted", "in_progress", "ready", "completed", "cancelled"]
Method = Literal["home", "workshop"]
LOCAL_ZONE = ZoneInfo("Asia/Qyzylorda")


def normalize_phone(value: str) -> str:
    digits = re.sub(r"[ ()+\-]", "", value)
    if re.fullmatch(r"[78][0-9]{10}", digits):
        return "+7" + digits[1:]
    if re.fullmatch(r"[0-9]{10}", digits):
        return "+7" + digits
    raise ValueError("Телефонды +7 700 000 00 00 үлгісімен енгізіңіз.")


class FormModel(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)


class OrmModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ClientCreate(FormModel):
    full_name: str = Field(min_length=2, max_length=100)
    email: str = Field(min_length=5, max_length=254)
    phone: str = Field(min_length=10, max_length=25)
    password: str = Field(min_length=8, max_length=72)

    @field_validator("email")
    @classmethod
    def check_email(cls, value: str) -> str:
        if not re.fullmatch(r"[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+", value):
            raise ValueError("Электрондық пошта мекенжайын тексеріңіз.")
        return value.casefold()

    @field_validator("phone")
    @classmethod
    def check_phone(cls, value: str) -> str:
        return normalize_phone(value)

    @field_validator("password", mode="before")
    @classmethod
    def check_password(cls, value: str) -> str:
        if not isinstance(value, str) or not 8 <= len(value.encode("utf-8")) <= 72 or value != value.strip() or "\x00" in value:
            raise ValueError("Құпиясөз 8–72 байт болуы және шетінде бос орын болмауы керек.")
        return value


class ClientRead(OrmModel):
    id: int
    full_name: str
    email: str
    role: str


class TokenRead(BaseModel):
    access_token: str
    token_type: str = "bearer"


class CategoryRead(OrmModel):
    id: int
    slug: str
    name: str
    description: str
    icon: str


class ServiceRead(OrmModel):
    id: int
    name: str
    description: str
    price_from: int
    category: CategoryRead


class ServicePage(BaseModel):
    items: list[ServiceRead]
    total: int
    page: int
    pages: int


class RepairLineCreate(BaseModel):
    service_id: int = Field(gt=0)
    quantity: int = Field(default=1, ge=1, le=10)


class RepairCreate(FormModel):
    items: list[RepairLineCreate] = Field(min_length=1, max_length=12)
    preferred_master_id: int | None = Field(default=None, gt=0, le=2**63 - 1)
    contact_name: str = Field(min_length=2, max_length=100)
    phone: str = Field(min_length=10, max_length=25)
    brand: str = Field(min_length=1, max_length=80)
    model: str = Field(default="", max_length=80)
    description: str = Field(min_length=10, max_length=1200)
    method: Method = "workshop"
    address: str = Field(default="", max_length=300)
    preferred_date: date | None = None

    @field_validator("phone")
    @classmethod
    def check_phone(cls, value: str) -> str:
        return normalize_phone(value)

    @field_validator("preferred_date")
    @classmethod
    def check_date(cls, value: date | None) -> date | None:
        if value and value < datetime.now(LOCAL_ZONE).date():
            raise ValueError("Өткен күнді таңдауға болмайды.")
        return value

    @model_validator(mode="after")
    def check_request(self) -> "RepairCreate":
        if self.method == "home" and len(self.address) < 5:
            raise ValueError("Үйге шақыру үшін мекенжайды толық енгізіңіз.")
        if len({item.service_id for item in self.items}) != len(self.items):
            raise ValueError("Бір қызметті бір жолға біріктіріп, санын көрсетіңіз.")
        return self


class RepairLineRead(OrmModel):
    service_id: int
    service_name: str
    quantity: int
    unit_price: int


class RepairEventRead(OrmModel):
    status: Status
    note: str
    created_at: datetime


class RepairRead(OrmModel):
    code: str
    status: Status
    method: Method
    contact_name: str
    phone: str
    brand: str
    model: str
    description: str
    address: str
    preferred_date: date | None
    price_estimate: int | None
    created_at: datetime
    master_id: int | None
    preferred_master_id: int | None
    items: list[RepairLineRead]
    events: list[RepairEventRead]


class TrackCreate(FormModel):
    code: str = Field(min_length=11, max_length=11)
    phone: str = Field(min_length=10, max_length=25)

    @field_validator("code")
    @classmethod
    def check_code(cls, value: str) -> str:
        code = value.upper()
        if not re.fullmatch(r"US-[A-F0-9]{8}", code):
            raise ValueError("Өтінім нөмірін US-A1B2C3D4 үлгісімен енгізіңіз.")
        return code

    @field_validator("phone")
    @classmethod
    def check_phone(cls, value: str) -> str:
        return normalize_phone(value)


class PublicEventRead(OrmModel):
    status: Status
    created_at: datetime


class TrackRead(OrmModel):
    code: str
    status: Status
    method: Method
    created_at: datetime
    events: list[PublicEventRead]


class StaffRepairUpdate(FormModel):
    status: Status | None = None
    master_id: int | None = Field(default=None, gt=0)
    price_estimate: int | None = Field(default=None, ge=0, le=10_000_000)
    note: Annotated[str, Field(max_length=600)] = ""
