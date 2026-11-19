"""Additive evidence on already-authorized NativePlay responses. Never executes."""

from __future__ import annotations

from copy import deepcopy
from sqlite3 import Error as DatabaseError

from iag.rules.decision_facts import content_hash
from iag.rules.load_order import LoadOrderError
from iag.rules.parser import ParseError, ParserUnavailableError
from iag.rules.service import RuleServiceError
from iag.rules.store import RuleIndexError

# Exact reviewed semantic projections, not fuzzy command-name matching.
TARGETS = {
    "build_building": (
        "buildings",
        "building_id",
        "ordinary_new_building",
        "add_buildable_to_queue_command",
        "building_id",
    ),
    "start_research": (
        "technology",
        "technology_id",
        "research_state",
        "research_technology_command",
        "technology",
    ),
}


class CandidateEvidenceEnricher:
    def __init__(self, rules, *, recorded_binding=None):
        self.rules = rules
        self.recorded_binding = deepcopy(recorded_binding or {})

    def __call__(self, page):
        result = deepcopy(page)
        rules = None
        source_error = None
        evidence = {
            "schema": "ogas.candidate_evidence.v1",
            "by_instance": {},
            "definitions": {},
            "fact_dictionary": {},
            "metric_definitions": {},
            "sources": {},
            "original_page_sha256": content_hash(page),
            "purpose": "definition evidence; runtime quantities require separate observation",
        }
        for offer in page.get("instances", ()):
            action = offer.get("action_type")
            if action not in TARGETS:
                continue
            family, field, projection, command, witness_field = TARGETS[action]
            params = offer.get("parameters", {})
            source = offer.get("parameter_sources", {})
            witness = source.get("candidate_witness", {})
            key = params.get(field)
            item = {"status": "unknown", "reason": "unproven_definition_mapping"}
            evidence["by_instance"][offer["instance_id"]] = item
            if not (
                isinstance(key, str)
                and key
                and source.get("semantic_projection") == projection
                and witness.get("command") == command
                and witness.get("values", {}).get(witness_field) == key
            ):
                continue
            native = offer.get("native_validation", {})
            frame = native.get("decision_frame", {})
            snapshot = offer.get("snapshot", {})
            ws = witness.get("snapshot", {})
            coherent = (
                native.get("native_is_valid") is True
                and bool(frame)
                and frame.get("frame_stable") is True
                and frame == source.get("decision_frame")
                and frame.get("world_identity") is not None
                and frame.get("world_identity")
                == snapshot.get("world_identity")
                == ws.get("world")
                and snapshot.get("runtime_instance_id") is not None
                and snapshot.get("runtime_instance_id") == ws.get("instance")
                and frame.get("game_date") == ws.get("date")
                and str(frame.get("game_date")) == snapshot.get("game_date")
                and native.get("country_id") == offer.get("actor_country_id")
                and native.get("world_identity") == frame.get("world_identity")
                and native.get("game_date_before")
                == native.get("game_date_after")
                == frame.get("game_date")
                and frame.get("idle_sequence") == ws.get("tick")
            )
            bound = self.recorded_binding
            checks = {
                name: (
                    "unknown"
                    if name not in bound
                    else "matched"
                    if bound[name] == value
                    else "conflict"
                )
                for name, value in {
                    "native_build": ws.get("build"),
                    "native_sdk": ws.get("sdk"),
                    "snapshot_sha256": content_hash(snapshot),
                    "decision_frame_sha256": content_hash(frame),
                }.items()
            }
            checks["offer_internal_binding"] = "matched" if coherent else "conflict"
            ref = f"{family}:{key}"
            item.update(
                status="definition_only",
                reason="runtime_effects_unknown",
                definition_ref=ref,
                snapshot_sha256=content_hash(snapshot),
                decision_frame_sha256=content_hash(frame),
                binding_checks=checks,
            )
            if "conflict" in checks.values():
                item.update(
                    status="conflict", reason="native_or_snapshot_binding_conflict"
                )
                continue
            if ref in evidence["definitions"]:
                binding = evidence["definitions"][ref]["binding"]
                if binding["correspondence"] == "conflict":
                    item.update(status="conflict", reason="rule_source_binding_conflict")
                elif binding["resolution"] != "resolved":
                    item.update(status="unknown", reason="rule_definition_unresolved")
                continue
            if source_error is not None:
                item.update(
                    status="unknown",
                    reason="rule_source_unavailable",
                    source_error=source_error,
                )
                continue
            try:
                if rules is None:
                    rules = self.rules() if callable(self.rules) else self.rules
                bundle = rules.definition_facts(
                    key,
                    family,
                    recorded_package=bound.get("rule_package_fingerprint"),
                    recorded_game_version=bound.get("game_version"),
                )
            except (
                LoadOrderError,
                ParseError,
                ParserUnavailableError,
                RuleServiceError,
                RuleIndexError,
                DatabaseError,
                OSError,
                ValueError,
            ) as error:
                source_error = type(error).__name__
                item.update(
                    status="unknown",
                    reason="rule_source_unavailable",
                    source_error=source_error,
                )
                continue
            facts = bundle.pop("facts")
            if bundle["binding"]["correspondence"] == "conflict":
                item.update(status="conflict", reason="rule_source_binding_conflict")
                bundle["withheld_fact_count"] = len(facts)
                facts = []
            elif bundle["binding"]["resolution"] != "resolved":
                item.update(status="unknown", reason="rule_definition_unresolved")
            refs = []
            for fact in facts:
                fact_id = content_hash(fact)
                refs.append(fact_id)
                definition = fact.pop("definition")
                definition_id = content_hash(definition)
                evidence["metric_definitions"][definition_id] = definition
                source_refs = []
                for row in fact.pop("evidence"):
                    source_id = content_hash(row)
                    evidence["sources"][source_id] = row
                    source_refs.append(source_id)
                evidence["fact_dictionary"][fact_id] = dict(
                    fact, definition_ref=definition_id, evidence_refs=source_refs
                )
            evidence["definitions"][ref] = dict(bundle, fact_refs=refs)
        result["candidate_evidence"] = evidence
        return result


def expand_fact(page, fact_id):
    """Reconstruct the unchanged E0 contract for auditing or deeper inspection."""
    evidence = page["candidate_evidence"]
    fact = deepcopy(evidence["fact_dictionary"][fact_id])
    fact["definition"] = evidence["metric_definitions"][fact.pop("definition_ref")]
    fact["evidence"] = [evidence["sources"][ref] for ref in fact.pop("evidence_refs")]
    return fact
