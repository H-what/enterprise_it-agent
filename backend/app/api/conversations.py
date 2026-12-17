"""本人会话与消息历史。"""

from datetime import datetime
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.auth import CurrentUser

router = APIRouter(prefix="/conversations")


class ConversationCreate(BaseModel):
    title: str = Field(default="新会话", max_length=128, pattern=r"^[^\x00]*$")


@router.post("")
def create_conversation(
    user: CurrentUser, body: ConversationCreate | None = None
) -> dict:
    from app.core.db import connect

    title = (body.title.strip() if body else "") or "新会话"
    with connect() as conn:
        return conn.execute(
            """INSERT INTO conversations (thread_id, user_id, title)
               VALUES (%s, %s, %s)
               RETURNING thread_id, title, created_at, updated_at""",
            (uuid4(), user["user_id"], title),
        ).fetchone()


@router.get("")
def list_conversations(user: CurrentUser) -> list[dict]:
    from app.core.db import connect

    with connect() as conn:
        return conn.execute(
            """SELECT thread_id, title, created_at, updated_at FROM conversations
               WHERE user_id = %s AND NOT is_deleted
               ORDER BY updated_at DESC, thread_id DESC""",
            (user["user_id"],),
        ).fetchall()


def _parse_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        timestamp, message_id = cursor.split("|")
        created_at = datetime.fromisoformat(timestamp)
        if created_at.tzinfo is None:
            raise ValueError
        return created_at, UUID(message_id)
    except ValueError:
        raise HTTPException(422, "无效的消息游标") from None


@router.get("/{thread_id}/messages")
def history(
    thread_id: UUID,
    background_tasks: BackgroundTasks,
    user: CurrentUser,
    cursor: str | None = Query(None, max_length=100),
    limit: int = Query(20, ge=1, le=100),
) -> dict:
    from app.core.db import connect

    sql = """SELECT message_id, thread_id, turn_id, role, content, sources, payload, created_at
             FROM messages WHERE thread_id = %s"""
    params = [thread_id]
    if cursor is not None:
        sql += " AND (created_at, message_id) < (%s, %s)"
        params.extend(_parse_cursor(cursor))
    sql += " ORDER BY created_at DESC, message_id DESC LIMIT %s"
    params.append(limit + 1)

    with connect() as conn:
        owned = conn.execute(
            """SELECT 1 FROM conversations
               WHERE thread_id = %s AND user_id = %s AND NOT is_deleted FOR SHARE""",
            (thread_id, user["user_id"]),
        ).fetchone()
        if not owned:
            raise HTTPException(404, "会话不存在")
        rows = conn.execute(sql, params).fetchall()

    from app.services.recovery import recover_thread

    background_tasks.add_task(recover_thread, str(thread_id))
    items = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        oldest = items[-1]
        next_cursor = f"{oldest['created_at'].isoformat()}|{oldest['message_id']}"
    items.reverse()
    return {"items": items, "next_cursor": next_cursor}
