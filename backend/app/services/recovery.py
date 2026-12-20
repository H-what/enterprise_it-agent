"""Synchronous graph runner shared by HTTP requests and stale-turn recovery."""

import logging
from threading import Event, Thread

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.errors import GraphRecursionError
from langgraph.types import Command
from psycopg import Error as DatabaseError

from app.agent.graph import build_graph, fallback
from app.agent.state import AgentContext
from app.core.db import connect
from app.services import turns
from app.services.budget import LIMIT_MS, BudgetExceeded, TurnBudget
from app.services.leases import GuardedSaver, LeaseLost, expire, renew

log = logging.getLogger(__name__)
MAX_CLOSEOUT_ATTEMPTS = 3


def _heartbeat(ctx, stop):
    while not stop.wait(min(20, ctx.budget.remaining())):
        try:
            ctx.check_budget()
            renew(ctx)
        except BudgetExceeded:
            _expire(ctx, "BudgetExceeded")
            return
        except Exception as exc:  # noqa: BLE001 - worker boundary
            log.warning(
                "Heartbeat stopped for %s (%s)", ctx.turn_id, type(exc).__name__
            )
            return


def _expire(ctx, reason):
    try:
        expire(ctx, reason)
    except (DatabaseError, TimeoutError) as exc:
        # The old lease will expire naturally even if the database is unreachable.
        log.warning(
            "Lease expiration failed for %s (%s)", ctx.turn_id, type(exc).__name__
        )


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
    with connect(autocommit=True, bounded=True) as conn:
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


def _context(turn, budget=None):
    return AgentContext(
        user_id=turn["user_id"],
        turn_id=str(turn["turn_id"]),
        thread_id=str(turn["thread_id"]),
        owner=str(turn["lease_owner"]),
        version=turn["lease_version"],
        budget=budget,
    )


def execute(turn):
    ctx = _context(turn, TurnBudget(turn["elapsed_ms"]))
    stop = Event()
    worker = Thread(target=_heartbeat, args=(ctx, stop), daemon=True)
    worker.start()
    try:
        ctx.check_budget()
        response = _run(ctx, turn)
        ctx.check_budget()
        return turns.publish(ctx, response)
    except BudgetExceeded:
        _expire(ctx, "BudgetExceeded")
        _exhausted(ctx.turn_id)
        return turns.latest(ctx.turn_id)
    except LeaseLost:
        if ctx.budget.cancelled.is_set():
            _exhausted(ctx.turn_id)
        return turns.latest(ctx.turn_id)
    except Exception as exc:  # noqa: BLE001 - preserve retryable turn on graph failure
        # An uncertain commit must be resolved by replay under the same request ID.
        log.warning("Turn %s will retry (%s)", ctx.turn_id, type(exc).__name__)
        _expire(ctx, type(exc).__name__)
        return turns.latest(ctx.turn_id)
    finally:
        stop.set()
        worker.join(timeout=1)


def _claim_closeout(turn_id):
    # Competes with both normal claims and in-flight ticket transactions on this row.
    with connect(bounded=True) as conn:
        return conn.execute(
            """UPDATE conversation_turns t SET lease_version=lease_version+1,
            lease_owner=gen_random_uuid(),lease_expires_at=clock_timestamp()+interval '20 seconds',
            closeout_attempts=closeout_attempts+1, status='recovering'
            FROM conversations c JOIN users u USING(user_id)
            WHERE t.thread_id=c.thread_id AND t.turn_id=%s AND NOT c.is_deleted AND u.is_active
            AND (retry_count>=3 OR elapsed_ms>=%s OR closeout_attempts>0)
            AND t.status IN ('running','recovering') AND lease_expires_at<=clock_timestamp()
            RETURNING t.*,c.user_id""",
            (turn_id, LIMIT_MS),
        ).fetchone()


def _saved_response(ctx):
    # Read only. Do not build a model, resume the graph or use a previous turn's reply.
    with connect(autocommit=True, bounded=True) as conn:
        checkpoint = GuardedSaver(conn, ctx).get(
            {"configurable": {"thread_id": ctx.thread_id}}
        )
    state = checkpoint["channel_values"] if checkpoint else {}
    if state.get("turn_id") == ctx.turn_id:
        return state.get("final_response")


def _verified_ticket(ctx, request_id):
    with connect(bounded=True) as conn:
        return conn.execute(
            """SELECT ticket_id,title,category,priority,status,updated_at FROM it_ticket
            WHERE requester_id=%s AND thread_id=%s AND request_id=%s""",
            (ctx.user_id, ctx.thread_id, request_id),
        ).fetchone()


def _closeout_response(ctx, row):
    approved = row["review_decision"] == "approve"
    ticket = None
    if approved:
        reply = "建单结果待核实，请勿重复提交，请联系 IT 核实。"
        try:
            ticket = _verified_ticket(ctx, row["pending_request_id"])
        except (DatabaseError, TimeoutError) as exc:
            log.warning(
                "Ticket verification failed for %s (%s)",
                ctx.turn_id,
                type(exc).__name__,
            )
        else:
            if ticket:
                ticket["updated_at"] = ticket["updated_at"].isoformat()
                reply = f"已创建工单 {ticket['ticket_id']}，其他操作未完成。"
            else:
                reply = "本次申请未查到已创建的工单。"
    elif row["review_decision"] == "cancel":
        reply = "已取消本次建单。"
    elif row["elapsed_ms"] >= LIMIT_MS:
        reply = "本轮处理超时，请重新提问。"
    else:
        reply = "本轮恢复失败，请联系 IT 核实。"
    return {
        "reply": reply,
        "status": "partial" if ticket else "failed",
        "tickets": [ticket] if ticket else [],
        "sources": [],
    }


def _exhausted(turn_id):
    try:
        row = _claim_closeout(turn_id)
        if not row:
            return
        ctx = _context(row)
        try:
            response = _saved_response(ctx)
        except LeaseLost:
            return
        except (DatabaseError, TimeoutError, ValueError, TypeError) as exc:
            log.warning(
                "Checkpoint unavailable for %s (%s)", turn_id, type(exc).__name__
            )
            response = None
        if response:
            turns.publish(ctx, response)
        else:
            turns.publish(ctx, _closeout_response(ctx, row), failed=True)
    except (DatabaseError, TimeoutError, LeaseLost, ValueError) as exc:
        # Never send an exhausted task back to the graph. Retry only after lease expiry.
        log.warning("Closeout deferred for %s (%s)", turn_id, type(exc).__name__)


def recover_thread(thread_id=None):
    with connect(bounded=True) as conn:
        sql = """SELECT turn_id,retry_count,elapsed_ms,closeout_attempts FROM conversation_turns WHERE
            ((status='pending' AND created_at<now()-interval '5 seconds') OR
            (status IN ('running','recovering') AND lease_expires_at<=now()))"""
        if thread_id:
            sql += " AND thread_id=%s"
            params = (thread_id,)
        else:
            # Limit automatic retries. An explicit visit can retry publication after an outage.
            sql += " AND closeout_attempts<%s"
            params = (MAX_CLOSEOUT_ATTEMPTS,)
        rows = conn.execute(sql + " ORDER BY updated_at LIMIT 20", params).fetchall()
    for row in rows:
        if (
            row["retry_count"] >= 3
            or row["elapsed_ms"] >= LIMIT_MS
            or row["closeout_attempts"]
        ):
            _exhausted(row["turn_id"])
        elif claimed := turns.claim(row["turn_id"]):
            execute(claimed)


def recovery_loop(stop):
    while not stop.wait(60):
        try:
            recover_thread()
        except Exception as exc:  # noqa: BLE001 - keep scheduler alive
            log.warning("Recovery scan failed (%s)", type(exc).__name__)
