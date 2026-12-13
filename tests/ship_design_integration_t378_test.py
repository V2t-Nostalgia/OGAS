"""Parent-run integration tests. No game/process/Native use and no automatic build."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from iag.stellaris.execution import ship_design_integration_t378 as integration
from iag.stellaris.execution.ship_design_integration_t378_targets import CompleteBlueprintT378
from iag.stellaris.execution.ship_design_targets_t378 import WINDOWS_462
from iag.stellaris.execution.native_runtime import (
    NativeProbeBinding, NativeRuntimeClient, NativeRuntimeError, NativeRuntimeParameter,
)
from iag.stellaris.state.state_index import WorldStateIndex

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "services/stellaris_native_runtime/tools"


def module(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def blueprint():
    return {
        "name": "Owned Alpha", "entity": "", "graphical_culture": "mammalian_01",
        "role": "line", "fleet_specialization_tag": "screen",
        "upgrade_components_automatically": False,
        "growth_stages": [{
            "ship_size": "corvette", "parent": 0xFFFFFFFF,
            "sections": [{"slot": "mid", "template": "owned_section",
                          "components": [{"slot": "weapon_1", "component_id": "RED_LASER"}]}],
            "required_components": ["FISSION_REACTOR", "CORVETTE_THRUSTER"],
        }],
    }


def quote(text):
    return json.dumps(text, ensure_ascii=False)


def saved_design(value):
    """Unit fixture serialization, not an actual-save materializer or invented live IDs."""
    def component(c):
        return f'component={{\nslot={quote(c["slot"])}\ntemplate={quote(c["component_id"])}\n}}\n'
    def section(s):
        return (f'section={{\nslot={quote(s["slot"])}\ntemplate={quote(s["template"])}\n'
                + "".join(component(c) for c in s["components"]) + "}\n")
    def stage(s):
        return ("{\nship_size=" + quote(s["ship_size"]) + "\n"
                + "".join(section(n) for n in s["sections"])
                + "".join("required_component=" + quote(c) + "\n" for c in s["required_components"]) + "}\n")
    return ('name={\nkey=' + quote(value["name"]) + '\nliteral=yes\n}\n'
            + "graphical_culture=" + quote(value["graphical_culture"]) + "\n"
            + "role=" + quote(value["role"]) + "\nfleet_specialization_tag=" + quote(value["fleet_specialization_tag"]) + "\n"
            + "upgrade_ship_components=" + ("yes" if value["upgrade_components_automatically"] else "no") + "\n"
            + "growth_stages={\n" + "".join(stage(s) for s in value["growth_stages"]) + "}\n")


def gamestate(catalog_ids=(41,), values=None, country=3):
    values = {41: blueprint()} if values is None else values
    compact = (f"country={{\n{country}={{\nship_design_collection={{\nship_design={{ "
            + " ".join(map(str, catalog_ids)) + " }\n}\n}\n}\nship_design={\n"
            + "".join(f"{i}={{\n{saved_design(v)}}}\n" for i, v in values.items()) + "}\n")
    from iag.stellaris.game_knowledge import parse_clausewitz

    def serialize(entries, indent=""):
        lines = []
        for key, value in entries:
            prefix = "" if key in ("__value__", "__block__") else key + "="
            if isinstance(value, list):
                lines.extend((indent + prefix, indent + "{",
                              serialize(value, indent + "\t"), indent + "}"))
            else:
                scalar = value if value.isdecimal() or value in ("yes", "no") else quote(value)
                lines.append(indent + prefix + scalar)
        return "\n".join(lines)

    return serialize(parse_clausewitz(compact, preserve_anonymous=True)) + "\n"


def snapshot():
    return SimpleNamespace(actor=3, same_version=True,
        visible={"country_id": 3, "snapshot_id": "a"*64, "game_date": "2200.01.01"},
        snapshot=SimpleNamespace(index=WorldStateIndex(gamestate())))


def catalog():
    return SimpleNamespace(build_id=WINDOWS_462, constraint_storage_kinds=("ref", "u32", "i32", "bool", "ship_design_value"),
        probe_revision=40, constraint_codec_version=2, sdk_fingerprint="b"*64,
        commands=(integration.COMMAND,), instance_id=9)


def requested(action):
    value = blueprint()
    if action == integration.CREATE:
        value["name"] = "Owned Copy"
        return {"blueprint": value}
    value["upgrade_components_automatically"] = True
    return {"design_id": 41, "blueprint": value}


def posted(action, target):
    return {"game_date": "2200.01.01", "department_effect_basis":
            integration.basis(action, target, 3, snapshot())}


def after_save(ids, values):
    return {"date": "2200.01.02", "name": "unit-save", "sha256": "c"*64,
            "gamestate": gamestate(ids, values)}


def test_full_tools_bootstrap_and_default_off():
    # Import and instantiate the whole tools list; calling only our hook hides
    # circular imports and descriptor validation failures in other rows.
    from iag.stellaris.execution import windows_department
    from iag.stellaris.execution.action_registry import builtin_action_registry
    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
    provider = SimpleNamespace(context={"platform": "windows-x64"},
        store=SimpleNamespace(context=SimpleNamespace(build_id=WINDOWS_462), contracts=lambda: []))
    tools = windows_department.tools(provider)
    by_action = {tool.action_type: tool for tool in tools}
    assert {integration.CREATE, integration.UPDATE} <= by_action.keys()
    assert len(by_action) == len(tools)
    for action in (integration.CREATE, integration.UPDATE):
        entry = PRODUCT_ACTIONS[action]
        assert entry.presets == () and entry.default_enabled is False and not entry.managed_migrated
        assert entry.command == integration.COMMAND and entry.builds == (WINDOWS_462,)
        assert entry.native_resource_quote and entry.desktop_price_evidence_pending
        spec = builtin_action_registry().get(action)
        assert spec.validate_target(requested(action)).model_dump(mode="json") == requested(action)
        param = next(p for p in by_action[action].parameters if p.name == "blueprint")
        assert param.parameter_type == "object" and param.object_schema["additionalProperties"] is False
        assert "role" in param.object_schema["required"]
        assert param.encode(requested(action)["blueprint"]).startswith("sdv1:")


def test_fresh_import_model_module_has_no_domain_hook_dependency():
    # Structural import boundary accompanies the full boot test.
    import ast
    source = ROOT / "src/iag/stellaris/execution/ship_design_integration_t378_targets.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    top_imports = [n.module for n in tree.body if isinstance(n, ast.ImportFrom)]
    assert "ship_design_value_codec_t378" not in top_imports
    assert "save_reconciliation" not in top_imports
    assert "ship_design_actions_t378" not in top_imports


@pytest.mark.parametrize("path,value", [
    (("actor",), 99), (("blueprint", "extra"), "discard"),
    (("blueprint", "entity"), "unsupported"),
    (("blueprint", "growth_stages", 0, "parent"), 41),
    (("blueprint", "upgrade_components_automatically"), 1),
    (("blueprint", "name"), "nul\0name"),
])
def test_strict_targets_reject_unsupported_or_mistyped_fields(path, value):
    target = requested(integration.CREATE)
    obj = target
    for key in path[:-1]:
        obj = obj[key]
    obj[path[-1]] = value
    with pytest.raises(ValueError):
        integration.target_for(integration.CREATE, target)


@pytest.mark.parametrize("field", ["role", "entity", "fleet_specialization_tag", "upgrade_components_automatically"])
def test_complete_public_value_does_not_fill_missing_fields(field):
    value = blueprint()
    del value[field]
    with pytest.raises(ValidationError):
        CompleteBlueprintT378.model_validate(value)


def test_nested_arrays_are_required_and_frozen():
    value = blueprint()
    del value["growth_stages"][0]["sections"][0]["components"]
    with pytest.raises(ValidationError):
        CompleteBlueprintT378.model_validate(value)
    frozen = CompleteBlueprintT378.model_validate(blueprint())
    with pytest.raises(ValidationError):
        frozen.name = "mutated"
    with pytest.raises(ValidationError):
        frozen.growth_stages[0].sections[0].components[0].slot = "mutated"


def test_owned_candidates_bind_full_values_and_update_basis():
    create_rows = integration.candidates(integration.CREATE, snapshot())["candidates"]
    assert create_rows and create_rows[0]["parameters"]["blueprint"]["name"] != blueprint()["name"]
    assert integration.candidates(integration.UPDATE, snapshot())["already_in_effect"]
    selected = requested(integration.UPDATE)
    row = integration.candidates(integration.UPDATE, snapshot(), target=selected)["candidates"][0]
    assert row["parameters"]["design_id"] == 41
    assert row["evidence"]["declared_basis"]["blueprint"] == blueprint()
    assert row["evidence"]["one_time_cost_status"] == "unknown"
    for field in ("name", "role", "fleet_specialization_tag"):
        bad = deepcopy(selected)
        bad["blueprint"][field] += " incompatible"
        assert not integration.candidates(integration.UPDATE, snapshot(), target=bad)["candidates"]
    bad = deepcopy(selected)
    bad["blueprint"]["growth_stages"][0]["ship_size"] = "battleship"
    assert not integration.candidates(integration.UPDATE, snapshot(), target=bad)["candidates"]
    with pytest.raises(ValueError):
        integration.bindings(integration.UPDATE, selected, 8, snapshot().snapshot.index)


def test_value_binding_uses_existing_envelope_and_complete_identity():
    selected = requested(integration.CREATE)
    selected["blueprint"]["growth_stages"][0]["required_components"] = ["COMPONENT_" + "x"*80 + str(i) for i in range(8)]
    bound = integration.bindings(integration.CREATE, selected, 3, snapshot().snapshot.index, catalog())
    value = bound[0]
    assert len(value.complete_value) > 512 and not value.text_value and value.value == 0
    assert integration.decode_value(value.complete_value).model_dump(mode="json") == selected["blueprint"]
    fields = NativeRuntimeClient._constraint_target_fields(
        command_name=integration.COMMAND, catalog=catalog(), expected_world=7,
        expected_date=123, candidate_identity="d"*64, bindings=bound, country_id=3)
    assert "design~ship_design_value~sdv1:" in fields[8] and len(fields[8]) <= 8192
    changed = deepcopy(selected)
    changed["blueprint"]["growth_stages"][0]["sections"][0]["components"][0]["component_id"] = "BLUE_LASER"
    other = integration.bindings(integration.CREATE, changed, 3, snapshot().snapshot.index, catalog())
    from iag.stellaris.execution.native_capabilities import canonical
    assert hashlib.sha256(canonical([b.model_dump(mode="json") for b in bound]).encode()).digest() != \
           hashlib.sha256(canonical([b.model_dump(mode="json") for b in other]).encode()).digest()
    with pytest.raises(NativeRuntimeError):
        NativeRuntimeClient._constraint_target_fields(
            command_name="remove_ship_design", catalog=SimpleNamespace(**{**vars(catalog()), "commands": ("remove_ship_design",)}),
            expected_world=7, expected_date=123, candidate_identity="d"*64, bindings=bound, country_id=3)
    huge = deepcopy(selected)
    huge["blueprint"]["growth_stages"][0]["required_components"] *= 20
    with pytest.raises(ValueError, match="8192"):
        integration.bindings(integration.CREATE, huge, 3, snapshot().snapshot.index, catalog())


def test_binding_echo_and_scalar_encodings_preserved():
    scalar = NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=3)
    assert scalar.model_dump(mode="json") == {
        "field": "country", "storage_kind": "ref", "reference_type": "CCountry", "value": 3,
        "text_value": "", "reference_ids": []}
    parameter = NativeRuntimeParameter(name="name", type="native_text", required=True,
        description="existing text", maximum_length=512)
    assert "object_schema" not in parameter.model_dump()
    assert parameter.encode("abc") == "hex:616263"
    with pytest.raises(NativeRuntimeError):
        parameter.encode("x"*513)
    with pytest.raises(ValueError):
        NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=3,
                           complete_value=integration.encode_blueprint(blueprint()))
    with pytest.raises(ValueError):
        NativeProbeBinding(field="design", storage_kind="ship_design_value", reference_type="", value=41,
                           complete_value=integration.encode_blueprint(blueprint()))


@pytest.mark.parametrize("action", [integration.CREATE, integration.UPDATE])
def test_complete_catalog_effect_and_retired_global_object(action):
    target = requested(action)
    ids = (41, 42) if action == integration.CREATE else (42,)
    save = after_save(ids, {41: blueprint(), 42: target["blueprint"]})
    effect = integration.read_effect(action, target, 3, save, posted(action, target))
    assert effect["verified"] is True and effect["observed"]["new_catalog_design_id"] == 42
    # ID 41 remains globally available, e.g. on a live ship; catalog retirement
    # alone is the declared update effect.
    assert "41" in save["gamestate"]
    assert integration.read_effect(action, target, 8, save, posted(action, target))["verified"] is not True
    missing = after_save((41,), {41: blueprint(), 42: target["blueprint"]})
    assert integration.read_effect(action, target, 3, missing, posted(action, target))["verified"] is not True
    # An unrelated newly observed catalog member has no body in this fixture;
    # it is outside the declared blueprint effect and cannot negate the match.
    extra = after_save((*ids, 99), {41: blueprint(), 42: target["blueprint"]})
    assert integration.read_effect(action, target, 3, extra, posted(action, target))["verified"] is True


@pytest.mark.parametrize("field", ["name", "role", "fleet_specialization_tag", "graphical_culture",
                                   "upgrade", "hull", "section", "component", "required"])
def test_reader_checks_all_declared_blueprint_fields(field):
    target = requested(integration.UPDATE)
    wrong = deepcopy(target["blueprint"])
    if field == "upgrade":
        wrong["upgrade_components_automatically"] = False
    elif field in ("name", "role", "fleet_specialization_tag", "graphical_culture"):
        wrong[field] += "_wrong"
    elif field == "hull":
        wrong["growth_stages"][0]["ship_size"] = "destroyer"
    elif field == "section":
        wrong["growth_stages"][0]["sections"][0]["template"] = "other_section"
    elif field == "component":
        wrong["growth_stages"][0]["sections"][0]["components"][0]["component_id"] = "BLUE_LASER"
    else:
        wrong["growth_stages"][0]["required_components"][0] = "OTHER_REACTOR"
    save = after_save((42,), {41: blueprint(), 42: wrong})
    assert integration.read_effect(integration.UPDATE, target, 3, save,
                                   posted(integration.UPDATE, target))["verified"] is False


def test_owned_group_derives_ids_and_never_serializes_session_secrets():
    group = module(TOOLS / "ship_design_integration_t378_group.py").materialize_group(
        snapshot(), catalog(), {"world_identity": 7, "game_date": 123})
    assert group["source_owned_design_id"] == 41 and not group["executed"]
    assert group["operations"][1]["target"]["design_id"] == 41
    assert all(row["effect_declaration"].endswith("blueprint only") for row in group["operations"])
    for row in group["operations"]:
        assert row["bindings"][0]["complete_value"].startswith("sdv1:")
        assert integration.target_for(row["action_type"], row["target"]) == row["target"]
        assert len(row["validation_fields"]) == 10
        assert row["validation_fields"][0] == integration.COMMAND
        assert "design~ship_design_value~sdv1:" in row["validation_fields"][8]
    assert "token" not in group and "session_token" not in json.dumps(group)


def task_output():
    for root in (ROOT, *ROOT.parents):
        path = root / ".ogas-team/theaters/actions/S-12/W8-design-shared"
        if path.is_dir():
            return path
    raise RuntimeError("Parent delivery artifact directory is required for frozen-source preservation tests")


def test_catalog_overlay_preserves_all_other_commands_and_core_metadata():
    out = task_output()
    old = json.loads((out / "inputs/catalog.json").read_text(encoding="utf-8"))
    profile = json.loads((out / "inputs/value-profile.json").read_text(encoding="utf-8"))
    extension = module(TOOLS / "sdk_recovery/ship_design_integration_t378_catalog.py")
    updated = extension.extend_catalog(old, profile)
    assert [c for c in updated["commands"] if c["token_name"] != integration.COMMAND] == \
           [c for c in old["commands"] if c["token_name"] != integration.COMMAND]
    for key in old.keys() - {"commands", "unresolved_commands"}:
        assert updated[key] == old[key]
    command = next(c for c in updated["commands"] if c["token_name"] == integration.COMMAND)
    assert command["factory"] is None
    assert command["ship_design_value_constructor"]["rva"] == profile["profile"]["command_construct"]
    from iag.stellaris.execution.native_sdk import field_layout, population_layout_complete, flat_layout_complete
    assert population_layout_complete(command, "windows-x64")
    assert not flat_layout_complete(command, "windows-x64")
    fields = {f["name"]: field_layout(f, "windows-x64") for f in command["population_fields"]}
    assert fields["design"] == ("ship_design_value", profile["profile"]["command_design"],
                                 profile["profile"]["design_size"], True)
    assert fields["country"][0] == "ref"
    changed = deepcopy(profile)
    changed["profile"]["command_construct"] += 1
    with pytest.raises(ValueError, match="constructor"):
        extension.extend_catalog(old, changed)


def test_legacy_root_interface_and_fingerprint_inputs_remain_identical():
    import ast
    from iag.stellaris.execution.action_registry import builtin_action_registry
    from iag.stellaris.execution.native_capabilities import canonical
    out = task_output()
    before = ast.parse((out / "baseline/src/iag/stellaris/execution/action_registry.py").read_text(encoding="utf-8"))
    after = ast.parse((ROOT / "src/iag/stellaris/execution/action_registry.py").read_text(encoding="utf-8"))
    old_class = next(n for n in before.body if isinstance(n, ast.ClassDef) and n.name == "CreateShipDesignTarget")
    new_class = next(n for n in after.body if isinstance(n, ast.ClassDef) and n.name == old_class.name)
    assert ast.dump(old_class) == ast.dump(new_class)
    registry = builtin_action_registry()
    expected = {"name": "Legacy", "entity": "legacy_entity", "graphical_culture": "mammalian_01",
                "upgrade_components_automatically": False,
                "growth_stages": [{"ship_size": "corvette", "sections": [
                    {"template": "owned_section", "slot": "mid", "components": []}], "required_components": []}]}
    # The historical model requires tuple inputs under strict Python validation.
    request = {**expected, "growth_stages": ({
        **expected["growth_stages"][0], "sections": ({
            **expected["growth_stages"][0]["sections"][0], "components": ()},), "required_components": ()},)}
    legacy = registry.get("create_ship_design").validate_target(request).model_dump(mode="json")
    assert legacy == expected and "blueprint" not in legacy
    assert hashlib.sha256(canonical(legacy).encode()).hexdigest() == hashlib.sha256(canonical(expected).encode()).hexdigest()
    assert integration.CREATE != "create_ship_design" and integration.UPDATE != "create_ship_design"


def test_existing_permit_payload_and_multiplayer_core_are_preserved():
    # Relevant guards execute in the parent's native suites; ensure this patch
    # retains their actual statements and the exact full-value permit equality.
    out = task_output()
    relative = "services/stellaris_native_runtime/research_session.cpp"
    before = (out / "baseline" / relative).read_text(encoding="utf-8")
    after = (out / "patched" / relative).read_text(encoding="utf-8")
    for fragment in (
        "payload += '|' + binding.field + '~' + binding.storage_kind + '~' + binding.value;",
        "found->second != payload", "permits_.erase(found);",
        "AuthorizeContext(game, country, candidate.expected_world,",
        "ActorControlAllowsSubmission(game,country,candidate.expected_world,candidate.expected_instance,error)",
        "PostCommandForActor(game, value, country)",
    ):
        assert fragment in before and fragment in after
    manifest = json.loads((out / "PATCH_MANIFEST.json").read_text(encoding="utf-8"))
    assert all("multiplayer" not in path and "edition" not in path
               for path in manifest["shared_files"])
    import ast
    broker = "src/iag/stellaris/execution/broker.py"
    old_tree = ast.parse((out / "baseline" / broker).read_text(encoding="utf-8"))
    new_tree = ast.parse((out / "patched" / broker).read_text(encoding="utf-8"))
    allowed = {"_parameter_compatible", "tool_descriptors", "_runtime_target_model"}
    def functions(tree):
        return {(getattr(parent, "name", ""), node.name): ast.dump(node)
                for parent in [tree, *[n for n in tree.body if isinstance(n, ast.ClassDef)]]
                for node in parent.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    old_functions, new_functions = functions(old_tree), functions(new_tree)
    for key in old_functions.keys() & new_functions.keys():
        if key[1] not in allowed:
            assert old_functions[key] == new_functions[key]


def test_broker_object_schema_consumer_keeps_complete_model():
    from iag.stellaris.execution.broker import (
        NativeRuntimeBackend, ExecutionToolParameter, _runtime_target_model,
    )
    from iag.stellaris.execution.action_registry import builtin_action_registry
    from iag.stellaris.execution.native_runtime import NativeRuntimeTool
    params = integration.parameters(integration.CREATE)
    tool = NativeRuntimeTool(action_type=integration.CREATE, action_version=1,
        description="Complete catalog design save", risk_class="state_change",
        verification_state="build_validation_pending", parameters=params)
    generated = _runtime_target_model(tool)
    assert generated.model_validate(requested(integration.CREATE)).model_dump(mode="json") == requested(integration.CREATE)
    spec = builtin_action_registry().get(integration.CREATE)
    assert NativeRuntimeBackend._parameter_compatible(params[0], spec)
    wrong = params[0].model_copy(update={"name": "unexpected"})
    assert not NativeRuntimeBackend._parameter_compatible(wrong, spec)
    descriptor = ExecutionToolParameter(name="blueprint", parameter_type="object", required=True,
                                       description="Complete value", object_schema=params[0].object_schema)
    assert descriptor.object_schema == integration.object_schema()
    scalar = ExecutionToolParameter(name="number", parameter_type="uint32", required=True, description="Legacy")
    assert "object_schema" not in scalar.model_dump()


def test_cpp_fixture_wire_artifact(tmp_path):
    value = blueprint()
    value["growth_stages"][0]["required_components"] = ["COMPONENT_" + "x"*80 + str(i) for i in range(8)]
    wire = integration.encode_blueprint(value)
    assert 512 < len(wire) < 8192
    destination = Path(os.environ.get("SHIP_DESIGN_INTEGRATION_T378_WIRE", str(tmp_path / "fixture.sdv1")))
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(wire, encoding="ascii")
