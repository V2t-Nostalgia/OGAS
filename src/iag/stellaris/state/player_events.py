"""Country-scoped save evidence for event decisions and the situation log."""
from collections import Counter
import re

from iag.stellaris.game_knowledge import parse_clausewitz
from .department_action_facts import record_id
from .planet_profiles import STRUCTURAL_TOKEN_RE


def fields(value):
    return dict(value) if isinstance(value, list) else {}


def scope(value):
    row = fields(value)
    return {"type": row["type"], "id": record_id(row.get("id"))} if row.get("type") else None


def repeated_top_level_records(index, name):
    """Parse repeated top-level records without collapsing duplicate keys."""
    if not index.text:
        return []
    return index._memo(("repeated_records", name), lambda: _records_named(index.text, name))


def _records_named(text, name):
    records = []
    header = re.compile(re.escape(name) + r"\s*=\s*\{")
    # Searching the literal first skips megabytes of unrelated object tables.
    for start in header.finditer(text):
        if start.start() and text[start.start() - 1] != "\n":
            continue
        depth = 1
        for token in STRUCTURAL_TOKEN_RE.finditer(text, start.end()):
            depth += (token[0] == "{") - (token[0] == "}")
            if depth == 0:
                records.append(dict(parse_clausewitz(text[start.end():token.start()], preserve_anonymous=True)))
                break
    return records


def player_event_records(index):
    return repeated_top_level_records(index, "player_event")


def selection_history(index):
    history = dict(parse_clausewitz(index.optional_section("open_player_event_selection_history"),
                                   preserve_anonymous=True))
    return [{"open_event_id": event_id, "human": human, "option_index": option}
            for _, row in history.get("selected", []) if isinstance(row, list)
            if (event_id := record_id(fields(row).get("player_event"))) is not None
            if (human := (-1 if str(fields(row).get("human")) == "-1" else record_id(fields(row).get("human")))) is not None
            if (option := record_id(fields(row).get("option"))) is not None]


def _records(index, manager, field):
    rows = index._memo(("player_event_objects", manager, field),
                       lambda: dict(parse_clausewitz(index.optional_section(manager))).get(field, []))
    return ((id_, fields(value)) for key, value in rows if (id_ := record_id(key)) is not None
            and isinstance(value, list))


def _counted(rows, limit):
    return {"observed_count": len(rows), "truncated": len(rows) > limit, "rows": rows[:limit]}


def owned_first_contacts(index, owner):
    for id_, row in _records(index, "first_contacts", "contacts"):
        if record_id(row.get("owner")) == owner:
            yield id_, row


def first_contact_records(index, owner):
    for id_, row in owned_first_contacts(index, owner):
        current = fields(row.get("event"))
        yield {"id": id_, "stage": row.get("stage"), "status": row.get("status"),
               "event_key": current.get("event_id"), "saved_event_id": record_id(current.get("player_event")),
               "expired": current.get("expired"), "source": "save:first_contacts/contacts"}


def project_player_events(index, owner, date, *, limit=16):
    country = dict(index.country_entries(owner))
    modules = fields(country.get("modules"))
    recorded = []
    for raw in player_event_records(index):
        if record_id(raw.get("country")) != owner or record_id(raw.get("id")) is None or not raw.get("event"):
            continue
        # A future date on a serialized player event can be its response deadline.
        # Only the separate delayed-event records establish scheduled delivery.
        recorded.append({"saved_event_id": record_id(raw["id"]), "event_key": raw["event"], "date": raw.get("date"),
                         "scope": scope(raw.get("scope")), "from_scope": scope(fields(raw.get("scope")).get("from")),
                         "source": "save:player_event", "awaiting_player": None})
    delayed = [
        {"event_key": row.get("event", row.get("event_id")), "date": row.get("date"), "days": row.get("days"),
         "scope": scope(row.get("scope")), "source": "save:country/modules/standard_event_module/delayed_event"}
        for key, data in modules.get("standard_event_module", []) if key == "delayed_event"
        if (row := fields(data))
    ]
    logs = []
    for kind, data in country.get("events", []):
        row = fields(data)
        if kind in {"event_chain", "special_project"} and row.get(kind):
            logs.append({"kind": kind, "key": row[kind], "id": record_id(row.get("id")),
                         "scope": scope(row.get("scope")), "source": "save:country/events"})
    contacts = list(first_contact_records(index, owner))
    situations = [
        {"id": id_, "key": row.get("type"), "approach": row.get("approach"), "stage": row.get("stage"),
         "progress": row.get("progress"), "target": scope(row.get("target")), "source": "save:situations/situations"}
        for id_, row in _records(index, "situations", "situations") if record_id(row.get("country")) == owner
    ]
    archaeology = [
        {"id": id_, "key": row.get("type"), "stage": row.get("stage", row.get("index")),
         "excavator_fleet_id": record_id(row.get("excavator_fleet")), "source": "save:archaeological_sites/sites"}
        for id_, row in _records(index, "archaeological_sites", "sites")
        if record_id(row.get("last_excavator_country")) == owner
    ]
    agenda = fields(country.get("government"))
    return {"schema": "ogas.saved_player_events.v1", "game_date": date, "awaiting_player": None,
            "availability_source": "current_runtime_query_required",
            "scheduled": _counted([], limit), "other_player_event_records": _counted(recorded, limit),
            "delayed": _counted(delayed, limit), "event_log": _counted(logs, limit),
            "first_contacts": _counted(contacts, limit), "archaeology": _counted(archaeology, limit),
            "anomalies": None, "situations": _counted(situations, limit),
            "agenda": {"key": agenda.get("council_agenda"), "progress_raw": agenda.get("council_agenda_progress"),
                       "source": "save:country/government/council_agenda"} if agenda.get("council_agenda") else None,
            "last_completed_special_project": country.get("last_completed_special_project") or None}


def event_selection_counts(index, owner, event_id, *, managed=False):
    # A selection record carries a human slot, not a country reference. Only
    # use it when the save has exactly one player country and it is the actor.
    if not managed and index.player_countries() != [owner]:
        return None
    return Counter((row["human"], row["option_index"]) for row in selection_history(index)
                   if row["open_event_id"] == event_id)
