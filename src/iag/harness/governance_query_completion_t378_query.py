"""Expose already-produced colony facts in the ordinary authorized query."""


def install_colony_fields(provider, variable_type):
    # These metrics already exist in extract_game_state.colony_metrics. Their
    # values/unknown states are reused; no second save traversal or dataset.
    for key, description, unit, kind, path in (
        ("automation_enabled", "Recorded colony automation flag", "boolean", "boolean",
         ("metrics", "automation_enabled")),
        ("ascension_tier", "Recorded colony ascension tier", "tier", "number",
         ("metrics", "ascension_tier")),
        ("designation", "Recorded colony designation key", "identifier", "string",
         ("metrics", "designation")),
        ("final_designation", "Recorded final colony designation key", "identifier", "string",
         ("metrics", "final_designation")),
        ("favorite_jobs", "Recorded category/job preferences; missing remains null",
         "structured_records", "array", ("metrics", "job_rules", "favorite_jobs")),
    ):
        provider.variables["colonies"][key] = variable_type(description, unit, kind, path, scope="colony")
