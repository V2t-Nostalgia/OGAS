import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from headless_frontier import CatalogFrontier
from headless_watch import DailyCommandWatches, HISTORY_SCHEMA, read_watch_history
from phase2_state import ReadOnlyWorld, discovery_query
from iag.stellaris.execution.native_process import ReadOnlyProcessMemory
from test_headless_frontier import command, field, sdk, catalog, SCENARIO, CONTEXT, service_plan


class ObservationTests(unittest.TestCase):
    def test_unchanged_maps_reuse_only_parsing_not_process_and_world_checks(self):
        world,_=self.fixture()
        del world.refresh
        world.context={"executable":"/game/exe","world_identity":11}
        world.u64=Mock(return_value=11)
        mappings="00001000-00002000 r-xp 00000000 00:00 0 /game/exe\n"
        with patch("phase2_state.check_process") as identity,patch.object(Path,"read_text",return_value=mappings):
            world.refresh();world.refresh()
            self.assertEqual(world.query_metrics["map_refreshes"],2)
            self.assertEqual(world.query_metrics["map_parses"],1)
            self.assertEqual(identity.call_count,2)
            world.u64.return_value=12
            with self.assertRaisesRegex(RuntimeError,"Loaded world changed"):world.refresh()
            self.assertEqual(world.u64.call_count,3)
        with patch("phase2_state.check_process"),patch.object(Path,"read_text",return_value=mappings+"00003000-00004000 rw-p 00000000 00:00 0\n"):
            world,_=self.fixture()
            del world.refresh
            world.context={"executable":"/game/exe","world_identity":11}
            world.u64=Mock(return_value=11)
            world.u64.return_value=11;world.refresh()
            self.assertEqual(world.query_metrics["map_parses"],1)
            self.assertEqual(world.regions,[(0x1000,0x2000),(0x3000,0x4000)])
    def test_capacity_evicts_only_cold_observations_and_keeps_the_byte_budget(self):
        world,memory=self.fixture()
        with patch.object(world,"MEMO_MAX_ENTRIES",2),patch.object(world,"MEMO_MAX_BYTES",72), \
                patch("iag.stellaris.execution.native_process.os.open",return_value=9),patch("iag.stellaris.execution.native_process.os.close"), \
                patch("iag.stellaris.execution.native_process.os.pread",create=True,side_effect=lambda fd,size,address:bytes(memory[address:address+size])):
            with world.discovery_window((1,0)):
                world._observed_query("hot",lambda:world.u32(64))
                world._observed_query("cold",lambda:world.u32(68))
                world._observed_query("hot",lambda:self.fail("Unchanged hot observation should be reused"))
                world._observed_query("new",lambda:world.u32(72))
            self.assertEqual(set(world._query_memo),{"hot","new"})
            self.assertEqual(world._memo_bytes,72)
            self.assertEqual(world.query_metrics["query_evictions"],1)
            struct.pack_into("<I",memory,64,0x02000003)
            with world.discovery_window((1,1)):
                self.assertEqual(world._observed_query("hot",lambda:world.u32(64)),0x02000003)
            self.assertEqual(world.query_metrics["query_invalidations"],1)
    def test_indexed_mapping_lookup_preserves_holes_and_cross_boundary_rejection(self):
        world,memory=self.fixture()
        world.regions=[(0,128),(256,384)];world._region_starts=[0,256];world._last_region=None
        with patch("iag.stellaris.execution.native_process.os.open",return_value=9),patch("iag.stellaris.execution.native_process.os.close"), \
                patch("iag.stellaris.execution.native_process.os.pread",create=True,side_effect=lambda fd,size,address:bytes(memory[address:address+size])):
            self.assertEqual(len(world.read(124,4)),4)
            self.assertEqual(len(world.read(380,4)),4)
            for address,size in ((125,4),(200,1),(-1,1),(0,1024**2+1)):
                with self.subTest(address=address,size=size),self.assertRaises(OSError):world.read(address,size)
    def fixture(self):
        class World(ReadOnlyWorld):
            @discovery_query
            def observed(self):
                self.evaluations += 1
                a, b = self.u32(64), self.u32(68)
                if a != self.u32(64):
                    raise ValueError("Unstable full generation-bearing reference")
                return {"reference":a, "enabled":b}
        world = World.__new__(World)
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        world.layout = LAYOUT_452
        world._discovery_active, world._observation_epoch = False, None
        world._query_memo, world._checked_dependencies, world._dependency_frames = {}, {}, []
        world.query_metrics = {k:0 for k in ("read_calls","read_bytes","fd_opens","map_refreshes",
            "refresh_reused","query_hits","query_misses","query_invalidations","dependency_reads","query_evictions","map_parses")}
        world.process, world.regions, world.evaluations = Path("/unused"), [(0,4096)], 0
        world.memory = ReadOnlyProcessMemory(world.process)
        self.addCleanup(world.close)
        world.refresh = Mock()
        memory = bytearray(4096)
        struct.pack_into("<II",memory,64,0x01000003,0)
        return world, memory

    def test_cross_day_byte_dependencies_invalidate_before_first_new_day_evaluation(self):
        world, memory = self.fixture()
        with patch("iag.stellaris.execution.native_process.os.open",return_value=9) as opened, patch("iag.stellaris.execution.native_process.os.close"), \
                patch("iag.stellaris.execution.native_process.os.pread",create=True,side_effect=lambda fd,size,address:bytes(memory[address:address+size])):
            with world.discovery_window((1,0)):
                self.assertEqual(world.observed()["enabled"],0)
                world.observed()["enabled"] = 99  # Caller mutation must not poison the memo.
            with world.discovery_window((1,1)):
                self.assertEqual(world.observed()["enabled"],0)
            self.assertEqual(world.evaluations,1)
            struct.pack_into("<I",memory,68,1)
            with world.discovery_window((1,2)):
                self.assertEqual(world.observed()["enabled"],1)
            self.assertEqual(world.evaluations,2)
            struct.pack_into("<I",memory,64,0x02000003)
            with world.discovery_window((1,3)):
                self.assertEqual(world.observed()["reference"],0x02000003)
            self.assertEqual(world.evaluations,3)
            self.assertEqual(opened.call_count,1)
            self.assertEqual(world.query_metrics["fd_opens"],1)
            self.assertGreaterEqual(world.query_metrics["query_invalidations"],2)

    def test_broker_checks_outside_observation_scope_are_always_fresh_and_post_clears_memos(self):
        world, memory = self.fixture()
        with patch("iag.stellaris.execution.native_process.os.open",return_value=9), patch("iag.stellaris.execution.native_process.os.close"), \
                patch("iag.stellaris.execution.native_process.os.pread",create=True,side_effect=lambda fd,size,address:bytes(memory[address:address+size])):
            with world.discovery_window((1,0)):
                world.observed()
            struct.pack_into("<I",memory,68,1)
            self.assertEqual(world.observed()["enabled"],1)
            self.assertEqual(world.evaluations,2)
            world.invalidate_observations()
            with world.discovery_window((1,0)):
                self.assertEqual(world.observed()["enabled"],1)
            self.assertEqual(world.evaluations,3)

    def test_another_dispatch_on_the_same_date_cannot_reuse_an_earlier_watch_byte_proof(self):
        world,memory=self.fixture()
        with patch("iag.stellaris.execution.native_process.os.open",return_value=9),patch("iag.stellaris.execution.native_process.os.close"), \
                patch("iag.stellaris.execution.native_process.os.pread",create=True,side_effect=lambda fd,size,address:bytes(memory[address:address+size])):
            with world.discovery_window((1,0)):
                self.assertEqual(world.observed()["enabled"],0)
            struct.pack_into("<I",memory,68,1)
            with world.discovery_window((1,0)):
                self.assertEqual(world.observed()["enabled"],1)
            self.assertEqual(world.evaluations,2)

    def test_unknown_or_failed_query_is_not_cached_false_and_fd_is_closed(self):
        world, _memory = self.fixture()
        def failing(fd,size,address):
            raise OSError("process read unavailable")
        with patch("iag.stellaris.execution.native_process.os.open",return_value=9), patch("iag.stellaris.execution.native_process.os.close") as closed, \
                patch("iag.stellaris.execution.native_process.os.pread",create=True,side_effect=failing):
            with self.assertRaises(OSError), world.discovery_window((1,0)):
                world.observed()
            closed.assert_called_once_with(9)
            self.assertFalse(world._query_memo)
            self.assertFalse(world._discovery_active)


class IncrementalWatchTests(unittest.TestCase):
    def test_loaded_content_indexes_are_compiled_without_mutable_false_cache(self):
        from script_candidates.content import Content
        content=Content(files=[{"sha256":"a"}],definition_families={"CExample":"things"})
        original=content.fingerprint
        content.freeze()
        self.assertEqual(content.fingerprint,original)
        with self.assertRaises(TypeError):content.definition_families["CExample"]="changed"
        with self.assertRaises(TypeError):content.files[0]["sha256"]="changed"
        family=content.family("unknown");family["fake"]="not a parsed node"
        self.assertFalse(content.family("unknown"))
    def test_same_type_new_target_runs_without_repeating_old_or_uncertain_operation(self):
        with tempfile.TemporaryDirectory() as folder:
            day, history, posts, checks = [0], [], [], []
            plan = {"watches":[{"command_name":"operation"}]}
            def resolve(watch,directory,tick):
                checks.append(day[0])
                # The prerequisite first becomes true on day 1. A distinct
                # target appears on day 3; neither is a new Command type.
                if day[0] == 0:
                    return {"assessment":{"status":"rule_not_satisfied"}}
                candidate = SimpleNamespace(candidate_id="fresh-"+str(day[0]),bindings=(),
                    target={"full_ref":0x01000001 if day[0]<3 else 0x02000001},
                    tool=SimpleNamespace(action_type="operation"))
                return {"assessment":{"status":"native_valid"},"candidate":candidate,
                    "execute":True,"request_id":"post-"+str(day[0])}
            def dispatch(candidate,request):
                key = runner.intent_key(candidate,"operation")
                posts.append((day[0],candidate.target))
                phase = "live_verified" if day[0]==1 else "indeterminate"
                history.append(dict(request_id=request,command_name="operation",actor_country_id=3,phase=phase,intent_key=key))
                return {"status":"playable_verified" if phase=="live_verified" else "effect_unverified",
                    "submitted":True}
            def advance():
                previous=day[0];day[0]+=1
                return {"before":{"days":previous},"after":{"days":day[0]}}
            runner=DailyCommandWatches(Path(folder)/"run",{"country_id":3,"world_identity":11},
                compile_plan=lambda:plan,state=lambda:{"paused":True,"game_date":day[0]},
                resolve=resolve,dispatch=dispatch,advance=advance,request_history=lambda:history)
            report=runner.run(6)
            self.assertEqual(checks,list(range(6)))
            self.assertEqual([p[0] for p in posts],[1,3])
            self.assertTrue(all(row["evaluated"]==1 for row in report["daily_summaries"]))
            self.assertEqual(report["daily_summaries"][1]["ready_to_post_tick_delays"],[0])

    def test_search_advances_service_pages_without_rotating_an_object_prefix(self):
        document=sdk(command(fields=[field(),field("colony","ref",32,"CColony"),field("setting","bool",36)]))
        frontier=CatalogFrontier(document,catalog(document,revision=12))
        state={}
        a=service_plan(frontier,"alpha_command",SCENARIO,CONTEXT,references={'colony':tuple(range(100,120))},
            candidate_limit=4,search_state=state)
        b=service_plan(frontier,"alpha_command",SCENARIO,CONTEXT,references={'colony':tuple(range(100,120))},
            candidate_limit=4,search_state=state)
        def tuples(plan):
            return {tuple(str(b["value"]) for b in c["bindings"]) for c in plan["candidates"]}
        self.assertTrue(tuples(a).isdisjoint(tuples(b)))
        later=service_plan(frontier,"alpha_command",SCENARIO,CONTEXT,references={'colony':tuple(range(100,120))},
            candidate_limit=4,search_state=state)
        self.assertTrue(tuples(a).isdisjoint(tuples(later)))
        self.assertTrue(later["parameter_proofs"])

    def test_new_object_is_prioritized_and_resets_old_search_cursor_on_its_first_day(self):
        document=sdk(command(fields=[field(),field("colony","ref",32,"CColony"),field("setting","bool",36)]))
        frontier=CatalogFrontier(document,catalog(document,revision=12))
        state={}
        service_plan(frontier,"alpha_command",SCENARIO,CONTEXT,references={'colony':tuple(range(100,120))},
            candidate_limit=4,search_state=state)
        following=service_plan(frontier,"alpha_command",SCENARIO,CONTEXT,
            references={'colony':tuple(range(100,120))+(0x02000021,)},candidate_limit=4,search_state=state)
        # The newly observed generation-bearing object is considered now, not
        # after completing an old Cartesian-product page sequence.
        self.assertTrue(any(c["bindings"][1]["value"]==0x02000021 for c in following["candidates"]))
        self.assertTrue(following["parameter_proofs"])

    def test_exact_save_intent_hash_and_search_cursor_are_non_executable(self):
        with tempfile.TemporaryDirectory() as folder:
            history=dict(schema=HISTORY_SCHEMA,build_id="b",sdk_fingerprint="s",effective_content_identity="c",
                actor_country_id=3,save_sha256="a"*64,next_tick=4,source_evidence="old",
                intents=[dict(command_name="op",intent_key="b"*64,phase="pending",request_ids=["r"])],
                search_cursors={"op":dict(search_offset=8,domain_offset=16,provider_offset=2)})
            path=Path(folder)/"history.json";path.write_text(json.dumps(history))
            self.assertEqual(read_watch_history(path,"a"*64),history)
            history["search_cursors"]["op"]["bindings"]=[1]
            path.write_text(json.dumps(history))
            with self.assertRaisesRegex(ValueError,"cursor"):
                read_watch_history(path,"a"*64)


if __name__ == "__main__":
    unittest.main()
