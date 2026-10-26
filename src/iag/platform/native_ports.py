"""Compose caller-owned mainline NativeHarnessAdapter instances at the app boundary."""
from __future__ import annotations


class NativePorts:
    def __init__(self, adapters=()):
        adapters = tuple(adapters)
        self.adapters = {adapter.application_id: adapter for adapter in adapters}
        if len(self.adapters) != len(adapters):
            raise ValueError("duplicate native Application adapter")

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

    def invoke(self, session_id, country_id, name, arguments):
        app, separator, query = name.partition("__")
        if not separator or app not in self.adapters:
            raise ValueError("unknown native application query")
        return self.adapters[app].invoke(session_id=session_id, country_id=country_id,
                                         name=query, arguments=arguments)

    def submit(self, request):
        return self.adapters[request.application_id].submit(request)

    def verify(self, request, receipt):
        return self.adapters[request.application_id].verify(request, receipt)
