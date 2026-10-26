# Galaxy Meeting optional module provenance

This optional package reuses the business core inspected in the local,
uncommitted `astrbotStellaris` workspace on 2026-10-21:

- `meeting/base.py`
- `meeting/service.py`
- `mail/base.py`, `mail/types.py`, `mail/diplomacy/DiplomaticNote.py`,
  `mail/meeting/MeetingRequest.py`
- `events/base.py`, `events/chain.py`
- `system/gameDate.py`

Those files were copied into `ogas_galaxy_meeting` with only package-relative
imports retained. Their meeting lifecycle, immutable draft revision and hash,
signature approval, independent publication, and EventChain behavior remain
deterministic and side-effect free. The runtime, persistence, identity checks,
commitments and transports originate from the integration branch. The
non-native mainline integration excludes the external AstrBot bridge and
companion. The application boundary supports only OGAS-owned service state.

The current meeting/service.py was also compared against the reference
workspace during the 2026-10-25 integration and has identical content.
Chinese code comments in inherited note models are removed without changing
their fields, validation messages, or user-visible localization.

The package contains source code and metadata only. It contains no AstrBot
installation, user configuration, Matrix credentials, saves, archives, logs, or
other user data. The external AstrBot workspace was inspected read-only.
