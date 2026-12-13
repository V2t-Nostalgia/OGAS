"""Counting conditional port for offline tests; never imported by product code."""

from copy import deepcopy

from iag.stellaris.execution.tests.test_intent_contract import freeze, proposal, quote


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def market_intent(*, key="one", action="market_buy_resource", **changes):
    p = proposal(action)
    p.update(logical_key=key, **changes)
    return freeze(p)


class CountingPort:
    """The single submit_if call checks conditions immediately before Fake Post."""

    def __init__(
        self,
        intent,
        *,
        clock=None,
        quotes=(),
        checks=(),
        final="post",
        write_enabled=True,
    ):
        self.intent = intent
        self.clock = clock or Clock()
        self.quotes = list(quotes)
        self.checks = list(checks)
        self.final = final
        self.write_enabled = write_enabled
        self.quote_calls = self.submit_calls = self.posts = self.closes = 0
        self.requests = []
        v = intent.to_dict()
        self.window = {
            "window_id": "window-0",
            "game_day": v["origin"]["decision_game_day"],
            "deadline_monotonic": 10.0,
            "scope_binding": v["origin"],
            "build_id": v["origin"]["build_id"],
            "sdk_fingerprint": v["origin"]["sdk_fingerprint"],
            "permit_id": "permit-0",
        }
        self.quote = self._quote

    def open(self, _):
        return deepcopy(self.window)

    def _quote(self, intent_dict, window, *, attempt_id, deadline):
        self.quote_calls += 1
        q = quote(self.intent)
        q.update(
            quote_id=f"q-{self.quote_calls}",
            window_id=window["window_id"],
            execution_frame_id=f"exec-{self.quote_calls}",
            build_id=window["build_id"],
            sdk_fingerprint=window["sdk_fingerprint"],
            balances_fixed={"energy": 100_000_000, "minerals": 100_000_000},
        )
        step = self.quotes.pop(0) if self.quotes else {}
        if isinstance(step, Exception):
            raise step
        if callable(step):
            step = step(q)
        if "status" in step:
            return deepcopy(step)
        q.update(deepcopy(step))
        return {"status": "quoted", "quote": q}

    def check(self, _, window, q):
        step = self.checks.pop(0) if self.checks else None
        if isinstance(step, Exception):
            raise step
        if callable(step):
            step = step(q)
        return step or {"status": "quoted", "quote": deepcopy(q)}

    def server_mapping(self, quote_id):
        return {
            "offer_id": quote_id,
            "candidate_id": quote_id + ":candidate",
            "synthetic": True,
        }

    def submit_if(self, conditions):
        self.submit_calls += 1
        self.requests.append(deepcopy(conditions))
        if callable(self.final):
            return self.final(conditions)
        if self.clock() > conditions["deadline_monotonic"]:
            return {
                "status": "quote_refresh_exhausted",
                "reason": "native_final_deadline",
                "post_invoked": False,
            }
        if self.final == "price_changed":
            return {
                "status": "price_out_of_bounds",
                "reason": "native_final_price_changed",
                "post_invoked": False,
            }
        if self.final == "revoked":
            return {
                "status": "scope_denied",
                "reason": "native_final_authority_revoked",
                "post_invoked": False,
            }
        self.posts += 1
        if self.final == "lost_reply":
            raise TimeoutError("injected response lost after Post")
        return {
            "status": "posted_pending_observation",
            "reason": "post_invoked",
            "post_invoked": True,
            "evidence": {"request_id": conditions["request_id"]},
        }

    def close(self, _):
        self.closes += 1
