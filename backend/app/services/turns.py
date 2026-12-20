"""Transactions around user requests, approval and visible responses."""

from uuid import UUID, uuid4, uuid5

from fastapi import HTTPException
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from app.core.db import connect
from app.services.budget import LIMIT_MS
from app.services.leases import check_owner


def owned(conn, thread, user):
    if not conn.execute(
        """SELECT 1 FROM conversations
        WHERE thread_id=%s AND user_id=%s AND NOT is_deleted""",
        (thread, user),
    ).fetchone():
        raise HTTPException(404, "会话不存在")


def begin(user, thread, content, client_id):
    # Scope client keys to the authenticated employee, even on first-message retries.
    mid = uuid5(client_id, str(user)) if client_id else uuid4()
    with connect() as conn:
        if client_id:
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (str(mid),)
            )
            prior = conn.execute(
                """SELECT thread_id,turn_id,content FROM messages
                WHERE message_id=%s AND role='user'""",
                (mid,),
            ).fetchone()
            if prior:
                owned(conn, prior["thread_id"], user)
                if prior["content"] != content or (
                    thread and thread != prior["thread_id"]
                ):
                    raise HTTPException(409, "消息编号已用于其他请求")
                return prior["turn_id"], False
        if thread:
            owned(conn, thread, user)
        else:
            thread = uuid4()
            conn.execute(
                "INSERT INTO conversations(thread_id,user_id,title) VALUES (%s,%s,%s)",
                (thread, user, content[:60]),
            )
        turn = uuid4()
        try:
            conn.execute(
                """INSERT INTO conversation_turns(turn_id,thread_id,status)
                VALUES (%s,%s,'pending')""",
                (turn, thread),
            )
        except UniqueViolation as exc:
            if exc.diag.constraint_name != "uq_one_active_turn_per_thread":
                raise
            raise HTTPException(
                409,
                {
                    "code": "TURN_IN_PROGRESS",
                    "message": "请等待上一轮完成或处理待确认工单",
                },
            ) from None
        conn.execute(
            """INSERT INTO messages(message_id,thread_id,turn_id,role,content)
            VALUES (%s,%s,%s,'user',%s)""",
            (mid, thread, turn, content),
        )
        return turn, True


def claim(turn, *, confirmation=None, user=None):
    owner = uuid4()
    with connect(bounded=True) as conn:
        if confirmation:
            req = confirmation
            owned(conn, req.thread_id, user)
            current = conn.execute(
                """SELECT * FROM conversation_turns
                WHERE turn_id=%s AND thread_id=%s FOR UPDATE""",
                (turn, req.thread_id),
            ).fetchone()
            if not current or current["pending_request_id"] != req.request_id:
                raise HTTPException(409, "草稿已失效")
            if current["review_decision"] == req.action:
                return None
            if (
                current["status"] != "waiting_confirmation"
                or current["review_decision"]
            ):
                raise HTTPException(409, "该申请已处理")
            conn.execute(
                """UPDATE conversation_turns SET review_decision=%s,status='pending'
                WHERE turn_id=%s""",
                (req.action, turn),
            )
        return conn.execute(
            """UPDATE conversation_turns t
            SET status=CASE WHEN status='pending' THEN 'running' ELSE 'recovering' END,
                retry_count=retry_count+CASE WHEN status='pending' THEN 0 ELSE 1 END,
                updated_at=now(), lease_owner=%s,lease_version=lease_version+1,
                lease_expires_at=clock_timestamp()+interval '60 seconds'
            FROM conversations c JOIN users u USING(user_id)
            WHERE t.thread_id=c.thread_id AND NOT c.is_deleted AND u.is_active
            AND t.turn_id=%s AND (status='pending' OR
                (status IN ('running','recovering') AND lease_expires_at<=now()
                 AND retry_count<3 AND elapsed_ms<%s AND closeout_attempts=0))
            RETURNING t.*,c.user_id""",
            (owner, turn, LIMIT_MS),
        ).fetchone()


def latest(turn):
    # Call only after verifying the turn's owner at the API boundary.
    with connect(bounded=True) as conn:
        row = conn.execute(
            """SELECT t.thread_id,t.status,m.payload FROM conversation_turns t
            LEFT JOIN LATERAL (SELECT payload FROM messages WHERE turn_id=t.turn_id
                AND role='assistant' ORDER BY created_at DESC LIMIT 1) m ON true
            WHERE t.turn_id=%s""",
            (turn,),
        ).fetchone()
        if (
            row["status"] in ("completed", "waiting_confirmation", "failed")
            and row["payload"]
        ):
            return row["payload"]
        return {
            "thread_id": str(row["thread_id"]),
            "turn_id": str(turn),
            "status": row["status"],
            "reply": "请求处理中，请稍后刷新。",
            "tickets": [],
            "sources": [],
        }


def publish(ctx, response, *, failed=False):
    draft = response.get("confirmation")
    status = "waiting_confirmation" if draft else ("failed" if failed else "completed")
    mid = uuid5(UUID(ctx.turn_id), "draft" if draft else "result")
    payload = {
        **response,
        "turn_id": ctx.turn_id,
        "thread_id": ctx.thread_id,
        "message_id": str(mid),
    }
    with connect(bounded=True) as conn:
        check_owner(conn, ctx)
        ctx.check_budget()
        inserted = conn.execute(
            """INSERT INTO messages(message_id,thread_id,turn_id,role,content,sources,payload)
            VALUES (%s,%s,%s,'assistant',%s,%s,%s)
            ON CONFLICT(message_id) DO NOTHING RETURNING message_id""",
            (
                mid,
                ctx.thread_id,
                ctx.turn_id,
                response["reply"],
                Jsonb(response["sources"]),
                Jsonb(payload),
            ),
        ).fetchone()
        if not inserted:
            old = conn.execute(
                "SELECT payload FROM messages WHERE message_id=%s", (mid,)
            ).fetchone()
            if old["payload"] != payload:
                raise ValueError("Conflicting assistant message")
        ctx.check_budget()
        conn.execute(
            """UPDATE conversation_turns SET status=%s,updated_at=now(),
            pending_request_id=COALESCE(%s,pending_request_id),
            completed_at=CASE WHEN %s THEN NULL ELSE now() END,
            elapsed_ms=GREATEST(elapsed_ms,%s),
            lease_owner=NULL,lease_expires_at=NULL WHERE turn_id=%s""",
            (
                status,
                draft["request_id"] if draft else None,
                bool(draft),
                ctx.elapsed_ms(),
                ctx.turn_id,
            ),
        )
        conn.execute(
            "UPDATE conversations SET updated_at=now() WHERE thread_id=%s",
            (ctx.thread_id,),
        )
    return payload
