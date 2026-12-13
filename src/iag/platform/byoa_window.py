"""Project observed Windows pause windows without changing execution admission."""

from threading import RLock


class WindowFeed:
    def __init__(self, store):
        self.store = store
        self._lock = RLock()
        self._current = {}

    def _close(self, scope, window):
        self.store.window_event(scope, "window_closed", window["game_date"], window["window_seq"])

    def observe(self, scope, binding, game_date, *, source):
        """The caller supplies an existing, confirmed pause; keep one ID across a held player pause."""
        with self._lock:
            if scope in self._current:
                active_binding, window = self._current[scope]
                if (binding, game_date) == (active_binding, window["game_date"]):
                    return window["window_seq"]
                self._close(scope, window)
            last = self.store.last_window_event(scope)
            if last and last["type"] == "window_opened":
                # A prior backend exited without observing this window leave.
                self._close(scope, last)
            window = self.store.window_event(scope, "window_opened", game_date, source=source)
            self._current[scope] = (binding, window)
            return window["window_seq"]

    def close(self, *, scope=None, sequence=None):
        with self._lock:
            for active_scope in (tuple(self._current) if scope is None else (scope,)):
                active = self._current.get(active_scope)
                if active and (sequence is None or sequence == active[1]["window_seq"]):
                    self._close(active_scope, active[1])
                    del self._current[active_scope]

    def retain(self, scopes):
        with self._lock:
            for scope in self._current.keys() - scopes:
                self.close(scope=scope)

    def current(self, scope):
        with self._lock:
            return self._current.get(scope)
