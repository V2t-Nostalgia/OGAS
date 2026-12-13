"""Scoped model views. Canonical evidence and executable handles stay server-side."""

from __future__ import annotations

import itertools
import json
import re
from copy import deepcopy
from typing import Any

from iag.rules.decision_facts import content_hash

_SCOPES = itertools.count(1)
_DIGEST = re.compile(r"[a-fA-F0-9]{32,}")
_UUID = re.compile(r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b")
_REFERENCE = re.compile(r"(?<![\w.])E\d+\.\d+(?![\w.])")
_INTERNAL = re.compile(
    r"hash|fingerprint|sha(?:1|256|512)?(?:$|_)|digest", re.IGNORECASE
)
_PRIVATE = {
    "parameter_sources",
    "native_validation",
    "validation_evidence_id",
    "snapshot",
    "decision_frame",
    "source_path",
    "source_id",
    "source_revision",
    "rules_revision",
    "runtime_instance_id",
    "world_identity",
    "session_epoch",
    "session_id",
    "world_id",
    "candidate_id",
    "request_id",
    "batch_id",
    "template_id",
    "validation_evidence",
    "source_errors",
    "snapshot_id",
    "binding_ref",
}
PROTOCOL = (
    "Evidence references are scoped to this response context. The evidence dictionary below "
    "supplies their meanings; references are not game handles. I-references are exact candidate "
    "handles for this scope. Use only returned handles; the server restores the original handle "
    "and revalidates it. P-references are read-only query continuations, not action handles; "
    "use them only for ordinary data queries that expose them. Action candidate discovery has no model-side pagination. "
    "Definition facts describe declarations, not current effects or final "
    "charges. Job capacity is not actual production. Incoming prerequisites are not downstream "
    "unlocks. Ordered rule trees retain key, operator, and value/children; AND, OR, NOT and "
    "nested exceptions are preserved, not evaluated. Unresolved rules and source correspondence "
    "remain unknown. State unsupported causal conclusions as hypotheses. In a final plan, "
    "evidence_basis lists references with use=definition, observation, or hypothesis. The "
    "basis uses only E-references in the current Evidence dictionary, never I or P references. "
    "If no suitable dictionary fact exists, use evidence_basis=[] rather than inventing a citation. "
    "A checked reference validates the cited fact, not a free-text conclusion or strategy."
    " Observation tables align values with columns; missing quality entries mean known. "
    "Table values already use the declared units (do not apply divisors again). Unlisted "
    "resource keys have unknown values. A table citation preserves its cell-level unknowns."
    " Construction rows carry exact location and offer IDs. Read definition and condition references "
    "in the dictionary for costs, target-resource effects and uncertainties. Other resource channels "
    "are listed by key; use only the stated target-resource operands for comparisons."
)


class SemanticPresentation:
    """One authority/observation scope, reusable across discovery and correction rounds.

    Audit export is lossless; the wire view intentionally omits technical metadata.
    Scope numbers come from the existing audit sequence when a store is supplied.
    """

    def __init__(self, *, scope: dict, actions: set[str], store=None):
        self.scope = deepcopy(scope)
        self.actions = frozenset(actions)
        self.store = store
        self.serial = (
            store.audit(
                scope["session_id"],
                scope["country_id"],
                "semantic_evidence_scope",
                scope,
            )
            if store is not None
            else next(_SCOPES)
        )
        self.records: dict[str, dict] = {}
        self.reverse: dict[str, str] = {}
        self.handles: dict[str, str] = {}
        self.handle_reverse: dict[str, str] = {}
        self.continuations: dict[str, str] = {}
        self.originals: dict[str, Any] = {}
        self.protocol_ids: dict[str, str] = {}
        self.bases: list[dict] = []
        self._used: set[str] = set()
        self._register = True

    def _record(self, raw, view, *, kind):
        key = content_hash({"kind": kind, "raw": raw})
        ref = self.reverse.get(key)
        if ref is None:
            ref = f"E{self.serial}.{len(self.records) + 1}"
            self.reverse[key] = ref
            self.records[ref] = {
                "kind": kind,
                "raw": deepcopy(raw),
                "view": deepcopy(view),
            }
        self._used.add(ref)
        return ref

    def resolve(self, ref: str, *, scope: dict):
        if scope != self.scope or ref not in self.records:
            raise ValueError(
                "Evidence reference is absent or outside this evidence scope"
            )
        return deepcopy(self.records[ref]["raw"])

    def reference(self, raw, *, kind="fact"):
        """Reverse lookup, never derived by truncating a source digest."""
        return self.reverse.get(content_hash({"kind": kind, "raw": raw}))

    def export(self):
        return deepcopy(
            {
                "scope": self.scope,
                "serial": self.serial,
                "records": self.records,
                "reverse": self.reverse,
                "handles": self.handles,
                "continuations": self.continuations,
                "originals": self.originals,
                "validated_bases": self.bases,
                "actions": sorted(self.actions),
                "protocol_ids": self.protocol_ids,
            }
        )

    @classmethod
    def from_export(cls, saved, *, scope, actions, store=None):
        if saved["scope"] != scope or set(saved["actions"]) != set(actions):
            raise ValueError(
                "Stored presentation belongs to a different observation or authority scope"
            )
        result = cls.__new__(cls)
        data = deepcopy(saved)
        result.scope, result.actions, result.store = (
            deepcopy(scope),
            frozenset(actions),
            store,
        )
        result.serial = data["serial"]
        result.records, result.reverse = data["records"], data["reverse"]
        result.handles = data["handles"]
        result.handle_reverse = {v: k for k, v in result.handles.items()}
        result.continuations = data.get("continuations", {})
        result.protocol_ids = data["protocol_ids"]
        result.originals, result.bases = data["originals"], data["validated_bases"]
        result._used = set()
        result._register = True
        return result

    def _persist(self):
        if self.store is not None:
            self.store.set_state(
                self.scope["session_id"],
                self.scope["country_id"],
                f"semantic_evidence.{self.serial}",
                self.export(),
            )

    def _handle(self, original):
        if original not in self.handle_reverse:
            alias = f"I{self.serial}.{len(self.handles) + 1}"
            self.handles[alias] = original
            self.handle_reverse[original] = alias
        return self.handle_reverse[original]

    def restore_handles(self, value):
        if isinstance(value, dict):
            return {k: self.restore_handles(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.restore_handles(v) for v in value]
        if isinstance(value, str):
            # Also support handles passed inside the existing read-only Python query tool.
            return re.sub(
                r"\b[IP]\d+\.\d+\b",
                lambda m: self.handles.get(m[0], self.continuations.get(m[0], m[0])),
                value,
            )
        return value

    def final_schema(self, schema):
        schema = deepcopy(schema)
        schema["properties"]["evidence_basis"] = {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "ref": {"type": "string"},
                    "use": {
                        "type": "string",
                        "enum": ["definition", "observation", "hypothesis"],
                    },
                },
                "required": ["ref", "use"],
                "additionalProperties": False,
            },
        }
        schema["required"] = [*schema.get("required", []), "evidence_basis"]
        return schema

    def validate_result(self, value, *, require_basis=False):
        result = deepcopy(value)
        basis = result.pop("evidence_basis", None)
        if require_basis and not isinstance(basis, list):
            raise ValueError(
                "Provide evidence_basis (an array of scoped ref/use pairs)"
            )
        if basis is not None:
            if not isinstance(basis, list):
                raise ValueError("evidence_basis must be an array")
            unsupported = []
            for entry in basis:
                if not isinstance(entry, dict) or set(entry) != {"ref", "use"}:
                    raise ValueError("Evidence basis requires exactly ref and use")
                ref, use = entry["ref"], entry["use"]
                if ref not in self._used or ref not in self.records:
                    raise ValueError(
                        "Evidence reference was not supplied in the current scope. "
                        "evidence_basis accepts only E-references from the current Evidence dictionary; "
                        "I-references identify action candidates and P-references continue queries, "
                        "neither is a dictionary fact. Use an applicable dictionary fact or [] when "
                        "none supports the statement. Do not change intended actions to repair citations."
                    )
                record = self.records[ref]
                fact = record["raw"]
                if use not in {"definition", "observation", "hypothesis"}:
                    raise ValueError("Unknown evidence use")
                if use != "hypothesis":
                    if record["kind"] == "table" and use == "observation":
                        if not fact["binding"].get("snapshot_id"):
                            raise ValueError(
                                "Observation table has no snapshot binding"
                            )
                        continue
                    if record["kind"] != "fact" or fact["quality"] != "known":
                        detail = f"{ref}: kind={record['kind']}, requested_use={use}"
                        if record["kind"] == "fact":
                            detail += f", quality={fact['quality']}"
                        elif record["kind"] == "definition":
                            detail += ", constituent fact references=" + json.dumps(record["view"]["facts"])
                        unsupported.append(detail)
                        continue
                    expected = "definition_only" if use == "definition" else "applies"
                    if fact["applicability"] != expected:
                        raise ValueError(
                            "Evidence applicability does not support the requested use"
                        )
                    if use == "observation" and fact["origin"] == "literal":
                        raise ValueError(
                            "A declared literal does not establish an observed effect"
                        )
            if unsupported:
                raise ValueError(
                    "Unknown or partial evidence supports a hypothesis only. "
                    "Invalid citations: " + "; ".join(unsupported) + ". "
                    "Definition bundles are not individual known facts. Cite applicable constituent "
                    "facts with the supported use, or mark a genuine hypothesis as hypothesis. "
                    "Do not change intended actions to repair citations."
                )
            self.bases.append(
                {
                    "basis": deepcopy(basis),
                    "scope": deepcopy(self.scope),
                    "proposal": deepcopy(value),
                    "validation": "evidence_references_only",
                }
            )
        self._persist()
        return self.restore_handles(result)

    def _fact(self, fact):
        definition = {
            k: v
            for k, v in fact["definition"].items()
            if k not in {"source_path", "divisor"}
        }
        metric_ref = self._record(definition, definition, kind="metric")
        value = fact["value"]
        if fact["metric"] == "constraint_expression" and isinstance(value, str):
            value = json.loads(value)
        condition = fact["condition"]
        if condition.startswith("["):
            condition = json.loads(condition)
        view = {
            "metric": fact["metric"],
            "meaning": metric_ref,
            "subject": fact["subject"],
            "value": value,
            "quality": fact["quality"],
            "applicability": fact["applicability"],
            "condition": condition,
        }
        return self._record(fact, view, kind="fact")

    def _page(self, page):
        from iag.stellaris.execution.candidate_evidence import expand_fact

        self.originals.setdefault(content_hash(page), deepcopy(page))
        attachment = page.get("candidate_evidence", {})
        candidates = []
        for offer in page.get("instances", []):
            if offer.get("action_type") not in self.actions:
                raise ValueError(
                    "Candidate evidence crosses the role's authorized action scope"
                )
            if (
                offer.get("actor_country_id") is not None
                and str(offer["actor_country_id"]) != self.scope["country_id"]
            ):
                raise ValueError("Candidate evidence crosses the country scope")
            alias = self._handle(offer["instance_id"])
            item = attachment.get("by_instance", {}).get(offer["instance_id"], {})
            bundle = attachment.get("definitions", {}).get(
                item.get("definition_ref"), {}
            )
            parameters = dict(offer.get("parameters", {}))
            native_research = offer.get('action_type') in {'start_research', 'stop_research'} and offer.get('parameter_sources', {}).get('strategy') == 'native_domain'
            if native_research and parameters.get('expected_current_technology_id') is None:
                # The real offer and executable handle retain their full target.
                # This unused save-executor guard is not current-slot evidence.
                parameters.pop('expected_current_technology_id', None)
            identity = bundle.get("subject") or parameters
            row = {
                "instance_id": alias,
                "action_type": offer["action_type"],
                "identity": identity,
                "parameters": self.project(parameters),
                "native_legal": offer.get("native_validation", {}).get(
                    "native_is_valid"
                ),
                "definition_status": item.get("status", "unknown"),
            }
            if offer["action_type"] == "respond_to_diplomatic_action" and "pending_proposal" in offer:
                row["pending_proposal"] = self.project(offer["pending_proposal"])
            if "intent_evidence_ref" in offer:
                row["intent_evidence_ref"] = offer["intent_evidence_ref"]
            if "supported_research_intents" in offer:
                row["supported_research_intents"] = offer["supported_research_intents"]
            if native_research:
                row['decision_owner'] = 'Economy Department'
            if bundle:
                binding = bundle.get("binding", {})
                refs = (
                    []
                    if item.get("status") == "conflict"
                    or binding.get("correspondence") == "conflict"
                    else bundle.get("fact_refs", [])
                )
                facts = [self._fact(expand_fact(page, ref)) for ref in refs]
                semantic = {
                    "identity": identity,
                    "facts": facts,
                    "source_correspondence": binding.get("correspondence", "unknown"),
                    "definition_resolution": binding.get("resolution", "unknown"),
                    "conditions_evaluated": False,
                    "unresolved": [
                        {k: v for k, v in x.items() if k != "path"}
                        for x in bundle.get("unresolved", [])
                    ],
                    "contextual_cost": bundle.get("contextual_cost"),
                    "actual_effect": bundle.get("actual_effect"),
                    "job_capacity": bundle.get("job_capacity"),
                    "downstream_unlocks": {"quality": "unknown", "value": None},
                }
                row["definition"] = self._record(bundle, semantic, kind="definition")
            candidates.append(row)
        keep = {
            k: v
            for k, v in page.items()
            if k not in {"instances", "candidate_evidence", "rejected", "evidence",
                         "offset", "next_offset", "continuation", "next_cursor", "page_end_offset"}
        }
        result = self.project(keep)
        result["instances"] = candidates
        # Rejections remain evidence of failed candidates, not names of positive ones.
        if "rejected" in page:
            result["rejected_diagnostics"] = self.project(page["rejected"])
        return result

    def _construction_page(self, page):
        definition_keys = {
            "effects", "job_inputs", "construction_cost", "monthly_upkeep", "declared_cost",
            "declared_upkeep", "conditional_cost_vectors", "source_correspondence", "limitations",
            "job_unit_basis", "declared_channels",
            "cost_assessment",
        }

        def factor_conditions(value):
            if isinstance(value, dict):
                return {
                    key: self._record(child, self.project(child), kind="construction_condition")
                    if key in {"condition", "when"} and isinstance(child, str) and len(child) > 120
                    else factor_conditions(child) for key, child in value.items()
                }
            if isinstance(value, list):
                return [factor_conditions(child) for child in value]
            return self.project(value)

        result = self.project({k: v for k, v in page.items() if k not in {"instances", "semantics"}})
        if "semantics" in page:
            result["semantics"] = self._record(page["semantics"], page["semantics"], kind="construction_semantics")
        result["instances"] = []
        for row in page["instances"]:
            identity = {k: v for k, v in row.items() if k not in definition_keys and k != "candidate_ref"}
            if isinstance(identity.get("instance_id"), str):
                identity["instance_id"] = self._handle(identity["instance_id"])
            entry = self.project(identity)
            definition = {k: v for k, v in row.items() if k in definition_keys}
            focus = row.get("resource")
            if focus and "effects" in definition:
                target_effects = []
                for effect in definition["effects"]:
                    if effect.get("resource") == focus:
                        target_effects.append(effect)
                    elif outputs := [branch for branch in effect.get("outputs", []) if branch.get("resource") == focus]:
                        target_effects.append({**effect, "outputs": outputs})
                definition["effects"] = target_effects
            if definition:
                entry["definition"] = self._record(definition, factor_conditions(definition), kind="construction_definition")
            result["instances"].append(entry)
        return result

    def project(self, value):
        if isinstance(value, dict):
            if self.scope.get("role") == "diplomacy" and value.get("type") == "string" and value.get("format") == "uuid":
                schema = {k: v for k, v in value.items() if k != "format"}
                schema["description"] = (schema.get("description", "") +
                    " Copy the opaque I reference from the current political query. The runtime restores its UUID and validates scope; do not invent or reformat it.").strip()
                return self.project(schema)
            if self._register and value.get("role") == "assistant":
                return self._untrusted(value)
            if self._register and value.get("schema") == "construction_search.v2" and isinstance(value.get("instances"), list):
                return self._construction_page(value)
            if (
                self._register
                and isinstance(value.get("instances"), list)
                and ("candidate_evidence" in value or "domain_complete" in value
                     or value.get('schema') in {'market_intent.v1', 'native_action_query.v1', 'automatic_saved_targets.v1'})
            ):
                return self._page(value)
            if (
                self._register
                and {
                    "metric",
                    "definition",
                    "value",
                    "evidence",
                    "applicability",
                }
                <= value.keys()
            ):
                return {"fact": self._fact(value)}
            if (
                self._register
                and isinstance(value.get("schema"), str)
                and value.get("schema")
                in {"economic_evidence.v1", "research_evidence.v1"}
                and "binding" in value
            ):
                for key in (
                    "snapshot_id",
                    "country_id",
                    "session_id",
                    "timeline",
                    "world_id",
                ):
                    if (
                        key in self.scope
                        and value["binding"].get(key) != self.scope[key]
                    ):
                        raise ValueError("Observation evidence crosses its bound scope")
                self.originals.setdefault(content_hash(value), deepcopy(value))
                result = {}
                for key, child in value.items():
                    if key in {"binding", "binding_ref", "fact_contract", "encoding"}:
                        continue
                    if isinstance(child, dict) and "definition_defaults" in child:
                        table = self.project(child)
                        result[key] = {
                            "observation": self._record(
                                {"table": child, "binding": value["binding"]},
                                table,
                                kind="table",
                            )
                        }
                    else:
                        result[key] = self.project(child)
                result["game_date"] = value["binding"]["game_date"]
                return result
            if (
                isinstance(value.get("economy"), dict)
                and isinstance(value.get("research"), dict)
                and value["research"].get("binding_ref") == "/domains/economy/binding"
                and "binding" in value["economy"]
            ):
                value = {
                    **value,
                    "research": {
                        **value["research"],
                        "binding": value["economy"]["binding"],
                    },
                }
            result = {}
            for k, child in value.items():
                if self.scope.get("role") == "diplomacy" and k == "document_hash" and isinstance(child, str):
                    result["approval_ref"] = self._handle(child) if self._register else self._text(child)
                    continue
                if (self.scope.get("role") == "diplomacy" and self._register
                        and k not in {"tool_call_id", "id"} and isinstance(child, str)
                        and _UUID.fullmatch(child)):
                    result[k] = self._handle(child)
                    continue
                if k in _PRIVATE or _INTERNAL.search(k):
                    continue
                if k in {
                    "strategy_summary",
                    "objective",
                    "reasoning_summary",
                    "assessment",
                    "brief",
                    "model_guidance",
                    "compressed_history",
                    "expert_proposals",
                    "leader_directive",
                    "department_brief",
                    "model_history",
                    "role_history",
                }:
                    result[k] = self._untrusted(child)
                    continue
                if (
                    k in {"id", "tool_call_id"}
                    and isinstance(child, str)
                    and (_DIGEST.search(child) or _UUID.search(child))
                ):
                    result[k] = self._handle(child) if self.scope.get("role") == "diplomacy" and k == "id" else self.protocol_ids.setdefault(
                        child, f"C{self.serial}.{len(self.protocol_ids) + 1}"
                    )
                elif (
                    k == "instance_id"
                    and isinstance(child, str)
                    and child in self.handle_reverse
                ):
                    result[k] = self.handle_reverse[child]
                elif (
                    k == "continuation"
                    and isinstance(child, dict)
                    and child.get("pattern") == "^[0-9a-f]{32}$"
                ):
                    result[k] = self.project({**child, "pattern": r"^P[0-9]+\.[0-9]+$"})
                elif k == "pattern" and child == "^[0-9a-f]{32}$":
                    result[k] = r"^I[0-9]+\.[0-9]+$"
                else:
                    result[self._text(k)] = self.project(child)
            return result
        if isinstance(value, list):
            return [self.project(x) for x in value]
        if isinstance(value, str):
            if self._register and self.scope.get("role") == "diplomacy" and _UUID.fullmatch(value):
                return self._handle(value)
            return self._text(value)
        return value

    def _untrusted(self, value):
        previous = self._register
        self._register = False
        try:
            return self.project(value)
        finally:
            self._register = previous

    def _rebind_reference(self, match):
        ref = match[0]
        if ref in self.records:
            self._used.add(ref)
            return ref
        if self.store is not None:
            serial = ref[1:].split(".", 1)[0]
            saved = self.store.get_state(
                self.scope["session_id"],
                self.scope["country_id"],
                f"semantic_evidence.{serial}",
            )
            if (
                saved
                and saved["scope"] == self.scope
                and set(saved["actions"]) == set(self.actions)
                and ref in saved["records"]
            ):
                record = saved["records"][ref]
                if record["kind"] == "fact":
                    return self._fact(record["raw"])
                # Rebind nested fact/metric references before exposing a shared definition.
                semantic = self.project(record["view"])
                return self._record(record["raw"], semantic, kind=record["kind"])
        return "[evidence unavailable in this scope]"

    def _text(self, text):
        # Embedded JSON is common in context layers, handoffs and tool messages.
        decoder = json.JSONDecoder()
        parts, pos = [], 0
        while pos < len(text):
            match = re.search(r"[\[{]", text[pos:])
            if match is None:
                parts.append(text[pos:])
                break
            start = pos + match.start()
            try:
                value, length = decoder.raw_decode(text[start:])
            except ValueError:
                parts.append(text[pos : start + 1])
                pos = start + 1
                continue
            parts.append(text[pos:start])
            prefix = text[pos:start].lower()
            model_section = any(
                label in prefix
                for label in (
                    "expert proposals:",
                    "department brief (model opinion",
                    "model guidance",
                    "compressed history",
                    "model-authored",
                    "model opinion, not verified",
                )
            )
            projected = self._untrusted(value) if model_section else self.project(value)
            parts.append(
                json.dumps(projected, ensure_ascii=False, separators=(",", ":"))
            )
            pos = start + length
        rendered = _REFERENCE.sub(self._rebind_reference, "".join(parts))
        for original, alias in self.handle_reverse.items():
            rendered = rendered.replace(original, alias)
        for alias, original in self.continuations.items():
            rendered = rendered.replace(original, alias)
        return _UUID.sub(
            "[internal reference omitted]",
            _DIGEST.sub("[internal reference omitted]", rendered),
        )

    def request(self, messages, tools=None, *, stable_prefix=False):
        self._used = set()
        self.originals.setdefault(
            content_hash({"messages": messages, "tools": tools}),
            deepcopy({"messages": messages, "tools": tools}),
        )
        projected = self.project(messages)
        schemas = self.project(tools)
        # Every request carries one accessible dictionary, even after context compaction.
        # Dependencies are retained on repeated references, not re-registered per message.
        projected_text = json.dumps(projected)
        changed = True
        while changed:
            before = len(self._used)
            for ref in tuple(self._used):
                encoded = json.dumps(self.records[ref]["view"])
                self._used.update(r for r in self.records if f'"{r}"' in encoded)
            for ref in self.records:
                if re.search(
                    r"(?<![\w.])" + re.escape(ref) + r"(?![\w.])", projected_text
                ):
                    self._used.add(ref)
            changed = len(self._used) != before
        dictionary = {
            r: self.project(self.records[r]["view"]) for r in sorted(self._used)
        }
        dictionary_text = "\nEvidence dictionary:\n" + json.dumps(dictionary, ensure_ascii=False, separators=(",", ":"))
        projected.insert(
            0,
            {
                "role": "system",
                "content": PROTOCOL if stable_prefix else PROTOCOL + dictionary_text,
            },
        )
        if stable_prefix:
            # Keep snapshot-dependent facts out of the stable instruction prefix.
            # Append before the next completion, after complete tool exchanges.
            projected.append({"role": "user", "content": dictionary_text})
        encoded = json.dumps({"messages": projected, "tools": schemas})
        if _DIGEST.search(encoded) or _UUID.search(encoded):
            raise ValueError("Internal fingerprint remained in model request")
        self._persist()
        return projected, schemas
