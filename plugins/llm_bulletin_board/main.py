"""A bulletin board the ministers of one empire share: post a notice, read the board.

A notice addressed to a minister also wakes that minister, so departments can ask each
other for things without the player carrying messages between them.
"""

import json
import threading

from iag.harness.calendar import GameDate
from iag.plugin import EventMessage

from iag.plugin import Plugin, ogas

ROLES = ("supreme_leader", "economy", "diplomacy", "military")


@ogas.register
class LLmBulletinBoard(Plugin):
    version = "1.2.0"
    _lock = threading.RLock()
    author = "OGAS"
    description = "A bulletin board the ministers of one empire share; a notice wakes its addressee."

    def _path(self, caller):
        return self.data_dir / f"board-{caller.campaign}-{caller.country_id}.json"

    def _notices(self, caller):
        with self._lock:
            path = self._path(caller)
            return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []

    @ogas.prompt
    def prompt(self, caller):
        return ("Use the board for news and coordination between offices. Read existing tasks first. "
                "Sign the original id with settle_notice(operation='confirm', id=..., result=...) to "
                "report what you accomplished. The author checks the result and signs the same id. "
                "A reply belongs on that task. For a fact with no work attached use post_notice(kind='news').")

    def step(self, n, role):
        if n.get("closed"):
            return "closed"
        if n.get("kind") == "news":
            return "read"
        missing = self.parties(n) - {n["from"]} - n.get("reports", {}).keys()
        if role in missing:
            return "confirm with result"
        if role in n.get("confirmed", ()):
            return "signed"
        if role == n["from"] and missing:
            return "await " + ", ".join(sorted(missing))
        return "confirm"

    @ogas.state
    def state(self, caller):
        todo = {}
        for notice in self._notices(caller):
            if caller.role in self.parties(notice) and not notice.get("closed"):
                step = self.step(notice, caller.role)
                if step not in ("signed", "read") and not step.startswith("await "):
                    todo.setdefault(step, []).append(str(notice["id"]))
        lines = [f"Board {step}: {', '.join(ids)}." for step, ids in todo.items()]
        if "confirm" in todo:
            lines.append("After checking reports, sign the accepted ids together in run_python: "
                         "result=[settle_notice(id=i,operation='confirm')['id'] for i in accepted_ids].")
        if "confirm with result" in todo:
            lines.append("Report actual outcomes with settle_notice(id=..., operation='confirm', result=...). "
                         "Use the original ids, including earlier requests fulfilled by the same order.")
        return " ".join(lines)

    @staticmethod
    def parties(n):
        return set(ROLES) if n["to"] == "all" else {n["from"], n["to"]}

    def _save(self, caller, notices):
        path = self._path(caller)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(notices, ensure_ascii=False), encoding="utf8")
        tmp.replace(path)

    def pending_work(self, caller):
        today = GameDate.parse(caller.game_date)
        for notice in self._notices(caller):
            if notice.get("closed"):
                continue
            old = notice["game_date"] and today.ordinal >= GameDate.parse(notice["game_date"]).add_months(1).ordinal
            for role in self.parties(notice):
                if notice.get("kind") == "news" and role in notice["read_by"]:
                    continue
                if role == notice["from"] and not (old or notice.get("reports")):
                    continue
                key = f"board/{notice['id']}/{len(notice.get('reports', {}))}/{int(bool(old))}"
                step = self.step(notice, role)
                if step == "signed":
                    continue
                detail = f"#{notice['id']} {notice['game_date']} ({step}) {notice['text']}"
                if step.startswith("await "):
                    detail += " No signature due. Review the target's current state before following up."
                if step == "read":
                    detail += " Use read_board() to acknowledge this news."
                if role == notice["from"] and step == "confirm":
                    detail += " " + " ".join(f"{who} {r.get('date', '')}: {r['result']}" for who,r in notice["reports"].items())
                yield role, key, "review_notice" if old else "board_notice", detail

    @ogas.tool("post_notice", "Send a notice to another department or all. Return your own routine's findings in its result.", lambda caller: {
        "type": "object",
        "properties": {"to": {"type": "string", "enum": [role for role in (*ROLES, "all") if role != caller.role]},
                       "text": {"type": "string"},
                       "kind": {"enum": ["task", "news"], "description": "Tasks need a result. News closes on reading."},
                       "urgent": {"type": "boolean", "description": "Wake the addressee at once."}},
        "required": ["to", "text"], "additionalProperties": False})
    def post_notice(self, arguments, caller):
        if arguments["to"] not in (*ROLES, "all") or arguments["to"] == caller.role:
            raise ValueError(f"post_notice is for another office or all. Use result = text for your own {caller.role} review.")
        with self._lock:
            notices = self._notices(caller)
            for item in reversed(notices):
                if (not item.get("closed") and item["from"] == caller.role and item["to"] == arguments["to"]
                        and item["text"].strip() == arguments["text"].strip()
                        and item.get("kind", "task") == arguments.get("kind", "task")):
                    return {"posted":item["id"], "to":item["to"], "next_step":self.step(item,caller.role),
                            "reports":item.get("reports", {})}
            notice = {"id": len(notices) + 1, "from": caller.role, "to": arguments["to"],
                      "text": str(arguments["text"]), "game_date": caller.game_date, "read_by": []}
            if arguments.get("kind") == "news":
                notice.update(kind="news", read_by=[caller.role])
            self._save(caller, [*notices, notice])
        for role in self.parties(notice) - {caller.role}:
            self.host.emit(caller.country_id, role, EventMessage(
                source=self.name, event_name="board_notice", event_id=f"board/{notice['id']}/0/0",
                detail=f"#{notice['id']} {caller.game_date} ({self.step(notice, role)}) {notice['text']}", emergency_level_float=1, game_date=caller.game_date,
                IsEmergency=bool(arguments.get("urgent"))))
        return {"posted": notice["id"], "to": notice["to"]}

    @ogas.tool("read_board", "Read your active notices. Set all to include closed notices.", {
        "type": "object", "properties": {"all": {"type": "boolean"}}, "additionalProperties": False})
    def read_board(self, arguments, caller):
        with self._lock:
            notices = self._notices(caller)
            shown = [n for n in notices if caller.role in self.parties(n) and (arguments.get("all") or not n.get("closed"))]
            for notice in shown:
                if caller.role not in notice["read_by"]:
                    notice["read_by"].append(caller.role)
                if notice.get("kind") == "news" and set(notice["read_by"]) == self.parties(notice):
                    notice.update(closed=True, closed_on=caller.game_date)
            self._save(caller, notices)
            return {"notices": [dict(n, next_step=self.step(n, caller.role)) for n in shown]}

    @ogas.tool("settle_notice", "Tasks only. Assignee confirms with result. Author confirms after all reports arrive. Use read_board() for news and pending reports.", {
        "type": "object", "properties": {"id": {"type": "integer"}, "result": {"type": "string"},
            "operation": {"type": "string", "enum": ["report", "confirm", "reopen"]}},
        "required": ["id", "operation"], "additionalProperties": False})
    def settle_notice(self, arguments, caller):
        with self._lock:
            notices = self._notices(caller)
            role = caller.role
            n = next((n for n in notices if n["id"] == arguments["id"] and role in self.parties(n)), None)
            if not n:
                raise ValueError("Check read_board for notices assigned to your department")
            if n.get("closed"):
                return n
            reports = n.setdefault("reports", {})
            parties = self.parties(n)
            op = arguments["operation"]
            text = arguments.get("result", "").strip()
            if n.get("kind") == "news":
                raise ValueError("Read this news with read_board")
            if op == "reopen":
                n.update(reports={}, confirmed=[])
            elif op in ("confirm", "report"):
                if role != n["from"] and (op == "report" or role not in reports):
                    if not text:
                        raise ValueError(f"Report your result for notice {n['id']} in the result field")
                    reports[role] = {"result": text, "date": caller.game_date}
                    n["confirmed"] = sorted(set(n.get("confirmed", ())) - {role, n["from"]})
                elif op == "report":
                    raise ValueError("The author confirms a report from the assignee")
                if op == "confirm":
                    if role == n["from"] and reports.keys() != parties - {role}:
                        raise ValueError(f"#{n['id']} {self.step(n, role)}. Read reports with read_board() before signing.")
                    n["confirmed"] = sorted(set(n.get("confirmed", ())) | {role})
                    if parties == set(n["confirmed"]):
                        n.update(closed=True, closed_on=caller.game_date)
            else:
                raise ValueError("Choose report, confirm or reopen")
            self._save(caller, notices)
            return n
