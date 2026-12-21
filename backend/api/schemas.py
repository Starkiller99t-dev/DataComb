"""Request/response models. Pydantic does the API validation; limits are explicit."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=10, max_length=128)

    @field_validator("email")
    @classmethod
    def lower(cls, v: str) -> str:
        return v.strip().lower()


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserOut(BaseModel):
    id: int
    email: str


class DatasetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    original_filename: str
    file_type: str
    size_bytes: int
    status: str
    error: str | None
    n_rows: int | None
    n_cols: int | None
    clean_stale: bool
    clean_version: int
    created_at: datetime
    updated_at: datetime


class DatasetDetail(DatasetOut):
    columns: list[dict] | None
    quality: dict | None
    schema_info: dict | None = None  # analyst-facing: column types, categorical values, date/number ranges
    summary: dict | None = None


class ChangeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    kind: str
    action: str
    row_id: int
    sheet_row: int = 0
    column: str
    old_value: str | None
    new_value: str | None
    confidence: float
    reason: str
    group_key: str | None
    status: str
    updated_at: datetime

    @model_validator(mode="after")
    def _sheet_row(self):
        self.sheet_row = self.row_id + 2  # header is row 1, data starts at row 2
        return self


class ChangePage(BaseModel):
    total: int
    items: list[ChangeOut]


class DecideIn(BaseModel):
    status: Literal["pending", "accepted", "rejected"]
    change_ids: list[int] | None = Field(default=None, max_length=5000)
    kinds: list[str] | None = Field(default=None, max_length=20)
    min_confidence: float | None = Field(default=None, ge=0, le=1)
    group_key: str | None = Field(default=None, max_length=200)
    column: str | None = Field(default=None, max_length=128)
    from_status: Literal["pending", "accepted", "rejected"] | None = None  # only touch changes currently in this state
    select_all: bool = False
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _needs_target(self):
        if not (self.change_ids or self.kinds or self.min_confidence is not None or self.group_key
                or self.column or self.select_all):
            raise ValueError("provide change_ids, a filter, or select_all=true")
        return self


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    from_status: str
    to_status: str
    actor_id: int
    note: str | None
    at: datetime


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    hints: dict[str, str] = Field(default_factory=dict, max_length=12)

    @field_validator("hints")
    @classmethod
    def short_hints(cls, v: dict[str, str]) -> dict[str, str]:
        if any(len(k) > 80 or len(x) > 120 for k, x in v.items()):
            raise ValueError("hint too long")
        return v


class PlanIn(BaseModel):
    plan: dict[str, Any]


class ReportIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    question: str = Field(default="", max_length=500)
    plan: dict[str, Any]


class ReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    dataset_id: str
    title: str
    question: str
    plan: dict
    created_at: datetime
