import json
import unittest
from unittest.mock import Mock

from iag.stellaris.execution.native_runtime import NativeRuntimeClient, NativeRuntimeError, NATIVE_RUNTIME_BUILD_ID


class NativeReconciliationTests(unittest.TestCase):
    def test_lost_original_reply_reads_recorded_result_without_a_second_native_request(self):
        client=NativeRuntimeClient('/unused')
        original=f'IAG1\toriginal\tvalidate_recovered_command\tconfirmed\t{NATIVE_RUNTIME_BUILD_ID}\t0\t{{}}\tnative_valid\n'
        def exchange(wire):
            fields=wire.decode().strip().split('\t')
            if fields[2]=='validate_recovered_command':
                raise NativeRuntimeError('transport reply lost')
            self.assertEqual(fields[2],'inspect_request_result')
            self.assertEqual(fields[4],'original')
            payload=dict(cached_response_hex=original.encode().hex(),lifecycle=dict(known=True,
                request_id='original',action='validate_recovered_command',generation=4,
                state='response_written',response_ready_ns=9))
            return f'IAG1\t{fields[1]}\tinspect_request_result\tconfirmed\t{NATIVE_RUNTIME_BUILD_ID}\t0\t{json.dumps(payload)}\tlane_telemetry'
        client._exchange=Mock(side_effect=exchange)
        result=client._request(request_id='original',action='validate_recovered_command',country_id=0,target_fields=('some_command',))
        self.assertEqual(result.detail,'native_valid')
        self.assertEqual(client._exchange.call_count,2)
        self.assertEqual(client.request_diagnostics[0]['classification'],'returned_response_lost')
        self.assertFalse(client.request_diagnostics[0]['replayed'])

    def test_active_native_call_is_preserved_not_replayed_or_claimed_complete(self):
        client=NativeRuntimeClient('/unused')
        def exchange(wire):
            fields=wire.decode().strip().split('\t')
            if fields[2]=='validate_recovered_command':
                raise NativeRuntimeError('transport reply lost')
            payload=dict(cached_response_hex='',lifecycle=dict(known=True,request_id='original',
                action='validate_recovered_command',generation=4,state='in_native_call',native_enter_ns=8))
            return f'IAG1\t{fields[1]}\tinspect_request_result\tconfirmed\t{NATIVE_RUNTIME_BUILD_ID}\t0\t{json.dumps(payload)}\tlane_telemetry'
        client._exchange=Mock(side_effect=exchange)
        with self.assertRaisesRegex(NativeRuntimeError,'transport reply lost'):
            client._request(request_id='original',action='validate_recovered_command',country_id=0,target_fields=('some_command',))
        self.assertEqual(client._exchange.call_count,2)
        self.assertEqual(client.request_diagnostics[0]['classification'],'in_native_call')
        self.assertEqual(client.request_diagnostics[0]['command_name'],'some_command')

    def test_unknown_or_conflicting_cached_identity_cannot_complete_original(self):
        for lifecycle in (dict(known=False),dict(known=True,request_id='another',action='validate_recovered_command',
                                                generation=4,state='response_written',response_ready_ns=9)):
            with self.subTest(lifecycle=lifecycle):
                client=NativeRuntimeClient('/unused')
                def exchange(wire):
                    fields=wire.decode().strip().split('\t')
                    payload=dict(cached_response_hex=b'not a response\n'.hex(),lifecycle=lifecycle)
                    return f'IAG1\t{fields[1]}\tinspect_request_result\tconfirmed\t{NATIVE_RUNTIME_BUILD_ID}\t0\t{json.dumps(payload)}\tlane_telemetry'
                client._exchange=Mock(side_effect=exchange)
                self.assertIsNone(client.reconcile_request(request_id='original',action='validate_recovered_command',country_id=0))
                self.assertIn('inspection_error',client.request_diagnostics[0])
