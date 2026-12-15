"""Group independent psycopg SELECT helpers on one request-local connection."""
from contextvars import copy_context
from contextlib import nullcontext

import psycopg
from greenlet import greenlet, getcurrent


class _Cursor(psycopg.Cursor):
    def execute(self, query, params=None, **kwargs):
        super().execute(query, params, **kwargs)
        # The scheduler submits the other reads before any helper fetches.
        getcurrent().parent.switch()
        return self


class _Reads:
    def __init__(self, conn):
        self.conn = conn

    def cursor(self):
        return _Cursor(self.conn)

    def execute(self, sql, params=None):
        return self.cursor().execute(sql, params)


def together(conn, *reads):
    """Run independent, read-only functions in order, batching each SQL round.

    Cursors, transactions, roles and Flask context stay on the caller thread.
    Use only for side-effect-free reads. Writes and dependent decisions belong
    outside the group. Exceptions propagate to the enclosing transaction.
    """
    nested = isinstance(conn, _Reads)
    if len(reads) < 2 or (not nested and (not isinstance(conn, psycopg.Connection)
            or not psycopg.Pipeline.is_supported() or conn.pgconn.pipeline_status)):
        return tuple(read(conn) for read in reads)
    proxy = conn if nested else _Reads(conn)
    tasks = [greenlet(fn) for fn in reads]
    results = [None] * len(tasks)
    # Nested groups share their caller's pipeline. Yield one complete batch
    # to the parent scheduler before resuming any child that needs results.
    with (nullcontext() if nested else conn.pipeline()) as pipe:
        waiting = []
        try:
            for i, job in enumerate(tasks):
                job.gr_context = copy_context()
                results[i] = job.switch(proxy)
                if not job.dead:
                    waiting.append(i)
            while waiting:
                if nested:
                    getcurrent().parent.switch()
                else:
                    pipe.sync()
                current, waiting = waiting, []
                for i in current:
                    results[i] = tasks[i].switch()
                    if not tasks[i].dead:
                        waiting.append(i)
        finally:
            for job in tasks:
                if not job.dead and job:
                    job.throw()
    return tuple(results)
