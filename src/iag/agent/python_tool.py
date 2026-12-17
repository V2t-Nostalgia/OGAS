"""Monty programs share their caller's tools. A suspended job keeps its interpreter."""
from __future__ import annotations
from iag.core.tool_timing import batch, cancelled, measure, phase

import contextvars
import sys
from pathlib import Path
import json
import threading
import time
import uuid
from dataclasses import replace

from iag.agent.tools import Tool


class Program:
    def __init__(self, code, call, tools, seconds, memory, background, scope):
        self.scope = scope
        self.id = uuid.uuid4().hex
        self.call, self.tools, self.code = call, tools, code
        self.seconds, self.memory = seconds, memory
        self.deadline = None if background else time.monotonic() + seconds
        self.state = "running"
        self.ready = threading.Event()
        self.ready.set()
        self.done = threading.Event()
        self.steps = 0
        self.orders = []
        self.current = self.value = self.error = None
        self.thread = threading.Thread(target=contextvars.copy_context().run, args=(self.run,), daemon=True)

    def stopped(self):
        return self.state in ("cancelled", "timed_out") or (
            self.deadline is not None and (time.monotonic() >= self.deadline or self.call.interrupted()))

    def check(self):
        if self.stopped():
            raise InterruptedError(self.state)

    def bind(self, tool):
        def invoke(given=None, /, **keywords):
            self.ready.wait()
            self.check()
            self.steps += 1
            self.current = tool.name
            call = replace(self.call, call_id=f"{self.call.call_id}-{self.steps}",
                           name=tool.name, interrupted=self.stopped)
            try:
                with measure(call.call_id, call.name):
                    with phase("scope"):
                        self.scope()
                    self.check()
                    if call.name in ("do_action", "fleet_plan"):
                        batch.get().clear()
                    token = cancelled.set(self.stopped)
                    try:
                        arguments = {**(given or {}), **keywords}
                        if call.name == "do_action":
                            outcome = {"action":arguments.get("action"), "status":"error",
                                       "target":arguments.get("arguments", {}), "call_id":call.call_id}
                            self.orders.append(outcome)
                            try:
                                value = tool.handler(arguments, call)
                            except Exception as error:
                                outcome["error"] = str(error)
                                raise
                        else:
                            value = tool.handler(arguments, call)
                        if call.name == "do_action" and isinstance(value, dict):
                            outcome.update(status="verified" if value.get("verified") else
                                           "accepted" if value.get("accepted") else "unconfirmed",
                                           run_id=value.get("run_id"))
                            if value.get("error"):
                                outcome["error"] = value["error"]
                    finally:
                        cancelled.reset(token)
                    self.check()
                    with phase("serialize"):
                        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
            finally:
                self.current = None
        if tool.name == "do_action":
            def submit(*args, **keywords):
                if len(args) == 2 and isinstance(args[0], str):
                    return invoke(action=args[0], arguments=args[1], **keywords)
                if len(args) == 1 and isinstance(args[0], str):
                    return invoke(action=args[0], **keywords)
                return invoke(*args, **keywords)
            return submit
        return invoke

    def run(self):
        try:
            batch.set({})
            from pydantic_monty import CollectString, Monty
            external = {t.name: self.bind(t) for t in self.tools() if t.name not in ("run_python", "python_job")}
            limits = {"max_feed_duration_secs": self.seconds, "max_memory": self.memory,
                      "max_recursion_depth": 200, "max_suspensions": 100_000, "max_total_sleep_secs": 0.0}
            printed, rendered = CollectString(max_bytes=200_000), CollectString(max_bytes=400_000)
            self.check()
            if getattr(sys, "frozen", False):
                binary = Path(sys._MEIPASS) / "monty.exe"
            else:
                from importlib.metadata import files
                binary = next((f.locate().resolve() for f in files("pydantic_monty_runtime")
                               if f.name in ("monty.exe","monty")), None)
            from contextlib import ExitStack
            with ExitStack() as stack:
                with phase("interpreter"):
                    pool = stack.enter_context(Monty(max_processes=1, binary_path=str(binary) if binary else None))
                    session = stack.enter_context(pool.checkout(
                        script_name="minister.py", limits=limits, type_check=False))
                self.check()
                session.feed_run("result = None\n" + self.code, external_lookup=external, print_callback=printed)
                self.check()
                session.feed_run("import json\nprint(json.dumps(result, ensure_ascii=False))",
                                 external_lookup=external, print_callback=rendered)
            self.value = {"result": json.loads(rendered.output.strip() or "null"), "printed": printed.output}
            if self.orders:
                self.value["orders"] = self.orders
        except Exception as error:
            self.error = error.with_traceback(None)
        finally:
            if self.state not in ("cancelled", "timed_out"):
                self.state = "failed" if self.error else "completed"
            self.tools = self.call = self.thread = self.scope = None
            self.done.set()

    def status(self):
        return dict(job_id=self.id, state=self.state, calls=self.steps, active_tool=self.current,
                    output=self.value, error=str(self.error) if self.error else None)


class PythonJobs:
    """One job table per minister conversation, independent of its chat queue."""
    def __init__(self):
        self.jobs = {}

    def control(self, args, call):
        op = args["operation"]
        if op == "list":
            return [job.status() for job in tuple(self.jobs.values())]
        job = self.jobs[args["job_id"]]
        if not job.done.is_set() and job.state != "cancelled":
            if op == "pause":
                job.ready.clear()
                job.state = "paused"
            elif op in ("resume", "cancel"):
                job.state = "running" if op == "resume" else "cancelled"
                job.ready.set()
        return job.status()

    def tool(self):
        return Tool("python_job", "Inspect, pause at a tool boundary, resume or cancel your background program. "
                    "A dispatched game order keeps its receipt.",
                    {"type": "object", "properties": {"job_id": {"type": "string"},
                     "operation": {"type": "string", "enum": ["list", "inspect", "pause", "resume", "cancel"]}},
                     "required": ["operation"], "additionalProperties": False}, self.control)


def python_tool(tools, *, seconds=120, memory_bytes=512 * 1024 * 1024, jobs=None, scope=lambda: None):
    def run(arguments, call):
        background = arguments.get("background", False)
        job = Program(str(arguments["code"]), call, tools, seconds, memory_bytes, background, scope)
        if background:
            if jobs is None:
                raise ValueError("Background jobs require a minister session")
            jobs.jobs[job.id] = job
            job.thread.start()
            return job.status()
        job.thread.start()
        while not job.done.is_set():
            remaining = job.deadline - time.monotonic()
            if remaining <= 0 or call.interrupted():
                job.state = "timed_out" if remaining <= 0 else "cancelled"
                raise TimeoutError(f"{job.state} after {job.steps} calls, active tool: {job.current}")
            job.done.wait(min(.1, remaining))
        if job.error:
            raise job.error
        return job.value

    properties = {"code": {"type": "string"}}
    if jobs is not None:
        properties["background"] = {"type": "boolean", "description": "Return a job ID immediately. Use python_job to manage it."}
    return Tool("run_python", "Run sandboxed Python with your tools as functions. Assign result or print output.",
                {"type": "object", "properties": properties, "required": ["code"], "additionalProperties": False}, run)
