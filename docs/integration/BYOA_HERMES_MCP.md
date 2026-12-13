# Connect Hermes to OGAS through local MCP

OGAS is not tied to any agent product. This page walks through one MCP client, Hermes, as an
example; any agent that can speak MCP, or call the local HTTP API directly, connects the same way.

The OGAS stdio adapter gives Hermes access to the bound empire's identity, save
observations, tool directory, current Native quotes, decision windows, receipts
and events. A registered department delegate can also read review offers and
return a plan or `no_change`. Submitting an action directly needs a token issued with the
submit profile, and each action still needs its own authorization in OGAS.
[Hermes MCP configuration reference](https://github.com/NousResearch/hermes-agent/blob/main/website/docs/reference/mcp-config-reference.md)

1. Start the OGAS desktop backend, confirm the single-player empire, and issue a
   BYOA external token for the intended mode. In a development setup, use the
   desktop-authenticated `POST /api/platform/byoa/tokens`. Store the one-time
   external Bearer in a file readable by your account and note the running
   backend's loopback port. For a department delegate, register the token for the
   intended department through the desktop-authenticated
   `POST /api/platform/byoa/registrations`. See the endpoint fields in the
   [desktop handoff](FRONTEND_BACKEND_HANDOFF.md).
2. Add the `ogas` entry to the active Hermes `config.yaml`. Set the executable,
   checkout, backend port, and token-file path for your machine. If OGAS is
   installed in that interpreter, omit `PYTHONPATH`. On Windows substitute paths
   such as `C:/Python311/python.exe` and `C:/projects/ogas/src`.

   ```yaml
   mcp_servers:
     ogas:
       command: "/path/to/ogas-venv/bin/python"
       args: ["-m", "iag.platform.byoa_mcp"]
       protocol: legacy
       env:
         PYTHONPATH: "/path/to/ogas/src"
         OGAS_BYOA_URL: "http://127.0.0.1:43120"
         OGAS_BYOA_TOKEN_FILE: "/path/to/private/ogas-external-token.txt"
       tools:
         include: [identity, observation, tools, quote, window, receipt, events]
         resources: false
         prompts: false
   ```

3. Reload with `/reload mcp`. To start a CLI session with the OGAS toolset only,
   use `hermes chat --toolsets mcp-ogas`. Ask Hermes to call
   `mcp__ogas__identity` and `mcp__ogas__observation` with
   `{"section":"overview"}`. For a map page, call observation with
   `{"section":"systems","offset":0,"limit":20}` and use the returned
   `next_offset` while the `snapshot_id` matches.
   [Hermes toolsets reference](https://github.com/NousResearch/hermes-agent/blob/main/website/docs/reference/toolsets-reference.md)

For a department delegate, add `review_offers`, `review_status`,
`review_targets`, and `review_result` to `tools.include`. Start with
`review_offers`, use its `review_id` and `snapshot_id`, and ground any action
with a candidate from `review_targets`. After posting a result, read
`receipt` with the same `request_id`. If the client asks for tool approval,
approve `review_result` for the intended session. A registered governor can add
`window_complete` to mark its current window complete.

The adapter accepts one credential source, `OGAS_BYOA_TOKEN_FILE` or
`OGAS_BYOA_TOKEN`. Update `OGAS_BYOA_URL` and reload MCP after a backend port
change. An expired or revoked token produces an MCP tool error with the
backend's HTTP status. An offline save can report no open window and no Native
quote. An unsubmitted request returns `receipt_not_found`.

## Recorded acceptance run

Hermes Agent 0.19.0 ran on a Linux host with stdio, per-session OGAS allowlists, and
`--toolsets mcp-ogas`. A local OpenAI-compatible model connection through an
SSH reverse forward supplied the model. The model requests contained only the
allowlisted OGAS tools.

- In governor mode Hermes read identity and the empire overview. Its report of
  the date, 7 owned fleets, 32 known systems, and an energy balance of −11.68 per
  month matched the fixed save observation.
- In economy delegate mode Hermes pulled an offer, read the research state,
  chose the offered Physics target, and submitted one plan. OGAS processed the
  plan through PlanBook, Scheduler, and Broker. Hermes queried the receipt and
  read `verified` with `native_state: confirmed_by_save`. The Native transport
  and before/after saves were simulated.

Hermes printed an early `Warning: Unknown toolsets: mcp-ogas` during startup
and then registered the MCP tools successfully. Check the MCP startup log for
`registered` and try the identity read before treating that warning as a
connection failure. [Hermes 0.19.0 release](https://pypi.org/project/hermes-agent/0.19.0/)
