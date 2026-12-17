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
    with connect() as conn:
        check_owner(conn, ctx)
        conn.execute(
            """UPDATE conversation_turns SET updated_at=now(),
            lease_expires_at=now()+interval '60 seconds' WHERE turn_id=%s""",
            (ctx.turn_id,),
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
