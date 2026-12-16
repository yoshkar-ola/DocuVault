from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, StringConstraints

Username = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_.-]{3,48}$")]
Role = Literal["reader", "editor", "admin"]


class Credentials(BaseModel):
    username: Username
    password: Annotated[str, StringConstraints(min_length=12, max_length=128)]


class Account(BaseModel):
    id: UUID
    username: str
    role: Role


class RoleChange(BaseModel):
    role: Literal["reader", "editor"]


class RefreshRequest(BaseModel):
    refresh_token: Annotated[str, StringConstraints(max_length=4096)]


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"


class DocumentInput(BaseModel):
    title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\x00]+$")
    ]
    category: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[^\x00]+$")
    ]
    body: Annotated[str, StringConstraints(min_length=1, max_length=250_000)]


class DocumentMetadata(BaseModel):
    id: int
    owner_id: UUID
    title: str
    category: str
    created_at: datetime
    updated_at: datetime


class Document(DocumentMetadata):
    body: str


class DocumentPage(BaseModel):
    items: list[DocumentMetadata]
    next_cursor: int | None
