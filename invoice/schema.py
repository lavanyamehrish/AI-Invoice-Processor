from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, field_validator


def no_controls(value: str) -> str:
    if not value.isprintable():
        raise ValueError("Control characters are not allowed.")
    return value


ShortText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200), AfterValidator(no_controls)
]
Money = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=3)]


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vendor_name: ShortText | None = None
    invoice_number: ShortText | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    subtotal: Money | None = None
    tax: Money | None = None
    total: Money | None = None
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] | None = None
    gstin: Annotated[str, StringConstraints(pattern=r"^[0-9A-Z]{15}$")] | None = None

    @field_validator("currency", "gstin", mode="before")
    @classmethod
    def normalize_code(cls, value):
        return value.strip().upper() if isinstance(value, str) else value


class Evidence(BaseModel):
    page: int
    source: str
    excerpt: str
    confidence: float = Field(ge=0, le=1)


class Review(BaseModel):
    fields: Fields
    approve: bool = False
    reviewer: ShortText
    version: int = Field(ge=1)
