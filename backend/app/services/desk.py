"""工单查询、操作权限及状态流转。"""

from fastapi import HTTPException

from app.core.db import connect

_SUMMARY = """t.ticket_id, t.title, t.category, t.priority, t.status, t.version,
    t.requester_id, r.username AS requester, t.assignee_id, a.username AS assignee,
    t.created_at, t.updated_at"""
_TABLE = """FROM it_ticket t JOIN users r ON r.user_id=t.requester_id
    LEFT JOIN users a ON a.user_id=t.assignee_id"""
_STAFF = "is_active AND role IN ('it','admin')"


def _staff(user):
    return user["role"] in ("it", "admin")


def _require(allowed):
    if not allowed:
        raise HTTPException(403, "无权执行该操作")


def assignees(user):
    _require(user["role"] == "admin")
    with connect(bounded=True) as conn:
        return conn.execute(
            f"SELECT user_id, username FROM users WHERE {_STAFF} ORDER BY username"
        ).fetchall()


def list_tickets(user, scope, status, offset):
    _require(scope == "mine" or _staff(user))
    where = {
        "mine": "t.requester_id=%(uid)s",
        "pool": "t.status='open'",
        "assigned": "t.assignee_id=%(uid)s AND t.status='in_progress'",
        "all": "TRUE",
    }[scope]
    params = {"uid": user["user_id"], "status": status, "offset": offset}
    with connect(bounded=True) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        counts = conn.execute(
            f"SELECT status,count(*) AS n FROM it_ticket t WHERE {where} GROUP BY status",
            params,
        ).fetchall()
        if status:
            where += " AND t.status=%(status)s"
        items = conn.execute(
            f"""SELECT {_SUMMARY} {_TABLE} WHERE {where}
            ORDER BY t.updated_at DESC,t.ticket_id DESC LIMIT 20 OFFSET %(offset)s""",
            params,
        ).fetchall()
        return {"items": items, "counts": {r["status"]: r["n"] for r in counts}}


def _read(conn, user, ticket_id, *, writing=False):
    lock = "FOR UPDATE OF t" if writing else "FOR SHARE OF t"
    row = conn.execute(
        f"""SELECT {_SUMMARY}, t.description, t.resolution, t.resolved_at, t.closed_at
        {_TABLE} WHERE t.ticket_id=%s AND (%s OR t.requester_id=%s) {lock}""",
        (ticket_id, _staff(user), user["user_id"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "未找到工单")
    return row


def _detail(conn, user, ticket_id):
    row = _read(conn, user, ticket_id)
    row["events"] = conn.execute(
        """SELECT e.version, e.action, e.from_status, e.to_status, e.text, e.created_at,
                  u.username AS actor, a.username AS assignee
           FROM it_ticket_event e JOIN users u ON u.user_id=e.actor_id
           LEFT JOIN users a ON a.user_id=e.assignee_id
           WHERE e.ticket_id=%s ORDER BY e.version""",
        (ticket_id,),
    ).fetchall()
    return row


def detail(user, ticket_id):
    with connect(bounded=True) as conn:
        return _detail(conn, user, ticket_id)


def _active(conn, uid):
    return conn.execute(
        f"SELECT 1 FROM users WHERE user_id=%s AND {_STAFF} FOR SHARE", (uid,)
    ).fetchone()


def _transition(conn, user, row, action, target):
    uid, current = user["user_id"], row["assignee_id"]
    if action in ("close", "reopen"):
        _require(row["requester_id"] == uid)
    elif action == "assign":
        _require(user["role"] == "admin")
    else:
        _require(_staff(user))
        if action in ("note", "resolve"):
            _require(current == uid)

    allowed = {
        "open": ("claim", "assign"),
        "in_progress": ("assign", "note", "resolve"),
        "resolved": ("close", "reopen"),
        "closed": (),
    }
    if action not in allowed[row["status"]]:
        raise HTTPException(409, "当前状态不支持该操作，请刷新工单")
    if action == "claim":
        return "in_progress", uid
    if action == "assign":
        if current == target or not _active(conn, target):
            raise HTTPException(422, "请选择其他有效的 IT 处理人")
        return "in_progress", target
    if action == "reopen" and not _active(conn, current):
        return "open", None
    return {
        "note": "in_progress",
        "resolve": "resolved",
        "reopen": "in_progress",
        "close": "closed",
    }[action], current


def apply(user, ticket_id, action, version, assignee_id=None, text=None):
    with connect(bounded=True) as conn:
        row = _read(conn, user, ticket_id, writing=True)
        if row["version"] != version:
            raise HTTPException(409, "工单已被更新，请刷新后再操作")
        status, assignee = _transition(conn, user, row, action, assignee_id)
        updated = conn.execute(
            """UPDATE it_ticket SET status=%(status)s, assignee_id=%(assignee)s,
               version=version+1, updated_at=statement_timestamp(),
               resolution=CASE WHEN %(action)s='resolve' THEN %(text)s
                               WHEN %(action)s='reopen' THEN NULL ELSE resolution END,
               resolved_at=CASE WHEN %(action)s='resolve' THEN statement_timestamp()
                               WHEN %(action)s='reopen' THEN NULL ELSE resolved_at END,
               closed_at=CASE WHEN %(action)s='close' THEN statement_timestamp() ELSE closed_at END
               WHERE ticket_id=%(id)s RETURNING version, updated_at""",
            {
                "status": status,
                "assignee": assignee,
                "id": ticket_id,
                "action": action,
                "text": text,
            },
        ).fetchone()
        conn.execute(
            """INSERT INTO it_ticket_event
               (ticket_id,version,actor_id,action,from_status,to_status,assignee_id,text,created_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                ticket_id,
                updated["version"],
                user["user_id"],
                action,
                row["status"],
                status,
                assignee,
                text,
                updated["updated_at"],
            ),
        )
        return _detail(conn, user, ticket_id)
