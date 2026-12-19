"""One minister takes a mandate, the issuing leader checks the result."""
import json
import threading

from iag.plugin import Plugin, ogas

LEADER = "supreme_leader"
OFFICES = ("economy", "diplomacy", "military")


@ogas.register
class CabinetOrders(Plugin):
    author = "OGAS"
    version = "1.0.0"
    description = "Direct cabinet orders, departmental reports and leader review."

    def on_load(self):
        self.lock = threading.RLock()

    def path(self, caller):
        return self.data_dir / f"{caller.campaign}-{caller.timeline}-{caller.country_id}.json"

    def read(self, caller):
        with self.lock:
            path = self.path(caller)
            return json.loads(path.read_text("utf8")) if path.exists() else []

    @ogas.prompt
    def prompt(self, caller):
        if caller.role == LEADER:
            return ("Use cabinet_order(operation='issue', to=..., text=...) for a binding objective "
                    "and a checkable outcome. Assigned orders await the minister. Change the objective "
                    "with issue and replaces=[id]. Return a report with instructions or accept a completed report.")
        return ("Carry out cabinet orders within your authority. Choose the method. "
                "Use cabinet_order on the original id to report verified results with receipts "
                "or mark blocked with the reason and decision needed.")

    def pending_work(self, caller):
        for row in self.read(caller):
            if row["state"] in ("accepted", "cancelled"):
                continue
            target = row["to"] if row["state"] == "assigned" else LEADER
            last = row["history"][-1]
            detail = f"#{row['id']} {row['to']} / {row['text']}"
            if last["operation"] != "issue":
                detail += f" / {last['operation']}: {last['text']}"
            key = f"cabinet/{caller.timeline}/{row['id']}/{len(row['history'])}"
            if row["state"] == "partial":
                yield row["to"], key, "cabinet_partial", detail
            yield target, key, "cabinet_" + row["state"], detail

    @ogas.tool("cabinet_order", "List open orders or inspect one id. Leader issues, returns, accepts or "
               "cancels. Pass replaces=[ids] on issue to retire previous orders for that office in the same operation. Assigned office uses report for completed objectives, partial for remaining work or blocked for a decision. Include each target, result and receipt in text.", {
        "type": "object", "additionalProperties": False,
        "properties": {"operation": {"enum": ["list", "issue", "report", "partial", "blocked", "return", "accept", "cancel"]},
                       "replaces": {"type": "array", "uniqueItems": True, "items": {"type": "integer", "minimum": 1}},
                       "id": {"type": "integer", "minimum": 1}, "to": {"enum": list(OFFICES)},
                       "text": {"type": "string", "minLength": 1}},
        "required": ["operation"]})
    def order(self, args, caller):
        op, ident = args["operation"], args.get("id")
        text = args.get("text", "").strip()
        leader = caller.role == LEADER
        with self.lock:
            rows = self.read(caller)
            replaces = args.get("replaces", [])
            if replaces and op != "issue":
                raise ValueError("Only issue takes replaces")
            if op == "issue":
                if not leader:
                    raise PermissionError("Only the leader issues orders")
                if args.get("to") not in OFFICES or not text or ident is not None:
                    raise ValueError("Supply one office and an objective")
                for row in rows:
                    if (row["to"] == args["to"] and row["text"] == text
                            and row["state"] not in ("accepted", "cancelled")):
                        return row
                row = dict(id=len(rows)+1, to=args["to"], text=text, history=[])
                if replaces:
                    prior = [r for r in rows if r["id"] in replaces and r["to"] == args["to"]
                             and r["state"] not in ("accepted", "cancelled")]
                    if len(prior) != len(replaces):
                        raise ValueError("Use list and select open orders for the same office")
                    row["replaces"] = replaces
                    for old in prior:
                        old.update(state="cancelled", replaced_by=row["id"])
                        old["history"].append(dict(operation="cancel", role=caller.role, date=caller.game_date,
                                                   text=f"Replaced by #{row['id']}"))
                rows.append(row)
                state = "assigned"
            else:
                visible = [r for r in rows if leader or caller.role == r["to"]]
                if op == "list" and ident is None:
                    return [{**{k:v for k,v in r.items() if k != "history"}, "latest": r["history"][-1]}
                            for r in visible
                            if r["state"] not in ("accepted", "cancelled")]
                row = next((r for r in visible if r["id"] == ident), None)
                if row is None:
                    raise ValueError("Unknown cabinet order for this office")
                if op == "list":
                    return row
                if op in ("report", "partial", "blocked") and not leader and row["state"] in ("assigned", "partial", "blocked"):
                    state = "reported" if op == "report" else op
                elif leader and op == "return" and row["state"] in ("reported", "partial", "blocked"):
                    state = "assigned"
                elif leader and op == "accept" and row["state"] == "reported":
                    state = "accepted"
                elif leader and op == "cancel" and row["state"] not in ("accepted", "cancelled"):
                    state = "cancelled"
                else:
                    if row["state"] in ("accepted", "cancelled"):
                        next_step = "Use list with id for the final record."
                    elif leader and row["state"] == "assigned":
                        next_step = (f"Await {row['to']}. To change the objective use issue with "
                                     f"to={row['to']!r}, text and replaces=[{ident}].")
                    elif leader:
                        next_step = "Return with instructions or cancel."
                        if row["state"] == "reported":
                            next_step += " Accept if verified."
                    elif row["state"] == "reported":
                        next_step = "Await supreme_leader review."
                    else:
                        next_step = "Use report, partial or blocked with text."
                    raise ValueError(f"#{ident} {row['to']} {row['state']}. {next_step}")
                if not text and op != "accept":
                    raise ValueError("Supply the result, blocker or instructions in text")
            row["state"] = state
            row["history"].append(dict(operation=op, role=caller.role, date=caller.game_date, text=text))
            path = self.path(caller)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf8")
            tmp.replace(path)
            return row
