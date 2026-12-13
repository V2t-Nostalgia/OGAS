"""Player-facing event cards, with save and live provenance kept explicit."""

from iag.stellaris.execution.player_event_choices import DEPARTMENT_BY_CATEGORY, event_category, hold_text


def player_event_cards(saved, rules, locale, *, live=None):
    items = []
    labels = {}
    live_rows = live["events"] if live is not None else ()
    live_ids = {row["open_event_id"] for row in live_rows}
    truncated = live["truncated"] if live is not None else False
    if saved:
        for group, status in (("scheduled", "scheduled"), ("other_player_event_records", "readiness_unknown")):
            records = saved[group]
            truncated |= records["truncated"]
            for row in records["rows"]:
                if row["saved_event_id"] in live_ids:
                    continue
                key = row["event_key"]
                if key not in labels:
                    labels[key] = rules.event_labels(key, locale) if rules else (None, None, [])
                event_type, title, options = labels[key]
                items.append({
                    "event_key": key, "saved_event_id": row["saved_event_id"], "title": title or key,
                    "department": DEPARTMENT_BY_CATEGORY[event_category(key, event_type)], "status": status,
                    "source": "save", "date": row["date"], "options": options, "options_truncated": False,
                    "from_scope": row.get("from_scope"),
                    "availability_notice": (
                        "存档仍记录着此事件。请在游戏内确认是否需要选择。"
                        if locale == "zh-CN" else
                        "This event remains in the save. Check in the game whether it needs a choice."
                    ),
                })
    for row in live_rows:
        items.append({
            "event_key": row["event_key"], "open_event_id": row["open_event_id"],
            "title": row["title"], "title_status": row["title_status"],
            "body": row["body"], "body_status": row["body_status"],
            "body_unavailable_message": (None if row["body"] else
                "当前正文由游戏生成，请在游戏内查看。" if locale == "zh-CN" else
                "The game generates this description. View it in the game."),
            "department": row["department"], "category": row["category"], "category_label": row["category_label"],
            "status": "waiting_for_player", "source": "runtime", "date": live["game_date"],
            "hold_reasons": row["hold_reasons"] or ["event_writer_unavailable"],
            "hold_messages": row["hold_messages"] or hold_text(["event_writer_unavailable"], locale),
            "options": [{"definition_ordinal": option["option_index"],
                         "labels": [{"key": option["option_key"], "text": option["label"]}],
                         "available": option["available"],
                         **({"reason_code": option["reason_code"], "reason_text": option["reason_text"]}
                            if not option["available"] else {}),
                         "effect_lines": option["effect_lines"],
                         "effect_disclosure": option["effect_disclosure"],
                         "hold_reasons": option["hold_reasons"], "hold_messages": option["hold_messages"]}
                        for option in row["options"]],
            "options_truncated": row["options_truncated"],
        })
    return {"available": saved is not None or live is not None, "error": None,
            "game_date": saved["game_date"] if saved else (live["game_date"] if live is not None else None),
            "items": items, "truncated": truncated}
