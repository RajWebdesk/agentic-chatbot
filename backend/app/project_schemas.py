"""Request and response shapes for the project management API (Phase 6)."""

import re
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool, StringConstraints

from app.validators import reject_nul

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _check_email(value: str) -> str:
    if not _EMAIL.match(value):
        raise ValueError("Enter a valid email address")
    return value


def _text(max_length: int, *, min_length: int = 1) -> object:
    return Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=min_length, max_length=max_length),
        AfterValidator(reject_nul),
    ]


ProjectName = _text(200)
SettingsEmail = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=3, max_length=254),
    AfterValidator(reject_nul),
    AfterValidator(_check_email),
]


class SettingsIn(BaseModel):
    """Settings that may be set. Unknown fields are refused. In an update, only fields that are SENT change;
    sending null clears a setting back to the platform default."""

    model_config = ConfigDict(extra="forbid")

    business_name: _text(200) | None = None
    support_email: SettingsEmail | None = None
    chatbot_name: _text(80) | None = None
    greeting: _text(500) | None = None
    project_instructions: _text(2000) | None = None
    ai_temperature: float | None = Field(default=None, ge=0, le=2)
    ai_top_p: float | None = Field(default=None, gt=0, le=1)
    knowledge_similarity_cutoff: float | None = Field(default=None, ge=0, le=1)
    knowledge_top_k: int | None = Field(default=None, ge=1, le=20)
    # Switches: true or false only (null is refused). Both are off until the merchant turns them on.
    enable_order_tools: StrictBool = False
    enable_cart_tools: StrictBool = False


class SettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    business_name: str | None
    support_email: str | None
    chatbot_name: str | None
    greeting: str | None
    project_instructions: str | None
    ai_temperature: float | None
    ai_top_p: float | None
    knowledge_similarity_cutoff: float | None
    knowledge_top_k: int | None
    enable_order_tools: bool
    enable_cart_tools: bool
    updated_at: datetime


class OriginOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    origin: str
    created_at: datetime


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ProjectName
    settings: SettingsIn | None = None


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: ProjectName | None = None
    status: Literal["active", "suspended"] | None = None


class OriginCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    origin: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300), AfterValidator(reject_nul)]


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    public_widget_id: str
    status: str
    created_at: datetime
    updated_at: datetime


class ProjectDetail(ProjectOut):
    settings: SettingsOut
    origins: list[OriginOut]
    my_role: str  # the caller's role in this project


class ProjectListItem(ProjectOut):
    my_role: str


class ProjectList(BaseModel):
    """Only the projects the caller is a member of."""

    projects: list[ProjectListItem]


Role = Literal["owner", "admin", "staff"]


class MemberCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID
    role: Role


class MemberUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Role


class MemberOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID
    role: str
    created_at: datetime
    email: str | None = None  # known only for people who signed in through Neon Auth


class MemberList(BaseModel):
    members: list[MemberOut]


class InviteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: SettingsEmail
    role: Role


class InviteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    role: str
    created_at: datetime
    expires_at: datetime


class InviteList(BaseModel):
    invites: list[InviteOut]
