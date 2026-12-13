"""Evidence-backed answers in the department's existing planning call."""

from __future__ import annotations

from iag.harness.leader_chat import LeaderChatEvidence

ANSWER_SCHEMA = {
    "type": "array",
    "maxItems": 8,
    "items": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "text": {"type": "string"},
            "kind": {
                "type": "string",
                "enum": [
                    "fact",
                    "judgment",
                    "unknown",
                    "proposal",
                    "acknowledgment",
                    "social",
                ],
            },
            "evidence_refs": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["text", "kind", "evidence_refs"],
    },
}


class DepartmentChatEvidence(LeaderChatEvidence):
    def __init__(self, observation, rules, question, metadata):
        super().__init__(observation, rules, question, [])
        self.identity = {
            "date": observation.game_date,
            "source": observation.state.get("source", "observation"),
        }
        runtime = (
            observation.state.get("domains", {})
            .get("military", {})
            .get("runtime_observation")
        )
        if runtime is not None:
            self.identity["saved_game_date"] = runtime.get("saved_source", {}).get(
                "game_date"
            )
            self.identity["date_source"] = (
                observation.state.get("fact_sources", {})
                .get("game_date", {})
                .get("source")
            )
            self.identity["other_fields"] = (
                "Dated save facts unless individually marked native_runtime; empire name is metadata, not a live name read."
            )
        name = metadata.get("name") or metadata.get("english_name")
        if (
            isinstance(name, str)
            and name.strip()
            and name.strip() != str(observation.country_id)
        ):
            self.identity["empire_name"] = name.strip()
        self._add(
            "coverage",
            self.identity,
            [self.identity["empire_name"]] if "empire_name" in self.identity else [],
        )

    def instruction(self):
        return (
            "\nFor this player message distinguish an order (reply_kind=decision), a factual/tool query "
            "(query), an execution-status question (status), and a clarification. Non-decisions require tasks=[] "
            "and create no plan or command. Answer the actual question, including date/empire name when asked; "
            "do not substitute a stock empty-plan or waiting message. Supply answer_sentences as natural sentences "
            "with kind and evidence_refs from the department answer evidence. Dates/names/quantities must match "
            "those rows. Saved facts have the stated saved date, not a claim of current runtime state. "
            "The platform appends this reply's no-plan/no-submission status; do not duplicate that status "
            "in answer_sentences or cite governance as evidence of an execution. S-references here belong "
            "only in answer_sentences; a separate evidence_basis uses its existing E-reference dictionary. "
            "No evidence means say what is unknown. A queried offer is not a submitted or confirmed effect. "
            "Use the same department model and tools; no separate classifier or reviewer call.\n"
        )

    def validate_answer(self, sentences):
        self.validate_shape(sentences)
        for sentence in sentences:
            if issue := self.check_issue(sentence):
                raise ValueError(
                    "Department answer evidence check failed: " + str(issue)
                )

    @staticmethod
    def validate_shape(sentences):
        if not isinstance(sentences, list) or len(sentences) > 8:
            raise ValueError(
                "answer_sentences must contain at most eight evidenced sentences"
            )
        for sentence in sentences:
            if (
                not isinstance(sentence, dict)
                or set(sentence) != {"text", "kind", "evidence_refs"}
                or not isinstance(sentence["text"], str)
                or not isinstance(sentence["evidence_refs"], list)
            ):
                raise ValueError(
                    "An answer sentence requires text, kind and evidence_refs"
                )

    def checked_answer(self, sentences):
        """Keep supported sentences; an unsupported aside must not erase the answer."""
        self.validate_shape(sentences)
        approved, audit = [], []
        for sentence in sentences:
            issue = self.check_issue(sentence)
            audit.append(
                {
                    **sentence,
                    "status": "suppressed" if issue else "shown",
                    **({"check": issue} if issue else {}),
                }
            )
            if issue is None:
                approved.append(sentence["text"].strip())
        return " ".join(approved), audit

    def render_answer(self, sentences):
        self.validate_answer(sentences)
        return " ".join(sentence["text"].strip() for sentence in sentences)

    def identity_answer(self):
        date = self.identity["date"]
        name = self.identity.get("empire_name")
        source = self.identity["source"]
        date_text = self.names.choose(
            f"观测日期为{date}。", f"The observation date is {date}."
        )
        if source == "save":
            date_text = self.names.choose(
                f"存档观测日期为{date}。", f"The saved observation date is {date}."
            )
        return date_text + (
            self.names.choose(f"帝国为{name}。", f"The empire is {name}.")
            if name
            else ""
        )
