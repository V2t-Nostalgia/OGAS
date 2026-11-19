"""Exact-image profiles for the existing read-only memory projections.

Anchor keys are the original reviewed 4.5.2 evidence locations, not addresses
to call. 4.5.4 uses explicit recovered locations and bytes, never a load-time
offset heuristic. Generated SDK object/definition locations are already current
and must not pass through this table.
"""
from dataclasses import dataclass

from .native_world_layout454 import PROFILE_454

BUILD_452 = '121ecb516cbc5f1d39917fbcc36620534384e2c2'
SHA_452 = '1c4c79a0ef8af7b984b797606373eb68b60fe421e4ef54c20e12e4a9398ba86b'


@dataclass(frozen=True)
class LiveStateLayout:
    build_id: str
    binary_sha256: str
    code: dict
    data: dict
    pop_job_colony_offset: int

    def address(self, anchor: int) -> int:
        if self.build_id == BUILD_452:
            return anchor
        key = str(anchor)
        if key in self.code:
            return self.code[key]['rva']
        return self.data[key]

    def signature(self, anchor: int, original: bytes) -> tuple[int, bytes]:
        if self.build_id == BUILD_452:
            return anchor, original
        record = self.code[str(anchor)]
        if not original or not bytes.fromhex(record['old']).startswith(original):
            raise ValueError('Unreviewed live-state signature for this build')
        expected = (bytes.fromhex(record['replacement']) if 'replacement' in record
                    else bytes.fromhex(record['new'])[:len(original)])
        if len(expected) < len(original):
            raise ValueError('Incomplete live-state signature for this build')
        return record['rva'], expected


LAYOUT_452 = LiveStateLayout(BUILD_452, SHA_452, {}, {}, 0x1b0)
LAYOUT_454 = LiveStateLayout(PROFILE_454['build_id'], PROFILE_454['binary_sha256'],
    PROFILE_454['code'], PROFILE_454['data'], PROFILE_454['pop_job_colony_offset'])


def live_state_layout(build_id: str, binary_sha256: str) -> LiveStateLayout:
    for layout in (LAYOUT_452, LAYOUT_454):
        if (build_id, binary_sha256) == (layout.build_id, layout.binary_sha256):
            return layout
    raise ValueError('Unreviewed live-state layout')
