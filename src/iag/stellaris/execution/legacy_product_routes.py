"""Product descriptions over the existing Native-domain path, not a new Broker.

The saved hooks support offline batch preparation and receipts. Actual offers
still come from the existing bounded Native enumerator and semantic selectors.
These adapters do not qualify an action for an Edition or Native transfer.
"""
from .native_runtime import NativeRuntimeParameter


def parameters(action):
    from .action_registry import builtin_action_registry
    schema = builtin_action_registry().get(action).target_model.model_json_schema()
    result = []
    for name, field in schema["properties"].items():
        if "anyOf" in field:
            field = next(item for item in field["anyOf"] if item["type"] != "null")
        if field["type"] == "string":
            maximum = field.get("maxLength")
            if maximum is None:
                maximum = max(map(len, field["enum"]))
            limits = {"type": "string", "maximum_length": maximum}
        elif field["type"] == "boolean":
            limits = {"type": "boolean"}
        else:
            limits = {"type": "uint32", "minimum": field["minimum"],
                      "maximum": field.get("maximum", field.get("exclusiveMaximum", 0x100000000) - 1)}
        result.append(NativeRuntimeParameter(name=name, description=name,
            required=name in schema.get("required", ()), **limits))
    return tuple(sorted(result, key=lambda row: not row.required))


def quote(service, *, action_type, target=None, filters=None, limit=1, allow_pause=False):
    from iag.applications.native_discovery import query_native_actions
    return query_native_actions(service, action_type=action_type, target=target,
                                filters=filters, limit=limit, allow_pause=allow_pause)


def execute(service, instance_id, *, request_id=None):
    return service.execute_recorded_instance(instance_id, request_id=request_id)
