"""Stdio MCP adapter for the local, external-only OGAS HTTP API."""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import sys
from urllib.parse import quote, urlencode, urlsplit

from .byoa_contract import API, MAX_RESPONSE_BYTES, PARTICIPANT_TOOLS, TOOLS

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_LINE_BYTES = 65_536
ROUTES = {**{name: (method, API + path, description, schema)
             for name, (method, path, description, schema) in TOOLS.items()}, **PARTICIPANT_TOOLS}


def _invalid_json_constant(value):
    raise ValueError(value)


class LocalAPI:
    def __init__(self, base_url, bearer):
        url = urlsplit(base_url)
        if (url.scheme != "http" or url.hostname != "127.0.0.1" or url.port is None
                or url.username is not None or url.password is not None or url.path not in ("", "/")
                or url.query or url.fragment):
            raise ValueError("OGAS_BYOA_URL must be an http://127.0.0.1:<port> origin.")
        if not bearer.startswith("ogas_ext_") or not bearer.isascii() or any(ch.isspace() for ch in bearer):
            raise ValueError("Provide an OGAS external token, from OGAS_BYOA_TOKEN or OGAS_BYOA_TOKEN_FILE.")
        self.port, self.bearer = url.port, bearer

    def call(self, name, arguments):
        method, path, _, _ = ROUTES[name]
        body = None
        arguments = dict(arguments)
        if name == "receipt":
            request_id = arguments.get("request_id")
            if not isinstance(request_id, str) or set(arguments) != {"request_id"}:
                return 400, {"error": "invalid_request_id", "code": "invalid_request_id"}
            try:
                path = path.format(request_id=quote(request_id, safe=""))
            except UnicodeError:
                return 400, {"error": "invalid_request_id", "code": "invalid_request_id"}
            arguments.clear()
        if "{review_id}" in path or "{window_seq}" in path:
            key = "review_id" if "{review_id}" in path else "window_seq"
            value = arguments.pop(key, None)
            if not isinstance(value, (str, int)) or isinstance(value, bool):
                return 400, {"error": "invalid_path_parameter", "code": "invalid_path_parameter"}
            try:
                path = path.replace("{" + key + "}", quote(str(value), safe=""))
            except UnicodeError:
                return 400, {"error": "invalid_path_parameter", "code": "invalid_path_parameter"}
        if method == "GET" and arguments:
            # Preserve extra/duplicate/malformed fields for the HTTP API to reject.
            try:
                path += "?" + urlencode(arguments)
            except UnicodeError:
                return 400, {"error": "invalid_request", "code": "invalid_request"}
        elif method == "POST":
            body = json.dumps(arguments, allow_nan=False).encode("utf-8")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=90)
        try:
            conn.request(method, path, body=body,
                         headers={"Authorization": "Bearer " + self.bearer, "Content-Type": "application/json"})
            response = conn.getresponse()
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ValueError("oversized response")
            return response.status, json.loads(raw)
        except (OSError, ValueError, http.client.HTTPException):
            return 503, {"error": "backend_unreachable", "code": "backend_unreachable"}
        finally:
            conn.close()


def tool_catalog():
    return {"tools": [
        {"name": name, "description": description, "inputSchema": schema,
         "annotations": {"readOnlyHint": method == "GET" or name == "quote", "openWorldHint": False}}
        for name, (method, _, description, schema) in ROUTES.items()
    ]}


def _error(request_id, code, message):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def respond(message, api):
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return _error(None, -32600, "Invalid Request")
    if "id" not in message:  # notifications/initialized and any other notification
        return None
    request_id, method = message["id"], message["method"]
    params = message.get("params", {})
    if not isinstance(params, dict):
        return _error(request_id, -32602, "Invalid params")
    if method == "initialize":
        requested = params.get("protocolVersion")
        result = {"protocolVersion": requested if requested in VERSIONS else VERSIONS[0],
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "ogas-byoa", "version": "1.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = tool_catalog()
    elif method == "tools/call":
        name, arguments = params.get("name"), params.get("arguments", {})
        if not isinstance(name, str) or name not in ROUTES or not isinstance(arguments, dict):
            return _error(request_id, -32602, "Unknown tool or invalid arguments")
        status, value = api.call(name, arguments)
        failure = status >= 400
        if status != 200:
            value = {"http_status": status, **value}
        result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}],
                  "structuredContent": value, "isError": failure}
    else:
        return _error(request_id, -32601, "Method not found")
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def serve(reader, writer, api):
    while line := reader.readline(MAX_LINE_BYTES + 1):
        if len(line) > MAX_LINE_BYTES:
            if not line.endswith(b"\n"):
                while (rest := reader.readline(MAX_LINE_BYTES + 1)) and not rest.endswith(b"\n"):
                    pass
            response = _error(None, -32600, "Message is too large")
        else:
            try:
                message = json.loads(line, parse_constant=_invalid_json_constant)
            except (ValueError, RecursionError):
                response = _error(None, -32700, "Parse error")
            else:
                response = respond(message, api)
        if response is not None:
            writer.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")
            writer.flush()


def main():
    try:
        raw = os.environ.get("OGAS_BYOA_TOKEN")
        token_file = os.environ.get("OGAS_BYOA_TOKEN_FILE")
        if raw is not None and token_file:
            raise ValueError("Set only one of OGAS_BYOA_TOKEN and OGAS_BYOA_TOKEN_FILE.")
        bearer = raw or ""
        if token_file:
            bearer = Path(token_file).expanduser().read_text(encoding="utf-8").strip()
        api = LocalAPI(os.environ.get("OGAS_BYOA_URL", ""), bearer)
    except (OSError, ValueError):
        print("Set OGAS_BYOA_URL to the local backend origin and configure one external token source.",
              file=sys.stderr)
        return 2
    serve(sys.stdin.buffer, sys.stdout.buffer, api)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
