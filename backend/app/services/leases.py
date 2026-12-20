"""Short transactions for ownership of a single agent turn."""

from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver

from app.core.db import connect


class LeaseLost(Exception):
    pass


def check_owner(conn, ctx):
    row = conn.execute(
        """SELECT 1 FROM conversation_turns t
        JOIN conversations c USING(thread_id) JOIN users u USING(user_id)
        WHERE t.turn_id=%s AND t.thread_id=%s AND c.user_id=%s
          AND u.is_active AND NOT c.is_deleted
          AND t.lease_owner=%s AND t.lease_version=%s
          AND t.status IN ('running','recovering') AND t.lease_expires_at>clock_timestamp()
        FOR UPDATE OF t""",
        (ctx.turn_id, ctx.thread_id, ctx.user_id, ctx.owner, ctx.version),
    ).fetchone()
    if not row:
        raise LeaseLost()


def renew(ctx):
    with connect(bounded=True) as conn:
        check_owner(conn, ctx)
        ctx.check_budget()
        conn.execute(
            """UPDATE conversation_turns SET updated_at=clock_timestamp(),
            elapsed_ms=GREATEST(elapsed_ms,%s),
            lease_expires_at=clock_timestamp()+interval '60 seconds' WHERE turn_id=%s""",
            (ctx.elapsed_ms(), ctx.turn_id),
        )


def expire(ctx, reason):
    # A late heartbeat must never revoke a successor's lease or reopen a draft.
    with connect(bounded=True) as conn:
        return (
            conn.execute(
                """UPDATE conversation_turns SET error_message=%s,
            elapsed_ms=GREATEST(elapsed_ms,%s),lease_expires_at=clock_timestamp()
            WHERE turn_id=%s AND lease_owner=%s AND lease_version=%s
            AND status IN ('running','recovering')""",
                (reason, ctx.elapsed_ms(), ctx.turn_id, ctx.owner, ctx.version),
            ).rowcount
            == 1
        )


class GuardedSaver(PostgresSaver):
    """Fence snapshot and intermediate writes inside the same PG transaction.

    One dedicated connection per graph invocation. PostgresSaver uses pipeline=True
    for put and put_writes. Guard every cursor, including reads, to abort stale runs.
    """

    def __init__(self, conn, ctx):
        super().__init__(conn)
        self.ctx = ctx

    @contextmanager
    def _cursor(self, *, pipeline=False):
        with self.lock, self.conn.transaction():
            check_owner(self.conn, self.ctx)
            with self.conn.cursor(binary=True) as cur:
                yield cur
