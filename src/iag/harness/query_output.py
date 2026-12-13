"""Bound model-facing named state reads without changing their observation scope."""

import json
from collections.abc import Mapping


ECONOMIC_CATALOG = "economy_governance__describe_economic_variables"
ECONOMIC_QUERY = "economy_governance__query_economic_state"
MILITARY_CATALOG = "fleet_operations__describe_state_variables"
MILITARY_QUERY = "fleet_operations__query_runtime_state"
MILITARY_QUERY_MAX_BYTES = 24_000


def _fits(result, limit):
    # Monty uses the same JSON spacing, unescaped Unicode and a trailing newline.
    return len(json.dumps(result, ensure_ascii=False, sort_keys=True).encode("utf-8")) + 1 <= limit


def _largest_page(count, build, limit):
    """Find the largest prefix that fits, including continuation metadata."""
    low = 0
    while low < count:
        middle = (low + count + 1) // 2
        if _fits(build(middle), limit):
            low = middle
        else:
            count = middle - 1
    return build(low)


def _catalog_page(result, arguments, limit):
    variables = list(result["variables"].items())
    offset = arguments.get("window", {}).get("offset", 0)
    total = result.get("total", result.get("total_variables"))
    default_page = "window" not in arguments and len(variables) < total
    if not default_page and _fits(result, limit):
        return result

    def page(count):
        omitted = max(0, total - offset - count)
        value = {
            **result,
            "variables": dict(variables[:count]),
            "total": total,
            "next_offset": offset + count if omitted else None,
            "omitted_count": omitted,
        }
        if "returned_variables" in result:
            value["returned_variables"] = count
        return value

    return _largest_page(len(variables), page, limit)


def _row_page(batch, count):
    coverage = batch["coverage"]
    next_offset = coverage["offset"] + count
    page = {
        **batch,
        "coverage": {**coverage, "returned": count, "has_more": True, "next_offset": next_offset},
    }
    for name in ("rows", "row_keys", "row_sources", "groups"):
        if name in batch:
            page[name] = batch[name][:count]
    if "unknown_cells" in batch:
        page["unknown_cells"] = [cell for cell in batch["unknown_cells"] if cell[0] < count]
    return page


def _batch_page(result, arguments, limit):
    batches = result["results"]

    def page(complete_count, partial_count=0):
        retained = batches[:complete_count]
        if partial_count:
            retained = [*retained, _row_page(batches[complete_count], partial_count)]
        remaining = []
        for index in range(complete_count, len(batches)):
            coverage = batches[index]["coverage"]
            kept = partial_count if index == complete_count else 0
            omitted = coverage["returned"] - kept
            remaining.append({
                "batch_index": index,
                "omitted_count": omitted,
                "window": ({"offset": coverage["offset"] + kept, "limit": omitted} if omitted
                           else arguments["queries"][index].get("window", {})),
            })
        return {
            **result,
            "results": retained,
            "continuation": {
                "remaining_batches": remaining,
                "guidance": ("Batch indexes are zero-based. Resend one listed query at a time with the given "
                             "window and all other arguments unchanged. If no item fits, narrow the selected fields."),
            },
        }

    for count in range(len(batches) - 1, 0, -1):
        candidate = page(count)
        if _fits(candidate, limit):
            return candidate
    available = batches[0]["coverage"]["returned"]
    return _largest_page(max(0, available - 1), lambda count: page(0, count), limit)


def bound_named_query(name, arguments, result: Mapping, limit):
    if name in (ECONOMIC_CATALOG, MILITARY_CATALOG) and "variables" in result:
        return _catalog_page(result, arguments, limit)
    if name == MILITARY_QUERY:
        limit = min(limit, MILITARY_QUERY_MAX_BYTES)
    if name in (ECONOMIC_QUERY, MILITARY_QUERY) and result.get("results") and not _fits(result, limit):
        return _batch_page(result, arguments, limit)
    return result
