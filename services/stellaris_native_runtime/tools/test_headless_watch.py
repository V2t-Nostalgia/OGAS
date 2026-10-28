import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from headless_watch import DailyCommandWatches, LEGACY_HISTORY_SCHEMA, compile_watch_plan, read_watch_history
from headless_frontier import CatalogFrontier
from test_headless_frontier import command, sdk, catalog


class DailyWatchTests(unittest.TestCase):
    def test_read_phase_finishes_all_checks_before_first_post_each_day(self):
        with tempfile.TemporaryDirectory() as folder:
            runner,events,_,_,_=self.fixture(Path(folder))
            def resolve_day(watches,directory,tick):
                results = [runner.resolve(watch,directory,tick) for watch in watches]
                events.append(('read-frame-confirmed',tick))
                return results
            runner.resolve_day = resolve_day
            result = runner.run(3)
            assert len([e for e in events if e[0]=='check'])==6
            assert events.index(('check',1,'b')) < events.index(('read-frame-confirmed',1))
            assert events.index(('read-frame-confirmed',1)) < events.index(next(e for e in events if e[:3]==('post',1,'a')))
            assert len([e for e in events if e[0]=='post'])==2
            assert all(r['evaluated']==2 for r in result['daily_summaries'])
            assert result['daily_summaries'][1]['ready_intents_revalidated_after_earlier_post']==1

    def test_unconfirmed_or_incomplete_read_phase_never_posts_or_steps(self):
        for result in (RuntimeError('read frame changed twice'),[]):
            with self.subTest(result=result), tempfile.TemporaryDirectory() as folder:
                runner,events,_,_,day=self.fixture(Path(folder))
                day[0]=1
                runner.resolve_day=Mock(side_effect=result) if isinstance(result,Exception) else Mock(return_value=result)
                with self.assertRaises(RuntimeError):
                    runner.run(1)
                assert not [e for e in events if e[0] in {'post','step'}]

    def fixture(self, root, names=("a", "b")):
        events, requests = [], []
        day = [0]
        plan = {"watches":[{"command_name":name} for name in names]}
        def compile_plan():
            events.append(("compile",day[0]))
            return plan
        def state():
            return {"paused":True,"game_date":day[0]}
        def resolve(watch, directory, tick):
            name = watch["command_name"]
            events.append(("check",day[0],name))
            if day[0] < 1:
                return {"assessment":{"status":"rule_not_satisfied","reason":"fixture_prerequisite"}}
            candidate = SimpleNamespace(candidate_id=name+"-current-"+str(day[0]),
                tool=SimpleNamespace(action_type="native_"+name), target={"ref":100+day[0]}, bindings=())
            return {"assessment":{"status":"native_valid"},"candidate":candidate,"execute":True,
                    "request_id":"request-"+name}
        def dispatch(candidate, request):
            name = candidate.tool.action_type.removeprefix("native_")
            events.append(("post",day[0],name,candidate.target))
            requests.append({"request_id":request,"command_name":name,"actor_country_id":9,"phase":"live_verified"})
            return {"status":"playable_verified","submitted":True,"postcondition_verified":True}
        def advance():
            events.append(("step",day[0]))
            before = day[0]
            day[0] += 1
            return {"before":{"days":before},"after":{"days":day[0]}}
        runner = DailyCommandWatches(root/"watches",{"country_id":9,"world_identity":99},
            compile_plan=compile_plan,state=state,resolve=resolve,dispatch=dispatch,advance=advance,
            request_history=lambda:requests)
        return runner,events,requests,plan,day

    def test_every_day_checks_all_before_exactly_one_step_and_does_not_oscillate(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runner,events,_,_,day = self.fixture(root)
            result = runner.run(4)
            self.assertEqual(events[0],("compile",0))
            self.assertEqual([e for e in events if e[0]=="step"],[("step",i) for i in range(4)])
            self.assertEqual(len([e for e in events if e[0]=="post"]),2)
            self.assertEqual(len([e for e in events if e[0]=="check"]),8)
            self.assertEqual(result["playable_verified_types"],["a","b"])
            self.assertEqual(day[0],4)
            for row in result["daily_summaries"]:
                self.assertEqual(row["watch_count"],row["evaluated"])
                self.assertEqual(row["evaluated"],2)
            first = json.loads((root/"watches/day-000000/evaluated.json").read_text())
            ready = json.loads((root/"watches/day-000001/evaluated.json").read_text())
            self.assertTrue(all(r["status"]=="rule_not_satisfied" for r in first["assessments"]))
            self.assertTrue(all(r["became_ready"] for r in ready["assessments"]))
            self.assertTrue(all(r["ready_to_post_ticks"]==0 for r in ready["assessments"]))
            later=json.loads((root/"watches/day-000002/evaluated.json").read_text())
            self.assertTrue(all(r["candidate_id"].endswith("current-2") for r in later["assessments"]))
            self.assertTrue(all(r["validation_intent_complete"] for r in later["assessments"]))
            self.assertLess(events.index(next(e for e in events if e[:3]==("post",1,"b"))),events.index(("step",1)))

    def test_pending_never_gets_new_candidate_or_post_on_later_days(self):
        with tempfile.TemporaryDirectory() as folder:
            runner,events,requests,_,_=self.fixture(Path(folder),names=("a",))
            requests.append({"command_name":"a","actor_country_id":9,"phase":"indeterminate"})
            result=runner.run(3)
            self.assertFalse([e for e in events if e[0] in {"post","check"}])
            self.assertTrue(all(row["statuses"]=={"effect_unverified":1} for row in result["daily_summaries"]))

    def test_observed_execution_completes_only_its_intent_without_claiming_playability(self):
        with tempfile.TemporaryDirectory() as folder:
            runner, events, requests, _, _ = self.fixture(Path(folder), names=("a",))
            resolve = runner.resolve
            def current(watch, directory, tick):
                result = resolve(watch, directory, tick)
                if "candidate" in result:
                    result["candidate"].target = {"ref":100 if tick < 3 else 200}
                return result
            def dispatch(candidate, request):
                key = runner.intent_key(candidate, "a")
                events.append(("post", candidate.target["ref"]))
                requests.append({"command_name":"a", "actor_country_id":9,
                    "request_id":request, "intent_key":key, "phase":"execution_observed"})
                return {"status":"submission_verified", "submitted":True, "postcondition_verified":False}
            runner.resolve, runner.dispatch = current, dispatch
            result = runner.run(4)
            self.assertEqual([e for e in events if e[0] == "post"], [("post",100),("post",200)])
            self.assertEqual(result["execution_observed_types"], ["a"])
            self.assertFalse(result["playable_verified_types"])
            self.assertFalse(runner.pending_intents)

    def test_different_country_history_cannot_complete_this_invocation(self):
        with tempfile.TemporaryDirectory() as folder:
            runner,events,requests,_,_=self.fixture(Path(folder),names=("a",))
            requests.append({"command_name":"a","actor_country_id":10,"phase":"live_verified"})
            runner.run(2)
            self.assertEqual(len([e for e in events if e[0]=="post"]),1)

    def test_completed_history_cannot_hide_another_unknown_request_for_the_same_intent(self):
        for phases in (("execution_observed","indeterminate"),("indeterminate","execution_observed")):
            with self.subTest(phases=phases), tempfile.TemporaryDirectory() as folder:
                runner,events,requests,_,day = self.fixture(Path(folder),names=("a",))
                day[0] = 1
                key = runner.intent_key(SimpleNamespace(target={"ref":101}),"a")
                requests.extend({"command_name":"a","actor_country_id":9,"intent_key":key,
                    "phase":phase,"request_id":str(index)} for index,phase in enumerate(phases))
                runner.run(1)
                self.assertIn(key,runner.pending_intents)
                self.assertFalse([e for e in events if e[0]=="post"])

    def test_shared_contract_change_adds_plan_without_manual_watch_program(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);runner,_,_,plan,_=self.fixture(root,names=("a",))
            original=runner.advance
            def advance():
                plan["watches"][0]["contract"]="new_generic_contract"
                return original()
            runner.advance=advance
            runner.run(2)
            self.assertEqual(len(list((root/"watches").glob("plan-*.json"))),2)

    def test_during_check_time_change_or_unknown_step_stops_without_retry(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);runner,events,_,_,day=self.fixture(root)
            original=runner.resolve
            def resolve(*args):
                result=original(*args);day[0]+=1;return result
            runner.resolve=resolve
            with self.assertRaisesRegex(RuntimeError,"advanced during"):
                runner.run(1)
            self.assertFalse([e for e in events if e[0]=="step"])
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);runner,*_=self.fixture(root)
            runner.advance=Mock(side_effect=TimeoutError("lost step reply"))
            with self.assertRaises(TimeoutError):runner.run(3)
            runner.advance.assert_called_once()
            self.assertTrue((root/"watches/day-000000/advance-started.json").exists())
            self.assertFalse((root/"watches/day-000000/advance-completed.json").exists())

    def test_compile_includes_all_types_and_explicit_construction_gaps(self):
        document=sdk(command(),command("complex",lifecycle_probe_safe=False))
        frontier=CatalogFrontier(document,catalog(document))
        knowledge=SimpleNamespace(inputs=lambda name:({"rules":[]},{"guards":[]}),
            document={"effective_content_identity":"fixture"},content=SimpleNamespace(fingerprint="content"))
        plan=compile_watch_plan(frontier,knowledge,[],actor_country_id=0x01000003)
        self.assertEqual(len(plan["watches"]),2)
        self.assertEqual(plan["actor_country_id"],0x01000003)
        self.assertTrue(plan["watches"][1]["gaps"])
        self.assertNotIn("bindings",plan["watches"][0])

    def test_exact_save_handoff_suppresses_intent_not_current_parameter_discovery_or_qualification(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);runner,events,_,plan,day=self.fixture(root)
            identity={"build_id":"build","sdk_fingerprint":"sdk","effective_content_identity":"content",
                      "actor_country_id":9}
            plan.update(identity)
            history=dict(identity,schema=LEGACY_HISTORY_SCHEMA,save_sha256="a"*64,next_tick=9,
                source_evidence="retained/original/requests",intents=[
                    {"command_name":"a","phase":"completed","request_ids":["old-a"]},
                    {"command_name":"b","phase":"pending","request_ids":["old-b"]}])
            path=root/"intents.json";path.write_text(json.dumps(history))
            runner.intent_history=read_watch_history(path,"a"*64)
            day[0]=1
            result=runner.run(2)
            self.assertEqual(result["playable_verified_types"],[])
            self.assertEqual(result["submitted_types"],[])
            self.assertEqual(len([e for e in events if e[0]=="check"]),2)
            row=json.loads((root/"watches/day-000009/evaluated.json").read_text())
            self.assertEqual(row["assessments"][0]["candidate_id"],"a-current-1")
            self.assertEqual(row["assessments"][0]["execution_evidence"],"prior_save_intent_complete_not_new_world_proof")
            self.assertEqual(row["assessments"][1]["status"],"effect_unverified")
            with self.assertRaisesRegex(ValueError,"exact continuation save"):
                read_watch_history(path,"b"*64)
            history["intents"][0]["bindings"]=[{"old_ref":12}]
            path.write_text(json.dumps(history))
            with self.assertRaisesRegex(ValueError,"never import executable parameters"):
                read_watch_history(path,"a"*64)

    def test_handoff_build_sdk_content_actor_mismatch_stops_before_any_step(self):
        for key in ("build_id","sdk_fingerprint","effective_content_identity","actor_country_id"):
            with self.subTest(key=key),tempfile.TemporaryDirectory() as folder:
                runner,events,_,plan,_=self.fixture(Path(folder))
                plan.update(build_id="build",sdk_fingerprint="sdk",effective_content_identity="content",actor_country_id=9)
                history={name:plan[name] for name in ("build_id","sdk_fingerprint","effective_content_identity","actor_country_id")}
                history[key]="different"
                runner.intent_history=history
                with self.assertRaisesRegex(ValueError,"identity changed"):
                    runner.run(2)
                self.assertFalse([e for e in events if e[0] in {"check","step","post"}])

    def test_native_save_and_non_executable_intent_projection_precede_each_step(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);runner,events,_,plan,day=self.fixture(root,names=("a",))
            plan.update(build_id="build",sdk_fingerprint="sdk",effective_content_identity="content",actor_country_id=9)
            def checkpoint(**boundary):
                events.append(("save",day[0],boundary['phase']))
                return {"path":"current-native-save.sav","sha256":"a"*64}
            runner.checkpoint=checkpoint
            runner.run(2)
            history=read_watch_history(root/"watches/day-000001/intent-history.json","a"*64)
            self.assertEqual(history["next_tick"],1)
            self.assertEqual(history["intents"],[{"command_name":"a","intent_key":"","phase":"completed","request_ids":["request-a"]}])
            self.assertLess(events.index(next(e for e in events if e[0]=="post")),
                events.index(("save",1,"after_submissions_before_step")))
            for day in (0,1):
                self.assertLess(events.index(("save",day,"after_submissions_before_step")),events.index(("step",day)))
            after = read_watch_history(root/'watches/day-000001/after-step-continuation/intent-history.json','a'*64)
            self.assertEqual(after['next_tick'],2)

    def test_final_confirmed_save_has_its_own_exact_intent_history_without_another_step(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);runner,events,_,plan,_=self.fixture(root,names=("a",))
            plan.update(build_id="build",sdk_fingerprint="sdk",effective_content_identity="content",actor_country_id=9)
            runner.run(2)
            directory=root/"final-continuation";directory.mkdir()
            steps=len([e for e in events if e[0]=="step"])
            runner.persist_intents(plan,runner.first_tick+runner.total_days,directory,
                {"path":"final-native.sav","sha256":"b"*64})
            history=read_watch_history(directory/"intent-history.json","b"*64)
            self.assertEqual(history["next_tick"],2)
            self.assertEqual(len([e for e in events if e[0]=="step"]),steps)
            with self.assertRaisesRegex(ValueError,"exact continuation"):
                read_watch_history(directory/"intent-history.json","a"*64)


if __name__=="__main__":unittest.main()
