"""New messages start a turn. Approval resumes the existing turn."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.api.auth import CurrentUser
from app.services import recovery, turns

router = APIRouter()


class ChatRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    message: str = Field(min_length=1, max_length=50000, pattern=r"^[^\x00]+$")
    thread_id: UUID | None = None
    client_message_id: UUID | None = None


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    thread_id: UUID
    turn_id: UUID
    request_id: UUID
    action: Literal["approve", "cancel"]


@router.post("/chat")
def chat(req: ChatRequest, user: CurrentUser):
    turn_id, created = turns.begin(
        user["user_id"], req.thread_id, req.message, req.client_message_id
    )
    if created and (turn := turns.claim(turn_id)):
        return recovery.execute(turn)
    return turns.latest(turn_id)


@router.post("/chat/confirm")
def confirm(req: Confirmation, user: CurrentUser):
    claimed = turns.claim(req.turn_id, confirmation=req, user=user["user_id"])
    return recovery.execute(claimed) if claimed else turns.latest(req.turn_id)
