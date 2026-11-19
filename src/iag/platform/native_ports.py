"""Compose caller-owned mainline NativeHarnessAdapter instances at the app boundary."""
from __future__ import annotations

import threading
from functools import wraps


def serialized(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)
    return call


class NativePorts:
    def __init__(self, adapters=()):
        adapters = tuple(adapters)
        self.adapters = {adapter.application_id: adapter for adapter in adapters}
        # Model planning can overlap, but one Runtime's query/Post windows cannot.
        self.lock = threading.RLock()
        self.controlled = {}
        self.control_states = {}
        if len(self.adapters) != len(adapters):
            raise ValueError("duplicate native Application adapter")

    @serialized
    def synchronize_control(self, session_id, countries):
        """Claim the full authorized cohort before any member can submit."""
        desired = {(str(session_id), str(country)) for country in countries}
        services = {}
        for key in sorted(desired):
            service = None
            for adapter in self.adapters.values():
                if (key[0], key[1], adapter.application_id) not in adapter.services:
                    continue
                candidate = adapter.service(*key)
                if candidate.authority.execution_authorized:
                    service = candidate
                    break
            if service is None:
                raise ValueError('No authorized Native service for managed empire ' + key[1])
            services[key] = service
        retiring = [key for key, service in self.controlled.items()
                    if services.get(key) is not service]
        observations = [service.observe_native_ai() for service in services.values()] if retiring else []
        for key in retiring:
            self._retire(key, observations)
        for key, service in services.items():
            self.control_states[key] = service.control_native_ai()
            self.controlled[key] = service
        return {key[1]: dict(value) for key, value in self.control_states.items() if key[0] == str(session_id)}

    def _retire(self, key, observations):
        state = self.controlled[key].retire_native_ai(self.control_states[key], replacements=observations)
        if state is None:
            self.control_states.pop(key)
        else:
            self.control_states[key] = state
        del self.controlled[key]

    @serialized
    def close(self):
        for key in tuple(self.controlled):
            self._retire(key, ())

    @serialized
    def release_control(self, session_id, country_id):
        key = (str(session_id), str(country_id))
        if key in self.controlled:
            self._retire(key, ())

    @serialized
    def release_session(self, session_id, *, replacement_session=None):
        keys = [key for key in self.controlled if key[0] == str(session_id)]
        observations = []
        if keys and replacement_session is not None:
            for adapter in self.adapters.values():
                for session, country, app in adapter.services:
                    if session == str(replacement_session) and app == adapter.application_id:
                        observations.append(adapter.service(session, country).observe_native_ai())
        for key in keys:
            self._retire(key, observations)

    @serialized
    def catalog(self, session_id, country_id):
        result = []
        for app, adapter in self.adapters.items():
            try:
                tools = adapter.catalog(session_id=session_id, country_id=country_id)
            except KeyError:
                continue
            for tool in tools:
                row = tool.model_dump(mode="json")
                if row.get("read_only", True):
                    row["name"] = f"{app}__{row['name']}"
                result.append(row)
        return result

    def owner(self, session_id, country_id, action_type):
        owners = {row["application_id"] for row in self.catalog(session_id, country_id)
                  if not row.get("read_only", True) and row["name"] == action_type}
        if len(owners) > 1:
            raise ValueError("ambiguous native Application ownership")
        return next(iter(owners), None)

    @serialized
    def invoke(self, session_id, country_id, name, arguments):
        app, separator, query = name.partition("__")
        if not separator or app not in self.adapters:
            raise ValueError("unknown native application query")
        return self.adapters[app].invoke(session_id=session_id, country_id=country_id,
                                         name=query, arguments=arguments)

    @serialized
    def prepare_action(self, session_id, country_id, action):
        return self.adapters[action.application_id].prepare_action(session_id, country_id, action)

    @serialized
    def submit(self, request):
        return self.adapters[request.application_id].submit(request)

    @serialized
    def verify(self, request, receipt):
        return self.adapters[request.application_id].verify(request, receipt)

    @serialized
    def reconcile(self, request):
        return self.adapters[request.application_id].reconcile(request)
