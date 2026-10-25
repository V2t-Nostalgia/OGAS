"""Exact 4.5.2 CBin member-scope framing for correlation, not synthesis.

GetTok (0x42e18f0) consumes two-byte little-endian token IDs. Numeric token
payloads are fixed-width;0x0f/0x17 consume a u16 length and that many bytes.
Payload bytes are never searched for braces or token identifiers.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

SCOPE = "command_token_and_complete_0x41_block.v1"
FIXED_PAYLOADS = {0x0C: 4, 0x0D: 4, 0x0E: 1, 0x14: 4, 0x167: 8, 0x29C: 8, 0x414: 8}


@dataclass(frozen=True)
class Token:
    code: int
    begin: int
    end: int


def tokens(body: bytes, *, byte_budget: int = 8192, token_budget: int = 4096) -> tuple[Token, ...]:
    if not 2 <= byte_budget <= 16*1024*1024 or not 1 <= token_budget <= 2*1024*1024:
        raise ValueError("invalid_cbin_lexer_budget")
    if not 2 <= len(body) <= byte_budget:
        raise ValueError("serialized_body_outside_scope_budget")
    offset, result = 0, []
    while offset < len(body):
        begin = offset
        if offset + 2 > len(body):
            raise ValueError("truncated_cbin_token")
        code = int.from_bytes(body[offset : offset + 2], "little")
        offset += 2
        if code == 0:
            raise ValueError("unexpected_cbin_eof_token")
        if code in (0x0F, 0x17):
            if offset + 2 > len(body):
                raise ValueError("truncated_cbin_string_length")
            size = int.from_bytes(body[offset : offset + 2], "little")
            offset += 2 + size
        else:
            offset += FIXED_PAYLOADS.get(code, 0)
        if offset > len(body):
            raise ValueError("truncated_cbin_scalar_or_string")
        result.append(Token(code, begin, offset))
        if len(result) > token_budget:
            raise ValueError("cbin_token_budget_exhausted")
    return tuple(result)


def member_scope(body: bytes) -> dict:
    rows = tokens(body)
    if len(rows) < 11 or rows[1].code != 1 or rows[2].code != 3:
        raise ValueError("cbin_command_root_missing")
    blocks, index = {}, 3
    while index < len(rows) and rows[index].code != 4:
        field = rows[index].code
        if (
            field not in (0x1F3, 0x41)
            or field in blocks
            or index + 2 >= len(rows)
            or rows[index + 1].code != 1
            or rows[index + 2].code != 3
        ):
            raise ValueError("cbin_root_block_unknown_duplicate_or_incomplete")
        start, depth = index, 1
        index += 3
        while index < len(rows) and depth:
            depth += (rows[index].code == 3) - (rows[index].code == 4)
            if depth > 64:
                raise ValueError("cbin_nesting_budget_exhausted")
            index += 1
        if depth:
            raise ValueError("cbin_root_block_unclosed")
        blocks[field] = (rows[start].begin, rows[index - 1].end)
    if set(blocks) != {0x1F3, 0x41} or index != len(rows) - 1 or rows[index].code != 4:
        raise ValueError("cbin_root_missing_block_or_trailing_bytes")
    begin, end = blocks[0x41]
    canonical = body[:2] + body[begin:end]
    return {
        "scope": SCOPE,
        "command_token": rows[0].code,
        "member_range": [begin, end],
        "header_range": list(blocks[0x1F3]),
        "canonical_hex": canonical.hex(),
        "sha256": hashlib.sha256(canonical).hexdigest(),
        "full_sha256": hashlib.sha256(body).hexdigest(),
    }


def header_fields(body: bytes, span: list[int]) -> dict:
    """Lossless token-path observations, not guessed SInternalData semantics."""
    rows = [row for row in tokens(body) if span[0] <= row.begin < span[1]]
    result, index = {}, 3
    while index < len(rows) - 1:
        field = rows[index]
        if index + 2 >= len(rows) or rows[index + 1].code != 1:
            raise ValueError("cbin_header_field_framing_unknown")
        value = index + 2
        end = value + 1
        if rows[value].code == 3:
            depth = 1
            while end < len(rows) and depth:
                depth += (rows[end].code == 3) - (rows[end].code == 4)
                end += 1
            if depth:
                raise ValueError("cbin_header_field_unclosed")
        if field.code in result:
            raise ValueError("cbin_header_duplicate_field")
        result[field.code] = {
            "token_path": [0x1F3, field.code],
            "value_token": rows[value].code,
            "value_hex": body[rows[value].begin : rows[end - 1].end].hex(),
            "range": [field.begin, rows[end - 1].end],
        }
        index = end
    return result


def compare_command_bodies(submitted: bytes, creator: bytes) -> dict:
    """Measure header restamping separately from the correlation digest."""
    a, b = member_scope(submitted), member_scope(creator)
    a_begin, a_end = a["header_range"]
    b_begin, b_end = b["header_range"]
    fields_a = header_fields(submitted, a["header_range"])
    fields_b = header_fields(creator, b["header_range"])
    differences = []
    for field in sorted(fields_a.keys() | fields_b.keys()):
        left, right = fields_a.get(field), fields_b.get(field)
        if (left or {}).get("value_hex") != (right or {}).get("value_hex"):
            differences.append(
                {"token_path": [0x1F3, field], "submitted": left, "creator": right}
            )
    return {
        "scope": SCOPE,
        "submitted": a,
        "creator": b,
        "full_bytes_equal": submitted == creator,
        "members_equal": a["sha256"] == b["sha256"],
        "outside_header_equal": submitted[:a_begin] + submitted[a_end:]
        == creator[:b_begin] + creator[b_end:],
        "header_field_differences": differences,
    }


def writer_member_fields(body: bytes) -> dict[tuple[int, ...], tuple[bytes, ...]]:
    """Lossless named Writer values, including nested and repeated assignments.

    This is a read-only comparison index. It neither synthesizes a body nor
    infers reference types from integer payloads. Anonymous list values remain
    in their enclosing field's bytes instead of receiving invented names.
    """
    framing = member_scope(body)
    begin, end = framing['member_range']
    rows = [row for row in tokens(body) if begin <= row.begin < end]
    fields = {}

    def value(index, path, depth):
        if depth > 64 or index >= len(rows):
            raise ValueError('cbin_member_value_incomplete')
        if rows[index].code != 3:
            if rows[index].code in (1, 4):
                raise ValueError('cbin_member_value_missing')
            return index + 1
        index += 1
        while index < len(rows) and rows[index].code != 4:
            if index + 1 < len(rows) and rows[index + 1].code == 1:
                label = rows[index]
                if label.code <= 4 or label.end-label.begin != 2:
                    raise ValueError('cbin_member_label_not_a_token')
                nested = (*path, label.code)
                start = index + 2
                index = value(start, nested, depth + 1)
                fields.setdefault(nested, []).append(body[rows[start].begin:rows[index-1].end])
            else:
                index = value(index, path, depth + 1)
        if index >= len(rows):
            raise ValueError('cbin_member_scope_unclosed')
        return index + 1

    if value(2, (0x41,), 0) != len(rows):
        raise ValueError('cbin_member_trailing_tokens')
    return {path:tuple(values) for path, values in fields.items()}
