"""Synchronous graph runner shared by HTTP requests and stale-turn recovery."""

import logging
from threading import Event, Thread

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.errors import GraphRecursionError
from langgraph.types import Command

from app.agent.graph import build_graph, fallback
from app.agent.state import AgentContext
from app.core.db import connect
from app.services import turns
from app.services.leases import GuardedSaver, LeaseLost, renew

log = logging.getLogger(__name__)


def _heartbeat(ctx, stop):
    while not stop.wait(20):
        try:
            renew(ctx)
        except Exception as exc:  # noqa: BLE001 - worker boundary
            log.warning(
                "Heartbeat stopped for %s (%s)", ctx.turn_id, type(exc).__name__
            )
            return


def _draft(state):
    draft = state["pending_ticket"]
    return {
        "status": "waiting_confirmation",
        "reply": "请确认工单草稿。",
        "confirmation": draft,
        "tickets": draft["duplicates"],
        "sources": [],
    }


def _run(ctx, turn):
    config = {"configurable": {"thread_id": ctx.thread_id}, "recursion_limit": 30}
    with connect(autocommit=True) as conn:
        graph = build_graph(GuardedSaver(conn, ctx))
        snapshot = graph.get_state(config)
        state = snapshot.values
        if state.get("turn_id") != ctx.turn_id:
            if turn["review_decision"]:
                raise ValueError("Approval checkpoint mismatch")
            msg = conn.execute(
                """SELECT message_id,content FROM messages
                WHERE turn_id=%s AND role='user'""",
                (ctx.turn_id,),
            ).fetchone()
            # A terminally failed turn may leave an unanswered tool call in the snapshot.
            prior = state.get("messages", [])
            closed = []
            if prior and isinstance(prior[-1], AIMessage):
                closed = [
                    ToolMessage(
                        content="该轮执行已结束，结果请重新查询", tool_call_id=c["id"]
                    )
                    for c in prior[-1].tool_calls
                ]
            data = {
                "turn_id": ctx.turn_id,
                "final_response": None,
                "messages": [
                    *closed,
                    HumanMessage(content=msg["content"], id=str(msg["message_id"])),
                ],
            }
        elif snapshot.interrupts:
            if not turn["review_decision"]:
                return _draft(state)
            data = Command(
                resume={
                    "action": turn["review_decision"],
                    "request_id": str(turn["pending_request_id"]),
                }
            )
        elif state.get("final_response"):
            return state["final_response"]
        else:
            # Continue a failed super-step without re-appending user input.
            data = None
        try:
            result = graph.invoke(data, config, context=ctx, durability="sync")
        except GraphRecursionError:
            state = graph.get_state(config).values
            if state.get("pending_ticket"):
                raise
            return fallback(state)["final_response"]
        if result.get("__interrupt__"):
            return _draft(result)
        return result["final_response"]


def execute(turn):
    ctx = AgentContext(
        user_id=turn["user_id"],
        turn_id=str(turn["turn_id"]),
        thread_id=str(turn["thread_id"]),
        owner=str(turn["lease_owner"]),
        version=turn["lease_version"],
    )
    stop = Event()
    worker = Thread(target=_heartbeat, args=(ctx, stop), daemon=True)
    worker.start()
    try:
        response = _run(ctx, turn)
        return turns.publish(ctx, response)
    except LeaseLost:
        return turns.latest(ctx.turn_id)
    except Exception as exc:  # noqa: BLE001 - preserve retryable turn on graph failure
        # An uncertain commit must be resolved by replay under the same request ID.
        log.warning("Turn %s will retry (%s)", ctx.turn_id, type(exc).__name__)
        with connect() as conn:
            conn.execute(
                """UPDATE conversation_turns SET error_message=%s,
                lease_expires_at=now() WHERE turn_id=%s AND lease_owner=%s AND lease_version=%s""",
                (type(exc).__name__, ctx.turn_id, ctx.owner, ctx.version),
            )
        return turns.latest(ctx.turn_id)
    finally:
        stop.set()
        worker.join(timeout=1)


def _exhausted(turn_id):
    # Fence the old owner before reporting failure. Check for already committed tickets.
    with connect() as conn:
        row = conn.execute(
            """UPDATE conversation_turns t SET lease_version=lease_version+1,
            lease_owner=gen_random_uuid(),lease_expires_at=now()+interval '60 seconds'
            FROM conversations c WHERE t.thread_id=c.thread_id AND turn_id=%s AND retry_count>=3
            AND status IN ('running','recovering') AND lease_expires_at<=now()
            RETURNING t.*,c.user_id""",
            (turn_id,),
        ).fetchone()
    if not row:
        return
    ctx = AgentContext(
        row["user_id"],
        str(row["thread_id"]),
        str(turn_id),
        str(row["lease_owner"]),
        row["lease_version"],
    )
    with connect() as conn:
        ticket = conn.execute(
            """SELECT ticket_id,title,status FROM it_ticket
            WHERE requester_id=%s AND request_id=%s""",
            (ctx.user_id, row["pending_request_id"]),
        ).fetchone()
    reply = "本轮恢复失败，请联系 IT 核实。"
    if ticket:
        reply = f"已创建工单 {ticket['ticket_id']}，其他操作未完成。"
    turns.publish(
        ctx,
        {
            "reply": reply,
            "status": "partial" if ticket else "failed",
            "tickets": [ticket] if ticket else [],
            "sources": [],
        },
        failed=True,
    )


def recover_thread(thread_id=None):
    with connect() as conn:
        sql = """SELECT turn_id,retry_count FROM conversation_turns WHERE
            ((status='pending' AND created_at<now()-interval '5 seconds') OR
            (status IN ('running','recovering') AND lease_expires_at<=now()))"""
        params = ()
        if thread_id:
            sql += " AND thread_id=%s"
            params = (thread_id,)
        rows = conn.execute(sql + " ORDER BY updated_at LIMIT 20", params).fetchall()
    for row in rows:
        if row["retry_count"] >= 3:
            _exhausted(row["turn_id"])
        elif claimed := turns.claim(row["turn_id"]):
            execute(claimed)


def recovery_loop(stop):
    while not stop.wait(60):
        try:
            recover_thread()
        except Exception as exc:  # noqa: BLE001 - keep scheduler alive
            log.warning("Recovery scan failed (%s)", type(exc).__name__)
