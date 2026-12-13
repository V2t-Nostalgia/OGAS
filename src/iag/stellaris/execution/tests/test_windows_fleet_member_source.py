import pytest
from pydantic import ValidationError

from iag.stellaris.execution.native_object_state import NativeQualifiedAccessor


def test_owner_member_keeps_actual_full_reference_without_inventing_getter():
    value = NativeQualifiedAccessor(accessor='owner_ref', value=0x03000007,
        value_type='CCountry_ref', member_name='native_object_owner_ref',
        member_offset=1100, member_width=4)
    assert value.function_rva is None and value.value == 0x03000007


@pytest.mark.parametrize('change', [
    {'member_width': None}, {'member_name': None}, {'member_offset': None},
    {'function_rva': 1}, {'accessor': 'controller_ref'}, {'member_width': 8},
])
def test_member_provenance_cannot_be_partial_or_mislabelled_as_getter(change):
    data = dict(accessor='owner_ref', value=0x03000007, value_type='CCountry_ref',
        member_name='native_object_owner_ref', member_offset=1100, member_width=4)
    with pytest.raises(ValidationError):
        NativeQualifiedAccessor(**(data | change))


def test_existing_getter_contract_still_requires_actual_function():
    assert NativeQualifiedAccessor(accessor='controller_ref', value=0, value_type='CCountry_ref',
                                   function_rva=123).function_rva == 123
    with pytest.raises(ValidationError):
        NativeQualifiedAccessor(accessor='controller_ref', value=0, value_type='CCountry_ref')
