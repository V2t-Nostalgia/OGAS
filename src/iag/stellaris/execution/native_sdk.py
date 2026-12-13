"""Shared recovered SDK metadata, without research-tool imports."""
import hashlib
import json

def catalog_fingerprint(catalog: dict) -> str:
    return hashlib.sha256(
        json.dumps(catalog, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def recovered_command_name(command: dict, index: int) -> str:
    return command.get("token_name") or f"token_{command.get('token') or 0:x}_{index}"


def recovered_command_metadata(sdk: dict, name: str) -> dict:
    """Canonical identity and construction types, without changing the SDK evidence.

    A Definition pointer serializes its key as a string. Candidate sources must
    use the same recovered storage codec as the native Builder, not that Writer
    overload's primitive type.
    """
    matches = [command for index, command in enumerate(sdk['commands'])
               if recovered_command_name(command, index) == name]
    if len(matches) != 1:
        raise ValueError('Command identity is missing or ambiguous in the exact SDK: ' + str(name))
    command = matches[0]
    fields = []
    for field in command.get('population_fields', command.get('fields', ())):
        kind, _, _, _ = field_layout(field, sdk.get('platform', 'linux-x86_64'))
        fields.append(dict(field, kind=kind, serialized_kind=field.get('kind'))
                      if kind != field.get('kind') else dict(field))
    return dict(command, token_name=name, population_fields=fields)


def caller_text_evidence(field: dict, command: dict, *, callers=None) -> tuple[dict, ...]:
    """Existing Constructor/Producer proof of caller text, never a name heuristic."""
    if field.get('indirect') or field.get('linux_indirect') or field.get('definition_type'):
        return ()
    if field.get('kind') == 'native_text_value':
        evidence = tuple(field.get('native_copy_parameter_evidence', ()))
        if evidence:
            return evidence
        if field.get('name') in command.get('observed_text_input_fields', ()):
            return ({'source':'observed_text_input_field', 'field':field['name']},)
    if field.get('kind') == 'string':
        if callers is None:
            callers = (e for f in command.get('population_fields', command.get('fields', ()))
                       for e in f.get('callsite_parameter_evidence', ()))
        return tuple(e for e in callers
                     if 'RenameDialog::DoRename(' in e.get('caller', ''))
    return ()


def direct_producer_literals(field: dict) -> tuple[dict, ...]:
    """Field-bound by-value observations, not addresses of native arguments.

    Recovery retains literal registers even for reference parameters. Their
    pointee values are unknown here; neither consumer may treat the addresses
    as scalar candidates. These observations do not establish a closed domain.
    """
    return tuple(evidence for evidence in field.get('callsite_parameter_evidence', ())
                 if evidence.get('dereferenced') is False
        and isinstance(evidence.get('literal'), dict)
        and type(evidence['literal'].get('value')) is int)


def field_layout(field: dict, platform: str) -> tuple[str, int, int, bool]:
    kind = field.get("storage_kind", field.get("kind", "other"))
    if field.get("indirect") or field.get("linux_indirect"):
        kind = "definition_pointer"
    offset = field.get("offset", field.get("linux_off"))
    widths = {
        "ref": 4,
        "u32": 4,
        "i32": 4,
        "u8": 1,
        "bool": 1,
        "u64": 8,
        "i64": 8,
        "game_date32": 4,
        "definition_member": 8,  # a pointer into the parent definition's member list
        "buildable_producer": 8,  # the command's owned buildable, filled only by a native producer
        "fleet_order_producer": 8,  # an engine-created owned order; no caller-supplied object bytes
    }
    width = widths.get(kind, 0)
    if kind == "bool" and field.get("bit_mask", 0) > 255:
        kind, width = "unsupported_bitfield", 0
    if kind == "definition_pointer" and field.get("definition_type"):
        width = 8  # a typed definition pointer on either 64-bit ABI
    elif platform in ("linux-x86_64", "windows-x64"):
        # a native-assigned CString / array / text value carries its own size; Windows fields only
        # get native_type + assignment_rva when the game's assignment function was recovered
        if (
            kind == "string"
            and field.get("native_type") == "CString"
            and field.get("assignment_rva")
            or kind in ("reference_array", "native_text_value")
            and field.get("assignment_rva")
        ):
            width = field["native_size"]
    if (platform == "windows-x64" and kind == "ship_design_value"
            and field.get("native_type") == "CShipDesign"):
        width = field["native_size"]
    # D045: retain observed native widths without inventing writable codecs.
    metadata_only_width = False
    if platform == "windows-x64" and not width and "serial_width" in field:
        width = field.get("storage_width", field["serial_width"])
        metadata_only_width = True
    direct = not metadata_only_width and field.get("confidence", "") in {
        "direct_dataflow",
        "arg",
        "lea",
        "pre",
        "post",
        "load",
    }
    if platform == "linux-x86_64":
        direct = field.get("confidence") == "direct_dataflow"
    # Uniform/container writers also contain an 'int' count argument. That is
    # not a scalar field, even when register flow recovers its address.
    writer = field.get("writer", "")
    if kind != "reference_array" and "serial_width" not in field and any(
        part in writer for part in ("Uniform", "Array", "Vector", "Label")
    ):
        kind, width = "container", 0
    return (
        kind,
        offset or 0,
        width,
        (
            direct
            and offset is not None
            and width != 0
            and not field.get("native_assignment_required", False)
        ),
    )


def flat_layout_complete(command: dict, platform: str) -> bool:
    """Only tightly covered POD/ref payloads are eligible for automatic probing."""
    fields = command["fields"]
    if any(f.get("storage_kind") == "ship_design_value" for f in fields):
        return False  # owning complete value, never a POD/flat memcpy contract
    if not fields or command.get("serializer_subobjects"):
        return False
    if len({f.get("name") for f in fields}) != len(fields):
        return False
    cursor = 0x1C if platform == "linux-x86_64" else 0x20
    for field in sorted(fields, key=lambda f: field_layout(f, platform)[1]):
        _, offset, width, writable = field_layout(field, platform)
        if not writable or not field.get("name") or offset != cursor:
            return False
        cursor += width
    return (cursor + 7) // 8 * 8 == command.get("size")


def _windows_population_complete(command: dict, platform: str) -> bool:
    """Windows: every byte from 0x20 to the size is a recovered writable field, except MSVC alignment
    padding in front of a field (a hole shorter than the field's natural alignment) and at the end."""
    from .monthly_trade_t378_layout import handles as _monthly_handles, population_complete as _monthly_complete
    if _monthly_handles(command):
        return _monthly_complete(command, platform)

    fields = command["fields"]
    if not fields or command.get("serializer_subobjects"):
        return False
    if len({f.get("name") for f in fields}) != len(fields):
        return False
    cursor = 0x20
    for field in sorted(fields, key=lambda f: field_layout(f, platform)[1]):
        _, offset, width, writable = field_layout(field, platform)
        alignment = width if width in (1, 2, 4, 8) else 8
        if not writable or not field.get("name") or offset != (cursor + alignment - 1) // alignment * alignment:
            return False
        cursor = offset + width
    return (cursor + 7) // 8 * 8 == command.get("size")


def population_layout_complete(command: dict, platform: str) -> bool:
    """Require recovered writes or ABI padding for every unrepresented byte.

    Unlike the initial POD-only gate, this accepts proven native subobjects and
    alignment holes, not arbitrary unaccounted payloads.
    """
    if platform != "linux-x86_64":
        return _windows_population_complete(command, platform)
    fields = command.get("population_fields", command["fields"])
    if not fields:
        return bool(command.get("empty_payload_proven") and command.get("size") == 32
                    and not command.get("serializer_subobjects"))
    if (
        command.get("nested_recovery_gaps")
        or command.get("serializer_subobjects")
    ):
        return False
    if len({f.get("name") for f in fields}) != len(fields):
        return False
    spans = []
    for field in fields:
        _, off, width, writable = field_layout(field, platform)
        if (
            not field.get("name")
            or not writable
            or off < 0x1C
            or off + width > (command.get("size") or 0)
        ):
            return False
        if any(off < end and start < off + width for start, end in spans):
            return False
        spans.append((off, off + width))
    writes = (command.get("factory_evidence") or {}).get("writes", [])
    # A nested native vptr can itself follow ABI padding. Merge its proven
    # initializer span before checking gaps, instead of treating the entire
    # padding + initialized vptr as one unexplained hole before the next field.
    proof = [(start, end, min(end - start, 8)) for start, end in spans]
    for write in writes:
        start, end = write["offset"], write["offset"] + write["width"]
        if start < 0 or end > command["size"]:
            return False
        if end > 0x1C:
            proof.append((max(0x1C, start), end, min(write["width"], 8)))
    # A proven inline value's tail padding belongs to that value, not the
    # alignment of the next serialized byte field. It is never a writable field.
    for region in command.get("native_value_regions", []):
        if not region.get("layout_verified") or region.get("kind") != "nonowning_native_coordinate":
            continue
        start, size = region["offset"], region["size"]
        members = {f["name"]: f for f in fields}
        if (region.get("alignment") != 8 or not 28 <= start < start + size <= command["size"] or
                set(region.get("members", {})) != {"x", "y", "origin", "randomized", "visual_height"} or
                any(name not in members or not start <= field_layout(members[name], platform)[1] < start + size
                    for name in region["members"].values()) or
                not any(w["offset"] == start and w["width"] == 8 and w.get("value") in
                        (["rva", region["vtable_rva"]], ("rva", region["vtable_rva"])) for w in writes)):
            return False
        end = start + region["initialized_extent"]
        if (size % 8 or not 0 <= start + size - end < 8 or
                region.get("padding_intervals") != [[end, start + size]]):
            return False
        if end < start + size:
            proof.append((end, start + size, 1))
    cursor = 0x1C
    for start, end, alignment in sorted(proof, key=lambda s: (s[0], -s[2], -s[1])) + [
        (command["size"], command["size"], 8)
    ]:
        if start > cursor and (
            alignment not in (1, 2, 4, 8)
            or start != (cursor + alignment - 1) // alignment * alignment
        ):
            return False
        cursor = max(cursor, end)
    return True
