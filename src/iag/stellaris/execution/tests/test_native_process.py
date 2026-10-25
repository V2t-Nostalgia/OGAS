import gc
import os
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import weakref

from iag.stellaris.execution.native_process import (
    ProcessObservation, ReadOnlyProcessMemory, SessionChanged, check_process,
)


class SessionMemoryTests(unittest.TestCase):
    def test_descriptor_is_reused_but_bytes_are_not_cached(self):
        memory = ReadOnlyProcessMemory(Path('/proc/123'))
        with patch('os.open', return_value=91) as opened, patch('os.close') as closed, \
                patch('os.pread', create=True, side_effect=[b'old', b'new']) as read:
            self.assertEqual(memory.read(0x1000, 3), b'old')
            self.assertEqual(memory.read(0x1000, 3), b'new')
            opened.assert_called_once_with(Path('/proc/123/mem'), os.O_RDONLY | getattr(os, 'O_CLOEXEC', 0))
            self.assertEqual(read.call_count, 2)
            self.assertEqual(memory.open_count, 1)
            closed.assert_not_called()
            memory.close()
            memory.close()
            closed.assert_called_once_with(91)
            with self.assertRaises(SessionChanged):
                memory.read(0x1000, 3)
            self.assertEqual(opened.call_count, 1)

    def test_abandoned_session_releases_descriptor_without_holding_itself_alive(self):
        with patch('os.open', return_value=91), patch('os.close') as closed, \
                patch('os.pread', create=True, return_value=b'x'):
            memory = ReadOnlyProcessMemory(Path('/proc/123'))
            memory.read(1, 1)
            reference = weakref.ref(memory)
            del memory
            gc.collect()
            self.assertIsNone(reference())
            closed.assert_called_once_with(91)

    def observation(self):
        observer = ProcessObservation.__new__(ProcessObservation)
        observer.s = SimpleNamespace(pid=123, process_start_ticks='456', world_identity=0x2000,
                                     world_global_rva=0x100, date_offset=0xc0)
        observer.process = Path('/proc/123')
        observer.executable = '/game/stellaris'
        observer.databases = []
        observer.memory = ReadOnlyProcessMemory(observer.process)
        self.addCleanup(observer.close)
        return observer

    @staticmethod
    def process_read(_fd, size, address):
        return {0x1100: struct.pack('<Q', 0x2000),
                0x20c0: struct.pack('<I', 42)}[address][:size]

    def test_snapshots_share_descriptor_and_recheck_identity_on_both_boundaries(self):
        observer = self.observation()
        with patch('iag.stellaris.execution.native_process.check_process') as identity, \
                patch.object(Path, 'read_text', return_value='1000-9000 r-xp 00000000 00:00 0 /game/stellaris\n'), \
                patch('os.open', return_value=91) as opened, patch('os.close') as closed, \
                patch('os.pread', create=True, side_effect=self.process_read):
            a = observer.snapshot(set())
            b = observer.snapshot(set())
            self.assertEqual(a, b)
            self.assertEqual(identity.call_count, 4)
            self.assertEqual(opened.call_count, 1)
            closed.assert_not_called()
            identity.side_effect = SessionChanged('PID changed')
            with self.assertRaises(SessionChanged):
                observer.snapshot(set())
            closed.assert_called_once_with(91)
            identity.side_effect = None
            with self.assertRaisesRegex(SessionChanged, 'closed'):
                observer.snapshot(set())
            self.assertEqual(opened.call_count, 1)

    def test_world_change_closes_session_and_date_change_does_not_reuse_sample(self):
        observer = self.observation()
        with patch('iag.stellaris.execution.native_process.check_process'), \
                patch.object(Path, 'read_text', return_value='1000-9000 r-xp 00000000 00:00 0 /game/stellaris\n'), \
                patch('os.open', return_value=91), patch('os.close') as closed, \
                patch('os.pread', create=True, side_effect=[struct.pack('<Q', 0x2000),
                    struct.pack('<I', 42), struct.pack('<Q', 0x2000), struct.pack('<I', 43)]):
            with self.assertRaisesRegex(OSError, 'GameDate advanced'):
                observer.snapshot(set())
            closed.assert_called_once_with(91)
        with patch('iag.stellaris.execution.native_process.check_process'), \
                patch.object(Path, 'read_text', return_value='1000-9000 r-xp 00000000 00:00 0 /game/stellaris\n'), \
                patch('os.open', return_value=92), patch('os.close') as closed, \
                patch('os.pread', create=True, return_value=struct.pack('<Q', 0x3000)):
            with self.assertRaisesRegex(SessionChanged, 'Loaded world changed'):
                observer.snapshot(set())
            closed.assert_called_once_with(92)

    def test_process_comm_spaces_do_not_shift_start_identity(self):
        stat = '123 (a game (name)) ' + ' '.join(['S'] + ['0'] * 18 + ['456'])
        with patch.object(Path, 'read_text', return_value=stat), \
                patch.object(Path, 'resolve', return_value=Path('/game/stellaris')):
            check_process(dict(pid=123, start_ticks='456', executable=str(Path('/game/stellaris'))))
            with self.assertRaises(SessionChanged):
                check_process(dict(pid=123, start_ticks='457', executable=str(Path('/game/stellaris'))))


if __name__ == '__main__':
    unittest.main()
