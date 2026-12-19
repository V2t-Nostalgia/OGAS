<!-- SPDX-FileCopyrightText: 2026 Nostalgia and Imperial Auto Governor contributors -->
<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->

# OGAS

**English | [简体中文](README.zh-CN.md)**

Specialist AI agents for sustained empire governance in **Stellaris**.

OGAS lets an AI govern an empire across a whole campaign: it reads the game
state, keeps persistent plans, issues real commands within the authority you
grant, and shows from a later save that each command took effect. It is not a
chat assistant that only suggests what to click.

**Current version [v0.6.1.00](docs/releases/v0.6.1.00.md)**. Supports Stellaris 4.6.2 on Windows (Steam build 27144646).

> [!WARNING]
> OGAS is an unofficial project and is not affiliated with or endorsed by Paradox Interactive.
> It issues commands by loading its own runtime into the game process, not by simulating mouse
> and keyboard input. Back up your saves before use.

## What It Can Do

| Area | Capability | Boundary |
| --- | --- | --- |
| Desktop app | Launch the game, load a chosen save, pause and set speed, run to a date, return to the main menu; galaxy map, empire designs, new-game settings | Detects the Steam installation by default; you can point it at a specific installation in Settings |
| Departments | Economy and research, fleet operations, diplomacy and other affairs each have their own conversation, plan and model binding; event pop-ups can be delegated | A department acts only within its own granted authority |
| Command execution | [160 player empire actions](docs/releases/v0.6.0.md) across construction, research, fleets, armies, leaders, species, diplomacy, federations, the Galactic Community, espionage and megastructures | Once you hand the empire to OGAS, every available action is on by default and can be turned off per department or one by one; irreversible event choices are a separate permission and stay off; quote first, then execute; receipts are settled against a later save |
| Managed AI empires | Claim an AI empire and let OGAS govern it; the game's own AI stops deciding for it while claimed; pause, resume or hand it back | Single-player games |
| Multiplayer | All writes are locked by default; a controlled multiplayer session is opened under single-player permissions | Public and unknown lobbies stay locked; after entering one, restart OGAS to recover |
| Models | Vendor-neutral: OpenAI-compatible endpoints (Chat Completions / Responses) and the Anthropic Messages API | Model identity never decides authority or budgets |
| Bring your own agent (BYOA) | Not tied to any agent product: any agent that can make HTTP requests or speak MCP connects to the local API with an external token and reads identity, observations, the tool directory, current quotes, decision windows and receipts. It can act as the delegate of one department and return plans, or as the governor of a whole empire; a token with the submit profile can submit actions | A token is valid only for the chosen empire in the current campaign; every externally submitted action still needs your per-action authorization |
| Optional modules | Galaxy Meeting: diplomacy sessions among OGAS-governed empires | Enabled separately |

## How It Works

```mermaid
flowchart LR
    S[Saves and read-only queries] --> O[World snapshot and candidates]
    O --> A[Department agents and persistent plans]
    A --> B[Execution Broker: authority, quotes, candidate checks]
    B --> N[Native runtime: bound to the exact game build]
    N --> G[The game's own command pipeline]
    G --> V[Later save: read the declared effect]
    V --> A
```

Department agents propose actions. The Execution Broker checks authority,
candidate validity and snapshot freshness. OGAS executes commands only when the
game executable matches a supported build exactly. Otherwise it stays read-only.

**Issuing commands on the game's main thread.** The runtime hooks
`CGameIdler::Idle` to handle pending requests before the game updates. It
constructs a native `Command` object, sets the acting empire, target and other
parameters, and calls the game's `IsValid` method. Only commands that pass
validation go to the current session through `PostCommandToSession`. OGAS then
checks a later save for the command's declared effect.

**Taking over an AI empire and handing it back.** The runtime first checks that
AI dispatch is idle and the empire's outgoing AI command queue is empty. The
`CCountryAI::Update` hook checks the current world, empire and AI instance
against the takeover record. On a match, it skips the native AI's decision logic
and returns `true`, just as the game does when that AI is stopped. Other empires
continue to use the original update routine. The runtime also blocks commands
from the managed AI before they enter the queue. Handing the empire back removes
the record. Native decisions resume on the next update and new commands enter
the queue as usual.

## What Has Been Verified

| Level | Status |
| --- | --- |
| Headless regression | Executed one by one in the real game and read back from a new save: 217 of 238 action types pass; the other 21 do not pass yet |
| Real-play acceptance | Two-empire runs verified envoy assignments in subsequent saves and matched diplomatic replies to recipient records. Independent UI and controlled multiplayer checks remain open. |
| Not included | The galactic finance system is still experimental and is not part of this version; other Stellaris versions and Linux need their own adaptation |

For each action, cost is compared only against the resources in its quote, and
effect only against the one effect it declares.

## Install and Get Started

[Download OGAS v0.6.1.00 for Windows x64](https://github.com/V2t-Nostalgia/OGAS/releases/tag/v0.6.1.00).

Running from source needs Python 3.11+ and your own legal Stellaris copy:

```bash
git clone https://github.com/V2t-Nostalgia/OGAS.git
cd OGAS
python -m venv .venv
# Activate .venv for your shell, then:
python -m pip install -e ".[harness]"
python scripts/validation/run_tests.py --quiet
```

See the [Bridge desktop](apps/desktop/README.md) and [Development](docs/DEVELOPMENT.md).
With the source alone and no runtime, OGAS can observe and plan but cannot
execute commands in the game.

## What Is In This Repository

The governance core, platform backend, desktop app, protocols, companion mod and
tests. **The native runtime is not published as source**; it ships only as
compiled files inside the installer. Per-version adaptation data and adaptation
tooling are not here either.

## Explore and Contribute

- [Architecture](docs/ARCHITECTURE.md), [Execution Broker](docs/EXECUTION_BROKER.md), [Harness](docs/integration/HARNESS.md)
- Connect your own agent through the local HTTP API or the MCP adapter. [Steps using Hermes as the example](docs/integration/BYOA_HERMES_MCP.md); other agents connect the same way
- [File index](docs/code-map/FILE_INDEX.md), [contribution guide](CONTRIBUTING.md), [security policy](SECURITY.md)
- Earlier research records: [v0.6.0-alpha.1 notes](docs/releases/v0.6.0-alpha.1.md)

Independent audits, reproducible bug reports and findings that contradict
existing conclusions are welcome.

## License and History

Code is **GPL-3.0-only**; original documentation is **CC-BY-SA-4.0**. Third-party
MIT components retain their notices. See [NOTICE](NOTICE), [LICENSES](LICENSES),
[DCO](DCO) and [origin](ORIGIN.md). OGAS is unofficial and is not endorsed by
Paradox Interactive or other named vendors.
