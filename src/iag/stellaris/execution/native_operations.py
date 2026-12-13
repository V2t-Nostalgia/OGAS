"""Auditable Phase II operations over the existing runtime queue and Builder.

No loading, native memory writes, speed changes or replay. The capability ledger
consumes these receipts for automatic promotion after attributable effects.
"""
from __future__ import annotations

from iag.stellaris.execution.session_admission import player_session

import gzip
import hashlib
import json
import os
import time
import uuid
from pathlib import Path

from .native_command_evidence import correlate_body_reader
from .native_process import ProcessObservation, Settings, write_new
from .native_process import check_process
from .native_session import constraint_request, request
from .native_sdk import catalog_fingerprint, field_layout, population_layout_complete
from .native_runtime import NativeValidationNotStarted
from .native_world_layout import live_state_layout


def native_provider_page(client, catalog, state, command, indices, output):
    """Shared Watch/Gameplay Provider decision; records every admitted member."""
    if (state.get('paused') is not True or not player_session(state)
            or state.get('authorized') is not True or state.get('instance_id') != catalog.instance_id
            or type(indices) is not tuple or not indices or len(set(indices)) != len(indices)):
        raise ValueError('Provider page requires one authorized frozen invocation')
    rows = tuple(dict(request_id='phase2-provider-'+uuid.uuid4().hex, command_name=command,
        country_id=state['country_id'], expected_world=state['world_identity'], expected_date=state['game_date'],
        candidate_index=index, candidate_source='native_domain') for index in indices)
    # Complete wire preflight before writing any request intent.
    for row in rows:
        client._validation_target_fields(catalog=catalog, row=row)
    for row in rows:
        write_new(Path(output)/(row['request_id']+'-started.json'), row)
    try:
        results = client.validate_native_candidates(catalog=catalog, requests=rows)
    except Exception as error:
        results = (error,) * len(rows)
    uncertain = []
    for row, result in zip(rows, results, strict=True):
        path = Path(output)/row['request_id']
        if isinstance(result, NativeValidationNotStarted):
            write_new(path.with_name(path.name+'-completed.json'), dict(status='not_started',
                reason=str(result), native_is_valid=None, native_request_sent=result.request_sent,
                native_non_execution_evidence=result.evidence))
        elif isinstance(result, Exception):
            write_new(path.with_name(path.name+'-uncertain.json'), dict(error=type(result).__name__,
                detail=str(result), submitted=False, retry=False))
            uncertain.append(result)
        else:
            write_new(path.with_name(path.name+'-completed.json'), result.model_dump(mode='json'))
            if result.status == 'call_exception':
                uncertain.append(UncertainEffect('Native Provider exception; isolate this engine'))
    if uncertain:
        raise UncertainEffect('Provider decision outcome uncertain; retain every request') from uncertain[0]
    return tuple((row, result) for row, result in zip(rows, results, strict=True))


_BUILDING_COMMAND_CLASS = "CAddBuildableToQueueCommand"
_BUILDING_COMMAND_VTABLE = "stellaris+0x5261f80"
_ORDINARY_BUILDABLE_VTABLE = "stellaris+0x5216908"
_ORDINARY_BUILDABLE_SIZE = 0x20
_BUILDING_COMMAND_SIZE = 0x30


def _u32(raw: bytes, offset: int) -> int:
    return int.from_bytes(raw[offset:offset+4], "little")


def _u64(raw: bytes, offset: int) -> int:
    return int.from_bytes(raw[offset:offset+8], "little")


def building_payload_identity(event: dict, command: dict, platform: str):
    """Resolve only the fully recovered ordinary-new Buildable subtype.

    The owning pointer and the allocation-backed nested object address may
    change when the engine clones a Command. They are deliberately excluded.
    The remaining fields are the outer Country/queue refs and the bounded
    CBuildableBuilding payload: definition pointer, colony ref, zone ref and
    old-building ref. A non-null old-building ref is an upgrade/replacement
    shape, not the ordinary-new operation this evidence covers.
    """
    if (platform != "linux-x86_64" or command.get("class") != _BUILDING_COMMAND_CLASS
            or command.get("vtable") != 0x5261f80 or command.get("size") != _BUILDING_COMMAND_SIZE
            or event.get("schema") != "iag.stellaris.command_probe.v4"
            or event.get("command_type") != _BUILDING_COMMAND_CLASS
            or event.get("vtable") != _BUILDING_COMMAND_VTABLE
            or event.get("known_command_object_size") != _BUILDING_COMMAND_SIZE
            or event.get("known_command_size") != _BUILDING_COMMAND_SIZE
            or event.get("nested_vtable") != _ORDINARY_BUILDABLE_VTABLE
            or event.get("known_nested_object_size") != _ORDINARY_BUILDABLE_SIZE
            or event.get("known_nested_size") != _ORDINARY_BUILDABLE_SIZE
            or event.get("known_nested_complete") is not True):
        return None
    # The exact runtime vtable is the subtype oracle. If RTTI is available, it
    # must independently name the same bounded object.
    if event.get("nested_type") not in (None, "", "CBuildableBuilding"):
        return None
    try:
        outer = bytes.fromhex(event.get("known_command_hex", ""))
        nested = bytes.fromhex(event.get("known_nested_hex", ""))
    except (ValueError, TypeError):
        return None
    if len(outer) != _BUILDING_COMMAND_SIZE or len(nested) != _ORDINARY_BUILDABLE_SIZE:
        return None
    country, queue = _u32(outer, 0x28), _u32(outer, 0x2c)
    definition, colony, zone, old_building = (
        _u64(nested, 0x08), _u32(nested, 0x10), _u32(nested, 0x14), _u32(nested, 0x18))
    if (country == 0xffffffff or queue == 0xffffffff or definition in (0, 0xffffffffffffffff)
            or colony == 0xffffffff or zone == 0xffffffff or old_building != 0xffffffff):
        return None
    return (
        ("country", "ref", country),
        ("queue", "ref", queue),
        ("buildable_subtype", "vtable", _ORDINARY_BUILDABLE_VTABLE),
        ("definition", "pointer", definition),
        ("colony", "ref", colony),
        ("zone", "ref", zone),
        ("old_building", "ref", old_building),
    )


def inline_payload_identity(event: dict, command: dict, platform: str):
    """Only proven inline values; never compare owning pointers as contents."""
    if (event.get("schema") != "iag.stellaris.command_probe.v4"
            or event.get("command_type") != command["class"]
            or event.get("vtable") != f"stellaris+0x{command['vtable']:x}"
            or not population_layout_complete(command, platform)):
        return None
    try:
        raw = bytes.fromhex(event.get("known_command_hex", ""))
    except (ValueError, TypeError):
        return None
    values = []
    for field in command.get("population_fields", command["fields"]):
        kind, offset, width, writable = field_layout(field, platform)
        if (not writable or kind not in {"ref", "i32", "u32", "i64", "bool", "definition_pointer"}
                or offset < 28 or offset+width > len(raw)):
            return None
        value = int.from_bytes(raw[offset:offset+width], "little")
        if kind == "bool":
            mask = field.get("bit_mask", 0)
            value = int(bool(value & mask)) if mask else value
            if value not in (0, 1):
                return None
        values.append((field["name"], kind, value))
    return tuple(values) if values else None


def _request_writer_token(command, proof):
    if proof is None or proof.get("scope") != "command_token_and_complete_0x41_block.v1":
        return None
    token = command.get("token")
    if type(token) is int:
        if 0 < token <= 0xffff and proof.get("command_token", token) == token:
            return token
        return None
    evidence = command.get("token_evidence") or {}
    resolved = proof.get("command_token")
    if (token is None and evidence.get("kind") == "module_global"
            and type(evidence.get("global_rva")) is int and evidence["global_rva"] > 0
            and type(command.get("token_getter")) is int and command["token_getter"] > 0
            and proof.get("available") is True and proof.get("token_source") == "module_global"
            and type(proof.get("token_global_rva")) is int
            and proof["token_global_rva"] == evidence["global_rva"]
            and type(proof.get("token_getter_rva")) is int
            and proof["token_getter_rva"] == command["token_getter"]
            and type(resolved) is int and 0 < resolved <= 0xffff):
        return resolved
    return None


def correlate_captured_submission(events, identity, command, platform, *, request_write_proof=None):
    """Prove a unique submission -> execution, allowing a native clone.

    Base header serial/peer fields legitimately change in CSession::Post.
    The complete generated payload, date, world and bounded window must agree.
    Ambiguous or unsupported payloads cannot obtain clone execution evidence.
    """
    direct = [e for e in events if e.get("command") == hex(identity)]
    entries = [e for e in direct if e.get("phase") == "session_post"]
    metadata = {"kind": "unresolved", "submitted_allocation": hex(identity)}
    without_dispatch = [e for e in direct if e.get("phase") != "execute_sync"]
    if len(entries) != 1:
        return without_dispatch, dict(metadata, reason="entry_not_unique")
    entry = entries[0]
    body_events, body_correlation = [], {"capture_present": False}
    token = _request_writer_token(command, request_write_proof)
    if token is not None:
        body_events, body_correlation = correlate_body_reader(
            events,
            submitted_identity=identity,
            class_name=command["class"],
            vtable=command["vtable"],
            token=token,
            world_identity=entry.get("world_identity"),
            game_date=entry.get("game_date"),
            submitted_write_member_sha256=request_write_proof.get("member_sha256"),
            sdk_fingerprint=request_write_proof.get("sdk_fingerprint"),
            build_id=request_write_proof.get("build_id"),
        )
    if body_correlation.get("kind") == "body_reader_identity":
        return body_events, body_correlation
    if body_correlation.get("capture_present"):
        # Once a Writer body or Reader return was observed for this submission,
        # an incomplete chain is a correlation gap. Do not downgrade it to a
        # weaker pointer-only inference.
        return without_dispatch, body_correlation
    if any(e.get('phase') in {'serialized_body','reader_constructed'}
           and e.get('serialized_source_command') == hex(identity) for e in events):
        return without_dispatch, dict(metadata,capture_present=True,reason='independent_request_writer_proof_missing')
    building = command.get("class") == _BUILDING_COMMAND_CLASS
    key = building_payload_identity(entry, command, platform) if building else None
    if building and key is None:
        return without_dispatch, dict(metadata, kind="unresolved",
            reason="ordinary_new_building_semantics_unavailable")
    if not building:
        key = inline_payload_identity(entry, command, platform)
    if key is None:
        # Direct allocation evidence is usable only within its unique entry's
        # lifetime; a second post at the same address is already rejected.
        return direct, dict(metadata, kind="allocation_only", reason="clone_payload_not_comparable")
    matched = [e for e in events if e.get("world_identity") == entry.get("world_identity")
               and e.get("game_date") == entry.get("game_date")
               and (building_payload_identity(e, command, platform) if building
                    else inline_payload_identity(e, command, platform)) == key]
    posts = [e for e in matched if e.get("phase") == "session_post"]
    executions = [e for e in matched if e.get("phase") == "execute_sync"
                  and entry["sequence"] < e["sequence"]
                  and entry["monotonic_ns"] <= e["monotonic_ns"] <= entry["monotonic_ns"]+30_000_000_000]
    if len(posts) != 1 or len(executions) != 1:
        return without_dispatch, dict(metadata, reason="payload_match_not_unique",
            matching_posts=len(posts), matching_executions=len(executions))
    execution = executions[0]
    metadata.update(kind="allocation" if execution.get("command") == hex(identity)
        else ("unique_semantic_clone" if building else "unique_inline_clone"),
        execution_allocation=execution.get("command"), entry_sequence=entry["sequence"],
        execution_sequence=execution["sequence"],
        field_identity_sha256=hashlib.sha256(json.dumps(key).encode()).hexdigest())
    if building:
        metadata["identity_scope"] = "ordinary_new_building"
    return sorted([*without_dispatch, execution], key=lambda e:e["sequence"]), metadata


class UncertainEffect(RuntimeError):
    """Stop the affected experiment; never retry its side-effect request."""


class CaptureWindow:
    """Bounded reads across rotation; pointer identity alone is insufficient."""

    def __init__(self, path: Path, world: int):
        self.path, self.world = path, world
        self.started_ns = time.monotonic_ns()
        self.wall_ns = time.time_ns()

    def finish(self, identity: int | None, class_name: str, *, command=None, platform="linux-x86_64", request_write_proof=None) -> tuple[list[dict], bool]:
        ended = min(time.monotonic_ns(), self.started_ns+30_000_000_000)
        paths = [self.path, *self.path.parent.glob(self.path.name + ".*.ready")]
        index = self.path.parents[1]/"watch-01/capture/segment_index.jsonl"
        archive_hashes = {}
        complete = True
        if index.exists():
            if index.stat().st_size > 4*1024**2:
                complete = False
            else:
                for line in index.read_text().splitlines():
                    try:
                        item = json.loads(line)
                    except ValueError:
                        complete = False;continue
                    if (item.get("stream") == "commands" and item.get("max_realtime_ns") is not None
                            and item["max_realtime_ns"] >= self.wall_ns-2_000_000_000
                            and item.get("min_realtime_ns", 0) <= self.wall_ns+ended-self.started_ns+2_000_000_000):
                        archived = Path(item["archive"])
                        if archived.resolve().is_relative_to((index.parent/"segments/commands").resolve()):
                            paths.append(archived)
                            archive_hashes[archived] = item.get("archive_sha256")
                        else:
                            complete = False
        # A rotated shard can exceed 32 MiB. A short window spanning a shard
        # boundary needs both shards; stream them without retaining raw data.
        events, budget, seen = [], 128*1024**2, set()
        self.sources = []
        type_marker = ('"'+class_name+'"').encode()
        for path in sorted(set(paths), key=lambda p:(p.suffix != ".gz", str(p))):
            try:
                stat = path.stat()
                if path != self.path and path.suffix != ".gz" and stat.st_mtime_ns < self.wall_ns-2_000_000_000:
                    continue
                opener = gzip.open if path.suffix == ".gz" else open
                if path.suffix == ".gz":
                    with path.open("rb") as stream:
                        archive_sha = hashlib.file_digest(stream, "sha256").hexdigest()
                    if archive_sha != archive_hashes.get(path):
                        complete = False
                        continue
                with opener(path, "rb") as stream:
                    if path.suffix != ".gz":
                        head = stream.read(65536)
                        times = []
                        for line in head.splitlines():
                            try:
                                probe = json.loads(line)
                            except (ValueError, UnicodeError):
                                continue
                            if type(probe.get("monotonic_ns")) is int:
                                times.append(probe["monotonic_ns"])
                        if times and min(times) > ended+2_000_000_000:
                            continue
                        stream.seek(0)
                    if path.suffix != ".gz" and stat.st_size > budget:
                        complete = False
                        stream.seek(stat.st_size - budget)
                        stream.readline()
                    digest, consumed = hashlib.sha256(), 0
                    while budget:
                        line = stream.readline(min(65536, budget))
                        if not line:
                            break
                        consumed += len(line);budget -= len(line);digest.update(line)
                        if not line.endswith(b"\n"):
                            complete = False
                            continue
                        link_record = any(marker in line for marker in (
                            b'"reader_constructed"',b'"update_clone"',b'"dispatch_pass_begin"'))
                        if type_marker not in line and not link_record:
                            continue
                        try:
                            event = json.loads(line)
                        except (ValueError, UnicodeError):
                            complete = False
                            continue
                        if (event.get("world_identity") == self.world
                                and self.started_ns <= event.get("monotonic_ns", 0) <= ended
                                and (event.get("command_type") == class_name or command is not None and link_record)
                                and (command is not None or identity is None or event.get("command") == hex(identity))):
                            key = (event.get("sequence"), event.get("monotonic_ns"))
                            if key not in seen:
                                events.append(event);seen.add(key)
                    if not budget and stream.read(1):
                        complete = False
                self.sources.append({"path":str(path),"bytes_read":consumed,
                    "read_sha256":digest.hexdigest(),
                    "archive_sha256_verified":archive_hashes.get(path) if path.suffix == ".gz" else None})
                if budget <= 0:
                    complete = False
                    break
            except FileNotFoundError:
                complete = False
                continue
        events.sort(key=lambda e: e["sequence"])
        self.correlation = None
        if command is not None and identity is not None:
            events, self.correlation = correlate_captured_submission(events, identity, command, platform,
                request_write_proof=request_write_proof)
        return events, complete


def evidence_levels(events: list[dict], *, effect: bool | None, complete: bool) -> dict:
    """Separate correlated Execute dispatch from attributed gameplay effects.

    execute_sync is the existing pre-call dispatch hook, not a post-Execute
    callback or a proof of economic/semantic success. Store admission also
    checks the exact native tuple and the window's unique clone correlation.
    """
    phases = {e.get("phase") for e in events}
    accepted = "session_accepted" in phases
    dispatched = "execute_sync" in phases
    return {"submitted": accepted, "execution_dispatch_observed": dispatched,
            "executed": accepted and dispatched and complete,
            "postcondition_verified": accepted and dispatched and effect is True and complete,
            "effect_query": effect, "capture_window_complete": complete}


class PhaseTwoOperator:
    def __init__(self, client, context: dict, sdk: dict, output: Path):
        layout = live_state_layout(sdk['build_id'], context['binary_sha256'])
        self._lock_fd = None
        output.mkdir(parents=True, exist_ok=False)
        output.chmod(0o700)
        self.client, self.context, self.output, self.sdk = client, dict(context), output, sdk
        if os.name == "posix":
            import fcntl
            lock = Path(context.get("control_lock_path") or
                        Path(context["command_log"]).parents[1]/"research-control.lock")
            self._lock_fd = os.open(lock,os.O_CREAT|os.O_RDWR,0o600)
            try:
                fcntl.flock(self._lock_fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError:
                self.close()
                raise RuntimeError("Another research operator holds time control") from None
        self.catalog = client.describe_recovered_commands(request_id="phase2-op-" + uuid.uuid4().hex)
        if (self.catalog.build_id != layout.build_id
                or self.catalog.process_id != context["pid"] or self.catalog.instance_id != context["instance_id"]
                or self.catalog.sdk_fingerprint != context["sdk_fingerprint"]
                or catalog_fingerprint(sdk) != context["sdk_fingerprint"]):
            raise RuntimeError("Research runtime identity changed")
        settings = Settings(pid=context["pid"], process_start_ticks=str(context["start_ticks"]),
            world_identity=context["world_identity"], binary_sha256=context["binary_sha256"],
            world_global_rva=layout.address(0x5733568), date_offset=0xc0, layout_source=context["sdk_fingerprint"],
            baseline="", sdk="", save_root=context["save_root"], started_ns=0)
        self.observation = ProcessObservation(settings, sdk)
        self.log = Path(context["command_log"])

    def close(self):
        if getattr(self, "observation", None) is not None:
            self.observation.close()
        if getattr(self,"_lock_fd",None) is not None:
            os.close(self._lock_fd)
            self._lock_fd = None

    def __del__(self):
        self.close()

    def status(self) -> dict:
        for _ in range(3):
            check_process(self.context)
            snapshot = self.observation.snapshot(set())
            self.context["game_date"] = snapshot["raw_game_date"]
            result = request(self.client, self.context, self.output, "status",refresh_context=self._fresh_control_context)
            if result["payload"] and player_session(result["payload"]):
                return result["payload"]
            # Status is read-only. A late response after a Headless day step
            # may be queried again; never apply this retry policy to Post.
            if result["response"]["detail"] not in {
                    "research_stale_identity_or_date", "runtime_response_timeout", "runtime_request_active"}:
                break
        raise RuntimeError("No current single-player research status: " + result["response"]["detail"])

    def owns_frozen_fixture(self, state) -> bool:
        """Ordinary operators may only use their native named pause."""
        return bool(state.get("paused") and state.get("pause_owned"))

    def _fresh_control_context(self):
        check_process(self.context)
        snapshot = self.observation.snapshot(set())
        self.context["game_date"] = snapshot["raw_game_date"]
        return dict(self.context)

    def pause(self) -> bool:
        before = self.status()
        if before["paused"]:
            return bool(before["pause_owned"])
        for _ in range(3):
            window = CaptureWindow(self.log, self.context["world_identity"])
            response = request(self.client, self.context, self.output, "pause",refresh_context=self._fresh_control_context)
            if (response["payload"] or {}).get("post_invoked") is True:
                break
            # Only this explicit pre-post rejection proves no effect occurred.
            if (response["response"]["outcome"] != "rejected"
                    or response["response"]["detail"] != "research_stale_identity_or_date"):
                return False
            before = self.status()
            if before["paused"]:
                return bool(before["pause_owned"])
        else:
            return False
        owned = False
        for _ in range(12):
            time.sleep(.25)
            after = self.status()
            if after["paused"]:
                owned = bool(after["pause_owned"])
                break
        events, complete = window.finish(None, "CPauseGame")
        result = evidence_levels(events, effect=owned, complete=complete)
        write_new(self.output / ("pause-"+uuid.uuid4().hex+".json"),
            {"before":before,"after":after,"capture":events, **result})
        if not owned:
            raise UncertainEffect("Pause ownership not observed; no toggle/retry")
        return True

    def resume(self) -> bool:
        before = self.status()
        if not before["paused"] or not before["pause_owned"]:
            return False
        window = CaptureWindow(self.log, self.context["world_identity"])
        response = request(self.client, self.context, self.output, "resume",refresh_context=self._fresh_control_context)
        if (response["payload"] or {}).get("post_invoked") is not True:
            raise UncertainEffect("Resume not acknowledged; inspect, do not toggle again")
        for _ in range(12):
            time.sleep(.25)
            after = self.status()
            if not after["paused"]:
                break
        events, complete = window.finish(None, "CPauseGame")
        result = evidence_levels(events, effect=not after["paused"], complete=complete)
        write_new(self.output / ("resume-"+uuid.uuid4().hex+".json"),
            {"before":before,"after":after,"capture":events, **result})
        if after["paused"]:
            raise UncertainEffect("Resume effect not observed; no toggle/retry")
        return True

    def probe_provider(self, command: str, index: int, *, before_state=None):
        state = self.status() if before_state is None else before_state
        if state["paused"] is not True:
            raise RuntimeError("Provider experiment requires a frozen world")
        if before_state is not None and (not player_session(state) or state.get("authorized") is not True
                or any(state.get(key) != self.context[context_key] for key,context_key in
                    (("world_identity","world_identity"),("instance_id","instance_id"),
                     ("country_id","country_id"),("game_date","game_date")))):
            raise RuntimeError("Provider observation belongs to another invocation")
        rid = "phase2-provider-" + uuid.uuid4().hex
        write_new(self.output / (rid+"-started.json"), {"command":command,"index":index,
            "date":self.context["game_date"]})
        result = self.client.validate_recovered_command(request_id=rid, command_name=command,
            country_id=self.context["country_id"], candidate_index=index, candidate_source="native_domain")
        write_new(self.output / (rid+"-native-response.json"), result.model_dump(mode="json"))
        if result.status == "call_exception":
            raise UncertainEffect("Native validation exception; isolate experiment")
        if result.status in {"native_valid","native_invalid"} and (
                result.world_identity != state["world_identity"] or result.country_id != state["country_id"] or result.fixture_paused is not True
                or result.game_date_before != state["game_date"] or result.game_date_after != state["game_date"]):
            raise UncertainEffect("Provider world/date/pause changed within the frozen observation")
        result = result.model_copy(update={"sdk_fingerprint":self.catalog.sdk_fingerprint,
                                           "instance_id":self.catalog.instance_id})
        write_new(self.output / (rid+"-completed.json"), result.model_dump(mode="json"))
        return result

    def probe_provider_candidates(self, command, indices, *, before_state=None):
        state = self.status() if before_state is None else before_state
        if any(state.get(key) != self.context[key] for key in ('world_identity','instance_id','country_id','game_date')):
            raise RuntimeError('Provider observation belongs to another invocation')
        return native_provider_page(self.client, self.catalog, state, command, indices, self.output)


    def submit_provider(self, command: str, index: int, candidate, effect_query) -> dict:
        before = self.status()
        if not before["paused"] or candidate.native_is_valid is not True:
            raise ValueError("Missing paused fixture and native-valid correlated candidate")
        window = CaptureWindow(self.log, self.context["world_identity"])
        response = request(self.client, self.context, self.output, "submit", command=command,
            index=index, identity=candidate.candidate_identity)
        return self._finish(command, candidate.class_name, before, window, response, effect_query)

    def submit_typed(self, command: str, identity: str, bindings, actor_field: str,
                     proof: Path, class_name: str, effect_query, *, request_id=None, before_state=None,
                     execution_country_id=None, constructor=None, market_conditions=None) -> dict:
        if market_conditions is not None:
            if request_id is not None and request_id != market_conditions.request_id:
                raise ValueError("market_intent_request_identity_mismatch")
            request_id = market_conditions.request_id
        before = self.status()
        if before_state is not None:before["effect_state"]=before_state
        if not before["paused"]:
            raise ValueError("Typed experiment requires a frozen world")
        kwargs = {"catalog":self.catalog,"command_name":command,"candidate_identity":identity,
                  "bindings":bindings,"actor_field":actor_field,"proof":proof,"execution_country_id":execution_country_id}
        if constructor is not None:
            kwargs['constructor'] = constructor
        if market_conditions is not None:
            kwargs['market_conditions'] = market_conditions
        approved = constraint_request(self.client,self.context,self.output,**kwargs,
            request_id=(request_id+"-approve") if request_id else None)
        if (approved["payload"] or {}).get("status") != "candidate_approved":
            return {"command":command,"approval":approved,"submitted":False,"postcondition_verified":False}
        window = CaptureWindow(self.log,self.context["world_identity"])
        write_new(self.output/("pending-"+(request_id or uuid.uuid4().hex)+".json"),
            {"command":command,"before":before,"native_request_id":request_id,
             "capture_window":{"started_ns":window.started_ns,"wall_ns":window.wall_ns,"class_name":class_name}})
        response = constraint_request(self.client,self.context,self.output,**kwargs,post=True,request_id=request_id)
        return self._finish(command,class_name,before,window,response,effect_query)

    def _finish(self, command, class_name, before, window, response, effect_query):
        payload = response["payload"] or {}
        if payload.get("post_invoked") is not True:
            return {"command":command,"response":response,"submitted":False,"postcondition_verified":False}
        after, effect = None, None
        # Check the actual effect, not an assumption about pause scheduling.
        # Missing effects remain pending; they can be reconciled after a
        # controlled resume without posting the gameplay command again.
        time.sleep(.25)
        after = self.status()
        effect_error = None
        try:
            effect = effect_query(before, after)
        except (ValueError, KeyError, OSError) as error:
            # An optional state projection can disappear after a valid delete.
            # Preserve the independent Post/Execute correlation for reconciliation.
            effect_error = {"type":type(error).__name__, "detail":str(error)[:500]}
        identity = payload.get("command_identity")
        if type(identity) is not int or identity <= 0:
            raise UncertainEffect("Posted command lacks an allocation correlation identity")
        metadata = next((c for c in self.sdk["commands"] if c["class"] == class_name), None)
        writer = payload.get('submission_writer') or {}
        proof = dict(writer,sdk_fingerprint=self.context['sdk_fingerprint'],build_id=self.sdk['build_id']) if writer.get('available') is True else None
        events, complete = window.finish(identity,class_name,command=metadata,platform=self.sdk["platform"],request_write_proof=proof)
        before_drops = before.get("capture",{}).get("dropped")
        after_drops = after.get("capture",{}).get("dropped")
        if before_drops is not None and after_drops is not None and after_drops > before_drops:
            complete = False
        levels = evidence_levels(events,effect=effect,complete=complete)
        result = {"command":command,"before":before,"after":after,"response":response,
                  "capture":events,"capture_drops_before":before_drops,"capture_drops_after":after_drops,
                  "verification_pending":not levels["postcondition_verified"],
                  "capture_window":{"started_ns":window.started_ns,"wall_ns":window.wall_ns,
                      "identity":identity,"class_name":class_name},
                  "capture_correlation":window.correlation,
                  "capture_sources":window.sources,
                  "effect_query_error":effect_error,
                  **levels}
        write_new(self.output/("effect-"+uuid.uuid4().hex+".json"),result)
        return result

    def reconcile(self, pending: dict, effect_query) -> dict:
        """Read-only reconciliation after time advances; never repost a case."""
        descriptor = pending["capture_window"]
        window = CaptureWindow(self.log,self.context["world_identity"])
        window.started_ns, window.wall_ns = descriptor["started_ns"], descriptor["wall_ns"]
        after = self.status()
        effect_error = None
        try:
            effect = effect_query(pending["before"],after)
        except (ValueError, KeyError, OSError) as error:
            effect = None
            effect_error = {"type":type(error).__name__, "detail":str(error)[:500]}
        metadata = next((c for c in self.sdk["commands"] if c["class"] == descriptor["class_name"]), None)
        events, complete = window.finish(descriptor["identity"],descriptor["class_name"],
            command=metadata,platform=self.sdk["platform"],request_write_proof=(
                dict(pending['response']['payload']['submission_writer'],sdk_fingerprint=self.context['sdk_fingerprint'],build_id=self.sdk['build_id'])
                if (pending.get('response',{}).get('payload',{}).get('submission_writer') or {}).get('available') is True else None))
        before_drops = pending.get("capture_drops_before")
        after_drops = after.get("capture", {}).get("dropped")
        if before_drops is not None and after_drops is not None and after_drops > before_drops:
            complete = False
        levels = evidence_levels(events,effect=effect,complete=complete)
        result = {"command":pending["command"],"reconciles_request_id":pending["response"]["response"]["request_id"],
            "before":pending["before"],"after":after,"capture":events,
            "response":pending["response"],"capture_window":descriptor,
            "capture_correlation":window.correlation,
            "capture_sources":window.sources,
            "effect_query_error":effect_error,
            "verification_pending":not levels["postcondition_verified"],
            **levels}
        write_new(self.output/("reconciled-"+uuid.uuid4().hex+".json"),result)
        return result


class NativePlayOperator(PhaseTwoOperator):
    """Observe a user pause without claiming or toggling it.

    Running games use the existing native named pause. Only that owned pause
    can be released by the inherited resume implementation.
    """

    def owns_frozen_fixture(self, state):
        return bool(state.get("paused") and state.get("authorized")
                    and player_session(state)
                    and state.get("world_identity") == self.context["world_identity"]
                    and state.get("instance_id") == self.context["instance_id"])
