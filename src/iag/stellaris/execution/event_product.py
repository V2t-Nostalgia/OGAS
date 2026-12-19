"""Category grants and the single product description for event choices."""

from dataclasses import dataclass


@dataclass(frozen=True)
class EventCategory:
    key: str
    department: str
    namespaces: tuple[str, ...]
    types: tuple[str, ...]
    en: str
    zh: str

    def label(self, locale):
        return self.zh if locale == "zh-CN" else self.en


EVENT_CATEGORIES = (
    EventCategory("first_contact", "diplomacy", ("first_contact",), ("first_contact_event",),
                  "First contact", "首次接触"),
    EventCategory("exploration", "economy", ("anomaly", "ancrel", "archaeology", "precursor"), (),
                  "Anomalies and archaeology", "异常与考古"),
    EventCategory("colony", "economy", ("colony",), ("planet_event",),
                  "Colony events", "殖民地事件"),
    EventCategory("leader", "economy", ("leader", "paragon"), ("leader_event",),
                  "Leader events", "领袖事件"),
    EventCategory("security", "military", ("marauder", "pirate", "piracy"), (),
                  "Security events", "安全事件"),
    EventCategory("crisis", "military", ("crisis", "apoc", "graygoo", "nemesis"), (),
                  "Crisis events", "危机事件"),
    EventCategory("narrative", "diplomacy", (), (), "Other stories", "其他剧情"),
)
CATEGORIES = {category.key: category for category in EVENT_CATEGORIES}


def classify_event(event_key, event_type=None):
    namespace = event_key.partition(".")[0]
    if namespace == "deficit":
        # Keep the player's existing story grant, route the decision to the treasury.
        from dataclasses import replace
        return replace(CATEGORIES["narrative"], department="economy")
    for category in EVENT_CATEGORIES:
        if any(namespace == prefix or namespace.startswith(prefix + "_") for prefix in category.namespaces):
            return category
    return next((category for category in EVENT_CATEGORIES if event_type in category.types),
                CATEGORIES["narrative"])


def event_departments(categories):
    roles = {CATEGORIES[key].department for key in categories}
    if "narrative" in categories:
        roles.add("economy")
    return roles


def choice_department(proof):
    if proof.get("event_key", "").startswith("deficit."):
        return "economy"
    return CATEGORIES[proof["category"]].department


def category_grants(granted, locale, risk):
    return [{"category": category.key, "department": category.department,
             "label": category.label(locale), "granted": category.key in granted,
             "default": False, "risk": risk}
            for category in EVENT_CATEGORIES]
