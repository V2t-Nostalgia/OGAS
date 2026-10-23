import hashlib
import unittest

from serialized_command_scope import compare_command_bodies, member_scope


def u16(number):
    return number.to_bytes(2, "little")


def body(member, header=b""):
    return (
        u16(1000)
        + u16(1)
        + u16(3)
        + u16(0x1F3)
        + u16(1)
        + u16(3)
        + header
        + u16(4)
        + u16(0x41)
        + u16(1)
        + u16(3)
        + member
        + u16(4)
        + u16(4)
    )


class MemberScopeTests(unittest.TestCase):
    def test_header_restamping_is_measured_without_relaxing_non_header_equality(self):
        first = body(b"", u16(90) + u16(1) + u16(0x14) + bytes(4))
        second = body(b"", u16(90) + u16(1) + u16(0x14) + b"\x01\0\0\0")
        result = compare_command_bodies(first, second)
        self.assertTrue(result["members_equal"])
        self.assertTrue(result["outside_header_equal"])
        self.assertFalse(result["full_bytes_equal"])
        self.assertEqual(
            result["header_field_differences"][0]["token_path"], [0x1F3, 90]
        )
        changed = body(u16(90) + u16(1) + u16(0x14) + bytes(4))
        result = compare_command_bodies(first, changed)
        self.assertFalse(result["outside_header_equal"])
        self.assertFalse(result["members_equal"])

    def test_canonical_bytes_exclude_only_header_and_root_wrapper(self):
        members = u16(90) + u16(1) + u16(0x14) + b"\x04\x00\x03\x00"
        one = member_scope(body(members, u16(91) + u16(1) + u16(0x0C) + bytes(4)))
        two = member_scope(
            body(members, u16(91) + u16(1) + u16(0x0C) + b"\x01\x00\x00\x00")
        )
        self.assertEqual(one["sha256"], two["sha256"])
        self.assertNotEqual(one["full_sha256"], two["full_sha256"])
        canonical = u16(1000) + u16(0x41) + u16(1) + u16(3) + members + u16(4)
        self.assertEqual(one["canonical_hex"], canonical.hex())
        self.assertEqual(one["sha256"], hashlib.sha256(canonical).hexdigest())
        self.assertNotEqual(
            one["sha256"], member_scope(body(members[:-1] + b"\x01"))["sha256"]
        )

    def test_nested_and_string_payload_tokens_do_not_change_framing(self):
        text = b"\x04\x00\xf3\x01\x41\x00"
        members = u16(70) + u16(1) + u16(3) + u16(0x0F) + u16(len(text)) + text + u16(4)
        result = member_scope(body(members))
        self.assertEqual(
            result["canonical_hex"],
            (u16(1000) + u16(0x41) + u16(1) + u16(3) + members + u16(4)).hex(),
        )

    def test_partial_unknown_duplicate_or_trailing_input_fails_closed(self):
        complete = body(u16(80) + u16(1) + u16(0x14) + bytes(4))
        for cut in range(len(complete)):
            with self.subTest(cut=cut), self.assertRaises(ValueError):
                member_scope(complete[:cut])
        for value in (
            complete + b"\x04\x00",
            complete.replace(u16(0x41), u16(0x1F3), 1),
            complete.replace(u16(0x41), u16(0x42), 1),
            body(u16(0x0F) + u16(100) + b"x"),
        ):
            with self.assertRaises(ValueError):
                member_scope(value)


if __name__ == "__main__":
    unittest.main()
