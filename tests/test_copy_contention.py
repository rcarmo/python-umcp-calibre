import tempfile
import unittest
from pathlib import Path

from test_plugin_bridge import FakeGui
from plugins.calibre_umcp_plugin.bridge import CalibreRpcBridge, BridgeMethodError


class CopyContentionTests(unittest.TestCase):
    def test_copy_blocks_unrelated_bridge_write_and_import(self):
        bridge = CalibreRpcBridge(FakeGui())
        bridge._copy_context['active'] = {'book_ids': (1,)}
        try:
            for method, params in [('update_book_metadata', {'book_id': 2}),
                                   ('add_book', {'path': '/not-used.epub'})]:
                with self.assertRaises(BridgeMethodError) as exc:
                    bridge.dispatch(method, params)
                self.assertEqual(exc.exception.code, 'ACTIVE_JOB_CONFLICT')
        finally:
            bridge._copy_context.clear()
            bridge.close()

    def test_source_change_after_verification_prevents_trash(self):
        from types import SimpleNamespace
        gui = FakeGui()
        bridge = CalibreRpcBridge(gui)
        try:
            job_id = bridge._record_job('move_books_to_library', {}, 'queued', 'test')
            source_path = Path(bridge._library_path()).resolve()
            bridge._copy_context[job_id] = {'move': True, 'source_path': source_path,
                                            'destination_path': source_path / 'destination',
                                            'book_ids': (1,)}
            snapshot = {'formats': {'EPUB': 'original'}}
            bridge._copy_snapshot = lambda api, bid: {'formats': {'EPUB': 'changed'}}
            result = {'ok': True, 'copied': [{'source_book_id': 1, 'action': 'add'}],
                      'source_snapshots': {'1': snapshot}}
            bridge._copy_library_done(job_id, SimpleNamespace(killed=False, failed=False, result=result))
            self.assertEqual(bridge.job_records[job_id]['status'], 'failed')
            self.assertIn('Source changed', bridge.job_records[job_id]['error'])
            self.assertTrue(gui.current_db.new_api.has_id(1))
        finally:
            bridge.close()
