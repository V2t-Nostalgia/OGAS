"""Read a verified disposable Runtime process and retain exact protocol evidence."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import socket
import time
import uuid
from headless_experiment import check_process, write_new

def exchange(run, action, country=0, fields=()):
    manifest = json.loads((run / "session.json").read_text())
    check_process(manifest["game"])
    request_id = "mp-" + uuid.uuid4().hex
    request = "\t".join(("IAG1", request_id, action, str(country), *fields)) + "\n"
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(30)
        connection.connect(str(run / "runtime.sock"))
        connection.sendall(request.encode("ascii"))
        response = bytearray()
        while not response.endswith(b"\n"):
            chunk = connection.recv(65536)
            if not chunk:
                raise RuntimeError("Runtime closed before response")
            response.extend(chunk)
    values = response.decode().rstrip("\n").split("\t")
    record = {"process": manifest["game"], "time": time.time(), "request": request,
              "response": response.decode(), "fields": values}
    if len(values) == 8 and values[6].startswith("{"):
        record["payload"] = json.loads(values[6])
    write_new(run / (request_id + ".json"), record)
    return record

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--action", default="inspect_multiplayer_guard")
    parser.add_argument("--country", type=int, default=0)
    parser.add_argument("fields", nargs="*")
    args = parser.parse_args()
    result = exchange(args.run_dir, args.action, args.country, args.fields)
    if args.action == "describe_recovered_commands":
        result = {key: value for key, value in result["payload"].items() if key != "commands"}
    print(json.dumps(result, indent=2))
