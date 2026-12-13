"""Serial author offline tests. Managed-save extraction is read-only."""
from pathlib import Path
import sys
from zipfile import ZipFile
import pytest

WT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WT/"src"))
from iag.stellaris.execution.fleet_bridge_t378_targets import targets, managed_save


def block(key, body):
    return key+"=\n{\n"+"".join("\t"+line+"\n" for line in body.splitlines())+"}\n"


def fixture():
    def anonymous(body):
        return block("", body).replace("=\n", "\n", 1)
    templates = (
        block("20", "fleet=7\n"+block("fleet_template_design", anonymous(
            block("ship_design_implementation", "design=100 upgrade=101 growth_stage=0")+"count=2")))+
        block("21", "fleet=10\n"+block("fleet_template_design", anonymous(
            block("ship_design_implementation", "design=100 upgrade=101 growth_stage=0")+"count=1"))))
    mapping = {7:[11,12], 10:[1010,1011], 9:[90], 14:[140,141,142], 15:[150], 16:[160], 17:[170]}
    country = block("0", block("fleets_manager", block("owned_fleets",
                    "\n".join("fleet="+str(i) for i in mapping)))+
                    block("fleet_template_manager",block("fleet_template","20 21"))+
                    block("ship_design_collection",block("ship_design","100 101")))
    fleets = "".join(block(str(i), block("ships"," ".join(map(str,ships)))+
                        ("fleet_template="+str({7:20,10:21}[i])+"\n" if i in (7,10) else "")+
                        'ship_class='+("shipclass_military_station" if i==17 else "shipclass_military")+'\n'+
                        (block("movement_manager",block("orbit",block("orbitable","starbase=0"))) if i==17 else ""))
                     for i,ships in mapping.items())
    ships = "".join(block(str(ship), f"fleet={i}\n"+block("ship_design_implementation",
                        "design=100 upgrade=101 growth_stage=0")) for i,ids in mapping.items() for ship in ids)
    designs = "".join(block(str(i),block("growth_stages",anonymous('ship_size="corvette"')))
                      for i in (100,101))
    return ('date="2215.01.01"\n'+block("country",country)+block("fleet",fleets)+
            block("ships",ships)+block("fleet_template",templates)+block("ship_design",designs)+
            block("starbase_mgr",block("starbases",block("0","station=90"))))


def test_complete_real_format_queue():
    result = targets(fixture(), 0)
    assert result["native_variant_count"] == 10
    assert result["operation_count"] == 9
    assert result["missing"] == []
    assert result["steps"][-1]["action"] == "disband_fleet"
    steps = {s["action"]:s for s in result["steps"]}
    assert steps["create_fleet"]["target"]["ship_id"] != steps["transfer_ships"]["target"]["ship_ids"][0]
    assert steps["split_fleet_template"]["target"]["template_id"] != steps["retrofit_template_design"]["target"]["template_id"]
    assert "country" not in steps["remove_fleet_template_ship"]["binding_wire"]
    assert "to_design.design~ref~101" in steps["retrofit_template_design"]["binding_wire"]
    assert steps["upgrade_defense_platforms"]["target"] == {"starbase_id":0}
    for step in result["steps"]:
        assert step["cost_status"] == "unknown"
        assert all(next(v["order"] for v in result["steps"] if v["action"]==name)<step["order"]
                   for name in step["after"])


def test_missing_scenes_do_not_invent_targets():
    raw = fixture().replace('ship_class=shipclass_military\n', 'ship_class=shipclass_science\n')
    result = targets(raw, 0)
    missing = {s["action"] for s in result["missing"]}
    assert {"create_fleet","transfer_ships","disband_fleet"} <= missing
    assert not any(s["action"] in missing for s in result["steps"])
    with pytest.raises(ValueError, match="actor_fleet_manager"):
        targets(raw, 999)


def test_only_explicit_managed_462_save(tmp_path):
    managed = tmp_path/".ogas-team"
    managed.mkdir()
    save = managed/"managed.sav"
    with ZipFile(save,"w") as archive:
        archive.writestr("meta",'version="Corona Borealis v4.6.2"\n')
        archive.writestr("gamestate",fixture())
    text, version, date = managed_save(save,tmp_path)
    assert date=="2215.01.01" and version.endswith("4.6.2")
    assert targets(text,0)["operation_count"] == 9
    with pytest.raises(ValueError, match="parent_managed"):
        managed_save(tmp_path/"not-managed.sav",tmp_path)
    with ZipFile(save,"w") as archive:
        archive.writestr("meta",'version="Corona Borealis v4.6.1"\n')
        archive.writestr("gamestate",fixture())
    with pytest.raises(ValueError, match="not_4_6_2"):
        managed_save(save,tmp_path)


def test_exact_own_pe_replay(tmp_path):
    root = WT.parents[2]
    team = root/".ogas-team"
    out = tmp_path/"own-pe-replay"
    recovery = WT/"services/stellaris_native_runtime/tools/sdk_recovery"
    sys.path.insert(0,str(recovery))
    import fleet_bridge_t378_locator as locator
    result = locator.recover(
        team/"shared/windows-exes/stellaris-4.6.2-windows-steam-27144646.exe",
        team/"theaters/pipeline/S-1/delivery-final-462/commands.json",
        team/"theaters/pipeline/S-1/delivery-final-462/windows_sdk.json",
        team/"theaters/actions/S-12/W7-ship-design/pe/recovery.json",
        team/"theaters/actions/S-12/W7-fleet-manager/pe/recovery.json", out)
    expected = WT/"services/stellaris_native_runtime/include/iag_native_runtime/fleet_bridge_t378_profile.generated.h"
    assert expected.read_bytes() == (out/expected.name).read_bytes()
    assert result["exe_sha256"] == "acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38"
    assert len(result["rules"]) == 7
