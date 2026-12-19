"""Monty programs share their caller's tools. A suspended job keeps its interpreter."""
from __future__ import annotations
from iag.core.tool_timing import batch, cancelled, measure, phase

import ast
import contextvars
import sys
from pathlib import Path
import json
import threading
import time
import uuid
from dataclasses import replace

from iag.agent.tools import Tool


def monty_source(code: str) -> str:
    """Monty materializes generator expressions. Restore the iterator expected by next()."""
    if "next" not in code:
        return code
    tree = ast.parse(code)
    changed = False
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "next"
                and node.args and isinstance(node.args[0], ast.GeneratorExp)):
            node.args[0] = ast.Call(func=ast.Name(id="iter", ctx=ast.Load()), args=[node.args[0]], keywords=[])
            changed = True
    return ast.unparse(tree) if changed else code


class PartialExecution(ValueError):
    """A later failure cannot roll back orders the game already accepted."""

    def __init__(self, job):
        self.orders = job.receipts()
        self.reason = str(job.error)
        posted = [o["run_id"] for o in self.orders if o.get("run_id") and o["status"] in ("accepted", "verified")]
        super().__init__(f"{self.reason}. Already posted ({len(posted)}): {', '.join(posted)}")


class ProgramTimeout(TimeoutError):
    def __init__(self, job):
        self.job = job
        super().__init__(f"{job.state} after {job.steps} calls, active tool: {job.current}, "
                         f"job_id={job.id}, orders={job.receipts()}")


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
            self.current = self.last_tool = tool.name
            call = replace(self.call, call_id=f"{self.call.call_id}-{self.steps}",
                           name=tool.name, interrupted=self.stopped)
            try:
                with measure(call.call_id, call.name):
                    with phase("scope"):
                        self.scope()
                    self.check()
                    token = cancelled.set(self.stopped)
                    try:
                        if given is not None and not isinstance(given, dict):
                            fields = {"fleet_plan":"op", "observe_empire":"domain", "list_actions":"search"}
                            if isinstance(given, str) and tool.name in fields and fields[tool.name] not in keywords:
                                given = {fields[tool.name]: given}
                            else:
                                params = tool.parameters.get("properties", {})
                                sig = ", ".join(f"{name}=..." for name in params)
                                raise TypeError(f"Use keyword arguments: {tool.name}({sig})")
                        arguments = {**(given or {}), **keywords}
                        if ((call.name == "fleet_plan" and arguments.get("op") != "list")
                                or (call.name == "do_action" and not tool.prepare_from_batch)):
                            batch.get().clear()
                        if call.name == "do_action":
                            outcome = {"action":arguments.get("action"), "status":"pending",
                                       "target":arguments.get("arguments", {}), "call_id":call.call_id}
                            self.orders.append(outcome)
                            try:
                                value = tool.handler(arguments, call)
                            except Exception as error:
                                outcome.update(status=getattr(error, "order_status", "error"), error=str(error))
                                raise
                        else:
                            value = tool.handler(arguments, call)
                        if call.name == "do_action" and isinstance(value, dict):
                            evidence = value.get("evidence") or {}
                            if evidence.get("offered_parameters"):
                                outcome["target"] = evidence["offered_parameters"]
                            outcome.update(status="held" if value.get("held") else
                                           "verified" if value.get("verified") else
                                           "already_submitted" if value.get("already_submitted") else
                                           "accepted" if value.get("accepted") else
                                           "rejected_before_post" if (value.get("evidence") or {}).get("outcome_tier")
                                           == "rejected_before_post" else "unconfirmed",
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
            from iag.core.tool_timing import assignments
            assignments.set({})
            batch.set({})
            from pydantic_monty import CollectString, Monty, MontyRuntimeError
            external = {t.name: self.bind(t) for t in self.tools() if t.name not in ("run_python", "python_job")}
            names = tuple(external)
            external["tool_names"] = lambda: sorted(names)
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
                program = monty_source(self.code)
                try:
                    session.feed_run("result = None\n" + program, external_lookup=external, print_callback=printed)
                except MontyRuntimeError as error:
                    # Monty counts the result initializer. Unparsed generators can also shift source lines.
                    frames = error.traceback()
                    if not frames or not frames[-1].source_line:
                        raise
                    frame = frames[-1]
                    where = f"line {frame.line - 1}" if program == self.code else "expression"
                    raise ValueError(f"{error} at {where} — {frame.source_line.strip()[:200]}") from error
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

    def receipts(self):
        return [dict(order) for order in self.orders]

    def status(self):
        return dict(job_id=self.id, state=self.state, calls=self.steps, active_tool=self.current,
                    output=self.value, orders=self.receipts(), error=str(self.error) if self.error else None)


class PythonJobs:
    """One job table per minister conversation, independent of its chat queue."""
    def __init__(self):
        self.jobs = {}

    def control(self, args, call):
        op = args["operation"]
        if op == "list":
            return [job.status() for job in tuple(self.jobs.values())]
        job = self.jobs[args["job_id"]]
        if not job.done.is_set() and job.state in ("running", "paused"):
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
        def stop():
            job.state = "timed_out" if time.monotonic() >= job.deadline else "cancelled"
            if jobs is not None:
                jobs.jobs[job.id] = job
            raise ProgramTimeout(job)

        while not job.done.is_set():
            remaining = job.deadline - time.monotonic()
            if remaining <= 0 or call.interrupted():
                stop()
            job.done.wait(min(.1, remaining))
        if isinstance(job.error, InterruptedError) and job.stopped():
            stop()
        if job.error:
            if any(o.get("run_id") and o["status"] in ("accepted", "verified") for o in job.orders):
                raise PartialExecution(job) from job.error
            raise job.error
        return job.value

    properties = {"code": {"type": "string"}}
    if jobs is not None:
        properties["background"] = {"type": "boolean", "description": "Return a job ID immediately. Use python_job to manage it."}
    return Tool("run_python", "Use named arguments, e.g. observe_empire(domain='economy'), "
                "fleet_plan(op='list'). Call tool_names() for available tools. "
                "Assign result directly for JSON output, or print values.",
                {"type": "object", "properties": properties, "required": ["code"], "additionalProperties": False}, run)
