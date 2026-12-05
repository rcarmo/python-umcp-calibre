import queue
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from plugins.calibre_umcp_plugin.bridge import CalibreRpcBridge, BridgeMethodError
from plugins.calibre_umcp_plugin.request_receipts import RequestReceipts


class ReceiptTests(unittest.TestCase):
    def test_disconnect_then_late_qt_callback_reuses_admission(self):
        pending = queue.Queue()
        bridge = CalibreRpcBridge(SimpleNamespace(), gui_dispatch=lambda *args: pending.put(args),
                                  dispatch_timeout=0.01)
        calls = []
        bridge.dispatch = lambda method, params: calls.append(params) or {'id': 'job:one'}
        args = {'request_id': 'copy-1', 'book_ids': [1]}
        try:
            with self.assertRaises(BridgeMethodError) as error:
                bridge.call_serialized('copy_books_to_library', args)
            self.assertEqual(error.exception.code, 'GUI_DISPATCH_PENDING')
            with self.assertRaises(BridgeMethodError) as error:
                bridge.call_serialized('copy_books_to_library', args)
            self.assertEqual(error.exception.code, 'REQUEST_OUTCOME_PENDING')
            method, params, reply = pending.get(timeout=1)
            bridge._execute_on_gui(method, params, reply)
            self.assertEqual(bridge.call_serialized(method, args), {'id': 'job:one'})
            self.assertEqual(len(calls), 1)
            with self.assertRaises(BridgeMethodError) as error:
                bridge.call_serialized(method, dict(args, book_ids=[2]))
            self.assertEqual(error.exception.code, 'REQUEST_ID_CONFLICT')
        finally:
            bridge.close()

    def test_restart_never_replays_ambiguous_admission(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'receipts.db'
            first = RequestReceipts(path)
            self.assertEqual(first.claim('one', 'copy', {'id': 1}), (True, None))
            second = RequestReceipts(path)
            self.assertEqual(second.claim('one', 'copy', {'id': 1}), (False, None))
            first.finish('one', [True, {'id': 'job:1'}])
            self.assertEqual(second.claim('one', 'copy', {'id': 1}), (False, [True, {'id': 'job:1'}]))

    def test_parallel_claims_admit_once(self):
        store = RequestReceipts()
        barrier = threading.Barrier(8)
        results = []
        def run():
            barrier.wait()
            results.append(store.claim('one', 'copy', {'id': 1})[0])
        threads = [threading.Thread(target=run) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(results), 1)

    def test_receipt_storage_failure_does_not_dispatch(self):
        bridge = CalibreRpcBridge(SimpleNamespace(), dispatch_timeout=0.01)
        bridge.request_receipts.claim = lambda *args: (_ for _ in ()).throw(OSError('disk full'))
        try:
            with self.assertRaises(BridgeMethodError) as error:
                bridge.call_serialized('move_books_to_library', {'request_id': 'one'})
            self.assertEqual(error.exception.code, 'REQUEST_RECEIPT_UNAVAILABLE')
            self.assertTrue(bridge.jobs.empty())
        finally:
            bridge.close()
