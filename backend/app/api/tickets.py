"""员工和 IT 工作台共用的工单接口。"""

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.auth import CurrentUser
from app.services import desk

router = APIRouter(prefix="/tickets", tags=["tickets"])


class Versioned(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    version: int = Field(ge=0, le=2147483647)


class Action(Versioned):
    action: Literal["claim", "close"]


class Assignment(Versioned):
    action: Literal["assign"]
    assignee_id: int = Field(ge=1, lt=2**63)


class Comment(Versioned):
    action: Literal["note", "resolve", "reopen"]
    text: str = Field(min_length=1, max_length=2000, pattern=r"^[^\x00]+$")


@router.get("")
def page(
    user: CurrentUser,
    scope: Literal["mine", "pool", "assigned", "all"] = "mine",
    status: Literal["open", "in_progress", "resolved", "closed"] | None = None,
    offset: Annotated[int, Query(ge=0, lt=2**63)] = 0,
):
    return desk.list_tickets(user, scope, status, offset)


@router.get("/assignees")
def assignees(user: CurrentUser):
    return desk.assignees(user)


@router.get("/{ticket_id}")
def detail(user: CurrentUser, ticket_id: str):
    return desk.detail(user, ticket_id)


@router.post("/{ticket_id}/actions")
def apply(
    user: CurrentUser,
    ticket_id: str,
    body: Annotated[Assignment | Comment | Action, Field(discriminator="action")],
):
    return desk.apply(user, ticket_id, **body.model_dump())
