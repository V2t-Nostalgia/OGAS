"""Compose caller-owned mainline NativeHarnessAdapter instances at the app boundary."""
from __future__ import annotations
from iag.core.tool_timing import acquire

import threading
from functools import wraps


def serialized(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with acquire(self.lock, "ports_wait"):
            return method(self, *args, **kwargs)
    return call


class NativePorts:
    def __init__(self, adapters=(), *, edition_actions=None):
        self._edition_actions = edition_actions
        adapters = tuple(adapters)
        self.adapters = {adapter.application_id: adapter for adapter in adapters}
        # Mutations and lifecycle transitions share this lock. Reads own the actor service lock.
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

    @serialized
    def forget_extinct(self, session_id, country_id):
        """A confirmed absent generation has no living AI to pause or hand back."""
        key = (str(session_id), str(country_id))
        self.controlled.pop(key, None)
        self.control_states.pop(key, None)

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

    def catalog(self, session_id, country_id, *, queries_only=False):
        """Each actor reads capabilities under its own lock. Submission rechecks the grant."""
        actions = self._edition_actions(int(country_id)) if self._edition_actions is not None else None
        result = []
        for app, adapter in self.adapters.items():
            try:
                from iag.harness.native import NativeHarnessAdapter
                discover = (adapter.agent_queries if queries_only and isinstance(adapter, NativeHarnessAdapter)
                            else adapter.catalog)
                tools = discover(session_id=session_id, country_id=country_id)
            except KeyError:
                continue
            for tool in tools:
                row = tool.model_dump(mode="json")
                if row.get("read_only", True):
                    row["name"] = f"{app}__{row['name']}"
                elif actions is not None and row["name"] not in actions:
                    continue
                elif tool.native_target_fields is not None:
                    row["native_target_fields"] = tool.native_target_fields
                result.append(row)
        return result

    def owner(self, session_id, country_id, action_type):
        from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS

        entry = PRODUCT_ACTIONS.get(action_type)
        if entry is not None:
            adapter = self.adapters.get(entry.application)
            if adapter is None:
                return None
            actions = self._edition_actions(int(country_id)) if self._edition_actions is not None else None
            if actions is not None and action_type not in actions:
                return None
            try:
                service = adapter.service(session_id, country_id)
            except KeyError:
                return None
            from iag.applications.native_discovery import discovery_tools
            if any(tool["action_type"] == action_type for tool in discovery_tools(service)):
                return entry.application
            return None
        owners = {row["application_id"] for row in self.catalog(session_id, country_id)
                  if not row.get("read_only", True) and row["name"] == action_type}
        if len(owners) > 1:
            raise ValueError("ambiguous native Application ownership")
        return next(iter(owners), None)

    def invoke(self, session_id, country_id, name, arguments):
        app, separator, query = name.partition("__")
        if not separator or app not in self.adapters:
            raise ValueError("unknown native application query")
        return self.adapters[app].invoke(session_id=session_id, country_id=country_id,
                                         name=query, arguments=arguments)

    def prepare_action(self, session_id, country_id, action, **options):
        return self.adapters[action.application_id].prepare_action(session_id, country_id, action, **options)

    @serialized
    def external_quote(self, session_id, country_id, application_id, action_type, target):
        """Resolve an exact target from the bound Native session."""
        from iag.applications.native_discovery import query_native_actions

        play = self.adapters[application_id].service(session_id, country_id)
        result = query_native_actions(play, action_type=action_type, target=target, allow_pause=False)
        # Emit the public offer, never the underlying Native bind, logs or raw rejection.
        fields = ("instance_id", "parameters", "evidence_tier")
        return {"status": result["status"], "action_type": action_type,
                "instances": [{key: row[key] for key in fields if key in row}
                              for row in result.get("instances", [])]}

    @serialized
    def submit(self, request, *, execution_scope=None):
        adapter = self.adapters[request.application_id]
        return (adapter.submit(request, execution_scope=execution_scope) if execution_scope is not None
                else adapter.submit(request))

    @serialized
    def external_offer(self, session_id, country_id, application_id, instance_id, source):
        from iag.stellaris.execution.execution_scope import session_scope

        play = self.adapters[application_id].service(session_id, country_id)
        scope = session_scope(play.provider.context, session_id).model_copy(update={"source": source})
        action = play._offer_action(instance_id)
        if action.authority.actor_country_id != int(country_id) or scope.identity.country_id != int(country_id):
            raise ValueError("External quote actor differs from its scope")
        return scope, action, play.broker._execution_fingerprint(action), play.store.path

    @serialized
    def verify(self, request, receipt):
        return self.adapters[request.application_id].verify(request, receipt)

    @serialized
    def reconcile(self, request):
        return self.adapters[request.application_id].reconcile(request)
