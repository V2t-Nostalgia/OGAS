"""Disposable real-engine acceptance driver; every operation retains raw evidence."""
import argparse
import json
from pathlib import Path
import time
from types import SimpleNamespace
from headless_experiment import command, write_new
from multiplayer_probe import exchange


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--phase", choices=("single-player", "host", "join", "locked"), required=True)
    parser.add_argument("--menu", type=int, choices=(1, 2), default=1)
    parser.add_argument("--address", default="127.0.0.1:17780")
    parser.add_argument("--connect-kind", choices=("connect", "connect_lobby", "connect_pdxmp", "direct_id"), default="direct_id")
    parser.add_argument("--wait-ready", type=int, default=0,
                        help="Bounded read-only wait for native single-player confirmation")
    args = parser.parse_args()
    run = args.run_dir
    records = []

    def control(text):
        result = command(SimpleNamespace(run_dir=run, command=text, timeout=300))
        records.append(result)
        return result

    def native(action="inspect_multiplayer_guard", fields=()):
        result = exchange(run, action, 0, tuple(map(str, fields)))
        records.append(result)
        return result

    try:
        before = native()["payload"]
        if args.phase == "single-player":
            deadline = time.monotonic() + args.wait_ready
            while not before["write_allowed"] and not before["sticky_locked"] and time.monotonic() < deadline:
                time.sleep(5)
                before = native()["payload"]
            assert before["write_allowed"] and not before["sticky_locked"], before
            control("tick 2")
            control("view galaxy")
            catalog = native("describe_recovered_commands")["payload"]
            candidate = native("validate_recovered_command", ("research_technology_command", "auto", 0, "native_domain"))["payload"]
            assert candidate["native_is_valid"] is True, candidate
            identity = (candidate["world_identity"], catalog["instance_id"], candidate["game_date_before"], "a" * 64)
            bound = native("research_session", ("bind", *identity))
            assert bound["fields"][3] == "confirmed", bound
            posted = native("submit_recovered_command", ("research_technology_command", 0, *identity, candidate["candidate_identity"]))
            assert posted["payload"]["post_invoked"] is True, posted
            time.sleep(1)
            after = native("research_session", ("status", *identity))
            assert after["payload"]["post_invocations"] == 1, after
            assert after["payload"]["research_state"], after
        elif args.phase in ("host", "join"):
            assert before["installed"] and not before["sticky_locked"], before
            control(f"mp_show {args.menu}")
            if args.phase == "host":
                control(f"mp_host {args.menu}")
                assert native()["payload"]["sticky_locked"] is False
                control(f"mp_start_host {args.menu}")
            else:
                if args.connect_kind == "direct_id":
                    control(f"mp_join_id {args.menu} {args.address}")
                else:
                    control(f"mp_join {args.menu} +{args.connect_kind} {args.address}")
            assert native()["payload"]["sticky_locked"] is True
            control(f"mp_status {args.menu}")
        else:
            assert before["sticky_locked"] is True, before
            control(f"mp_cancel {args.menu}")
            control(f"mp_back {args.menu}")
            control(f"mp_reset {args.menu}")
            # Each exchange reconnects independently. A valid mutating request
            # must fail at the guard, not just fail protocol parsing.
            result = native("research_session", ("pause", 1, 1, 1, "a" * 64))
            assert result["fields"][3] == "rejected", result
            assert "multiplayer" in result["fields"][-1], result
            assert native()["payload"]["sticky_locked"] is True
        print(json.dumps({"phase": args.phase, "result": "passed", "operations": len(records)}))
    finally:
        write_new(run / f"acceptance-{args.phase}-{time.time_ns()}.json", records)


if __name__ == "__main__":
    main()
