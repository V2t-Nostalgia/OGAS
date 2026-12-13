"""Read a managed save into real fleet runtime targets. No runtime connection."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZipFile
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state.fleet_profiles import anonymous_sections, optional_section
from . import fleet_manager_t378_actions as fm
from . import fleet_composition_t378_actions as fc
from .fleet_manager_t378_state import composition, quotas


def targets(text: str, actor: int) -> dict:
    """Ten native variants / nine operations; choose independent fleet mutations."""
    index = WorldStateIndex(text)
    observed = fc.measure(actor, index)
    if observed is None:
        raise ValueError("actor_fleet_manager_not_in_save")
    steps, missing = [], []
    def append(action, target, *, after=(), note=""):
        module = fc if action in fc.COMMANDS else fm
        normalized = module.target_for(action, target)
        if not module.eligible(action, normalized, observed):
            raise ValueError("derived_target_not_eligible:"+action)
        values = module.bindings(action, normalized, actor, index)
        wire = "|".join(f"{b.field}~{b.storage_kind}~"+
                        (",".join(map(str, b.reference_ids)) if b.storage_kind == "reference_array"
                         else str(b.value)) for b in values)
        steps.append({"action": action, "command": module.COMMANDS[action],
                      "target": normalized, "binding_wire": wire, "after": list(after),
                      "cost_status": "unknown", "note": note,
                      "inventory_operation": "set_fleet_template_quota" if action in
                      {"add_fleet_template_ship", "remove_fleet_template_ship"} else action})
    def absent(action, scene):
        missing.append({"action": action, "required_scene": scene})
    templates = observed["templates"]
    bases = sorted(map(int, observed["starbases"]))
    if templates and bases:
        home = next(((int(t), base) for t, row in templates.items() for base in bases
                     if row["home_starbase_id"] != base), None)
        if home:
            append("set_home_base", {"template_id": home[0], "starbase_id": home[1]})
        else:
            absent("set_home_base", "一个当前母港不同于所选自有 starbase 的自有模板")
    else:
        absent("set_home_base", "至少一个自有模板和一个自有 starbase")
    # Quota pair cancels its own +1/-1; retrofit follows that pair. Overwrite then
    # restores actual composition. Split uses a different template/fleet.
    quota_target = next(((int(t), design, stage) for t, row in templates.items()
                         for (design, stage), count in (quotas(row) or {}).items()
                         if count > 0 and fc._has_design(observed, design, stage)), None)
    quota_template = quota_target[0] if quota_target else None
    if quota_target:
        t, design, stage = quota_target
        common = {"fleet_template_id": t, "design_id": design, "growth_stage": stage, "count": 1}
        append("add_fleet_template_ship", common)
        append("remove_fleet_template_ship", common, after=("add_fleet_template_ship",),
               note="同一 design/stage 加一后减一；逐项从最新前档重建 effect basis")
        designs = index.optional_numeric_map("ship_design")
        def size(design_id, stage_id):
            stages = anonymous_sections(optional_section(designs.get(design_id) or "", "growth_stages"))
            values = [v for k, v in parse_clausewitz(stages[stage_id]) if k == "ship_size"] if stage_id < len(stages) else []
            return values[0] if len(values) == 1 and isinstance(values[0], str) else None
        source_size = size(design, stage)
        replacement = next(((int(d), s) for d, n in sorted(observed["design_stages"].items())
                            for s in range(n) if int(d) != design and source_size is not None and
                            size(int(d), s) == source_size), None)
        if replacement:
            append("retrofit_template_design", {"template_id": t, "from_design_id": design,
                   "from_growth_stage": stage, "to_design_id": replacement[0],
                   "to_growth_stage": replacement[1]}, after=("remove_fleet_template_ship",))
        else:
            absent("retrofit_template_design", "目录内两个不同设计，选中 growth_stage 的 ship_size 相同")
    else:
        for action in ("add_fleet_template_ship", "remove_fleet_template_ship", "retrofit_template_design"):
            absent(action, "自有模板内一条正数量配额，design/stage 属于当前自有目录")
    overwrite = next((int(t) for t in templates if
                      fm.eligible("overwrite_fleet_template", {"template_id": int(t)}, observed)
                      and (quota_template is None or int(t) == quota_template)), None)
    if overwrite is not None:
        append("overwrite_fleet_template", {"template_id": overwrite},
               after=tuple(s["action"] for s in steps if s["action"] == "retrofit_template_design"))
    else:
        absent("overwrite_fleet_template", "自有模板关联到有完整 design/stage 的自有舰队")
    split = next((int(t) for t in templates if int(t) != quota_template and
                  fc.eligible("split_fleet_template", {"template_id": int(t)}, observed)), None)
    if split is not None:
        append("split_fleet_template", {"template_id": split},
               note="模板与配额/retrofit/overwrite 目标不同，避免互相消去超额舰船")
    else:
        absent("split_fleet_template", "第二个自有模板，其关联舰队某 design/stage 实际数量大于正配额")
    used_templates = {fc._template_id(s["target"]) for s in steps if "template_id" in s["target"] or "fleet_template_id" in s["target"]}
    reserved = {templates[str(t)]["fleet_id"] for t in used_templates}
    military = [(int(i), row) for i, row in observed["fleets"].items()
                if int(i) not in reserved and row["ship_class"] == "shipclass_military" and
                composition(row) is not None]
    source = next(((i, row) for i, row in military if len(row["ship_ids"]) >= 3), None)
    destination = next(((i, row) for i, row in military if source and i != source[0]), None)
    used = set()
    if source:
        used.add(source[0])
        append("create_fleet", {"ship_id": source[1]["ship_ids"][0]})
    else:
        absent("create_fleet", "未用于本队列模板操作的自有军事舰队，至少三艘舰船")
    if source and destination:
        used.add(destination[0])
        append("transfer_ships", {"fleet_id": destination[0],
               "ship_ids": [source[1]["ship_ids"][1]]}, after=("create_fleet",),
               note="与创建动作选用同一源舰队的不同舰船，源舰队还留有第三艘舰船")
    else:
        absent("transfer_ships", "上述源舰队外另一个独立自有军事舰队作为 destination")
    disband = next((i for i, row in military if i not in used), None)
    if disband is not None:
        append("disband_fleet", {"fleet_id": disband}, note="队列最后；独立自有军事舰队")
    else:
        absent("disband_fleet", "不参与模板/创建/调动的第三个独立自有军事舰队")
    upgrade_bases = set()
    for ship, platform in observed["platforms"].items():
        fleet = observed["fleets"][str(platform["fleet_id"])]
        implementation = fleet["ships"][ship]
        if implementation["upgrade_id"] not in (None, 0xFFFFFFFF, implementation["design_id"]):
            upgrade_bases.add(platform["starbase_id"])
    if upgrade_bases:
        append("upgrade_defense_platforms", {"starbase_id": min(upgrade_bases)})
    else:
        absent("upgrade_defense_platforms", "自有 starbase 轨道内至少一个已有不同有效 upgrade design 的自有防御平台")
    # Destructive disband runs last. No step consumes a future dynamically created ID.
    steps.sort(key=lambda s: s["action"] == "disband_fleet")
    for n, row in enumerate(steps, 1):
        row["order"] = n
    return {"actor": actor, "steps": steps, "missing": missing,
            "operation_count": len({s["inventory_operation"] for s in steps}),
            "native_variant_count": len(steps),
            "refresh": "逐项使用最新前档 effect basis 和当前 world/date/sdk/instance；先 validate，再原授权路径"}


def managed_save(path: Path, root: Path) -> tuple[str, str, str]:
    resolved, team = path.resolve(), (root/".ogas-team").resolve()
    if not resolved.is_relative_to(team):
        raise ValueError("save_must_be_explicit_parent_managed_ogas_team_file")
    with ZipFile(resolved) as archive:
        meta = archive.read("meta").decode("utf-8-sig")
        text = archive.read("gamestate").decode("utf-8-sig")
    version = re.search(r'^version="([^"]+)"', meta, re.M)
    if version is None or not re.search(r"\bv4\.6\.2\b", version[1]):
        raise ValueError("save_is_not_4_6_2")
    date = re.search(r'^date="([^"]+)"', text, re.M)
    if date is None:
        raise ValueError("save_date_missing")
    return text, version[1], date[1]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", required=True, type=Path)
    p.add_argument("--save", required=True, type=Path)
    p.add_argument("--actor", required=True, type=int)
    p.add_argument("--out", required=True, type=Path)
    a = p.parse_args()
    text, version, date = managed_save(a.save, a.root)
    result = targets(text, a.actor)
    result.update(schema="ogas.fleet_bridge.runtime_targets.t378.v1",
                  source_save=str(a.save.resolve()), source_sha256=hashlib.sha256(a.save.read_bytes()).hexdigest(),
                  version=version, date=date, execution=False)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(f"Derived {result['native_variant_count']} variants / {result['operation_count']} operations; "
          f"{len(result['missing'])} missing scenes; no Native calls")


if __name__ == "__main__":
    main()
