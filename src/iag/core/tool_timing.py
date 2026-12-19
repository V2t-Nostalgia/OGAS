"""Wall times at the tool boundary and inside the native path. No request bodies."""
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

assignments = ContextVar("assignments", default=None)
cancelled = ContextVar("tool_interrupted", default=lambda: False)
current = ContextVar("tool_timing", default=None)
batch = ContextVar("python_reads", default=None)


@contextmanager
def measure(call_id, name):
    parent = current.get()
    row = {"call_id": call_id, "name": name, "start_ns": time.time_ns(), "phases": {}}
    if parent is not None:
        parent.setdefault("callbacks", []).append(row)
    token = current.set(row)
    start = time.perf_counter()
    cpu = time.thread_time()
    try:
        yield row
    finally:
        row["elapsed_ms"] = round(1000 * (time.perf_counter() - start), 3)
        row["thread_cpu_ms"] = round(1000 * (time.thread_time() - cpu), 3)
        current.reset(token)


@contextmanager
def phase(name):
    row = current.get()
    if row is None:
        yield
        return
    start = time.perf_counter_ns()
    cpu = time.thread_time_ns()
    stat = row["phases"].setdefault(name, {"start_ns": time.time_ns(), "count": 0, "ms": 0})
    try:
        yield
    finally:
        stat["count"] += 1
        stat["thread_cpu_ms"] = round(stat.get("thread_cpu_ms", 0) + (time.thread_time_ns() - cpu) / 1e6, 3)
        stat["ms"] = round(stat["ms"] + (time.perf_counter_ns() - start) / 1e6, 3)


def timed(name):
    def decorate(fn):
        @wraps(fn)
        def run(*args, **kw):
            if current.get() is None:
                return fn(*args, **kw)
            with phase(name):
                return fn(*args, **kw)
        return run
    return decorate


@contextmanager
def acquire(lock, name):
    row = current.get()
    if row is not None:
        span = {"lock": name, "queued_ns": time.time_ns(), "id": id(lock)}
        row.setdefault("locks", []).append(span)
    with phase(name):
        lock.acquire()
    try:
        if row is not None:
            span["entered_ns"] = time.time_ns()
        yield
    finally:
        if row is not None:
            span["released_ns"] = time.time_ns()
        lock.release()
