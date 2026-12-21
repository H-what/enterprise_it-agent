from app.core.db import connect
from app.services.leases import check_owner


def _card(row):
    return {**row, "updated_at": row["updated_at"].isoformat()}


def _find(context, ticket_id=None, category=None, active_only=False):
    filters = ["requester_id=%s"]
    params = [context.user_id]
    if ticket_id:
        filters.append("ticket_id=%s")
        params.append(ticket_id)
    if category:
        filters.append("category=%s")
        params.append(category)
    if active_only:
        filters.append("status IN ('open','in_progress')")
    with connect(bounded=True) as conn:
        context.check_budget()
        rows = conn.execute(
            """SELECT ticket_id, title, category, priority, status, updated_at, resolution,
                      (SELECT username FROM users WHERE user_id=assignee_id) AS assignee
            FROM it_ticket
            WHERE """
            + " AND ".join(filters)
            + " ORDER BY created_at DESC LIMIT 5",
            params,
        ).fetchall()
        return [_card(row) for row in rows]


def query(context, ticket_id=None, category=None):
    return _find(context, ticket_id, category)


def duplicates(context, category):
    return _find(context, category=category, active_only=True)


def commit(context, draft):
    params = {**draft, "user": context.user_id, "thread": context.thread_id}
    with connect(bounded=True) as conn:
        check_owner(conn, context)
        approved = conn.execute(
            """SELECT 1 FROM conversation_turns
            WHERE turn_id=%s AND pending_request_id=%s AND review_decision='approve'""",
            (context.turn_id, draft["request_id"]),
        ).fetchone()
        if not approved:
            raise ValueError("Unapproved ticket request")
        context.check_budget()
        conn.execute(
            """INSERT INTO it_ticket
            (request_id,requester_id,thread_id,category,title,description,priority)
            VALUES (%(request_id)s,%(user)s,%(thread)s,%(category)s,%(title)s,%(description)s,%(priority)s)
            ON CONFLICT(request_id) DO NOTHING""",
            params,
        )
        row = conn.execute(
            """SELECT ticket_id,title,category,priority,status,updated_at
            FROM it_ticket WHERE request_id=%(request_id)s AND requester_id=%(user)s
            AND thread_id=%(thread)s AND category=%(category)s AND title=%(title)s
            AND description=%(description)s AND priority=%(priority)s""",
            params,
        ).fetchone()
        if not row:
            raise ValueError("Conflicting ticket request")
        return _card(row)
