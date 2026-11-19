"""Container-only bootstrap. OS isolation, not Python globals, is the boundary."""

import copy
import json
import sys
import traceback

request = json.load(sys.stdin)
snapshot = request["snapshot"]


def state(variable):
    """Return a private copy of a registered, authorized snapshot table."""
    return copy.deepcopy(snapshot["variables"][variable])


def describe(variable):
    return copy.deepcopy(snapshot["definitions"][variable])


try:
    namespace = {
        "__name__": "__main__",
        "state": state,
        "describe": describe,
        "metadata": copy.deepcopy(snapshot["metadata"]),
    }
    exec(compile(request["code"], "model_program.py", "exec"), namespace)
except BaseException:
    traceback.print_exc()
    sys.exit(1)
