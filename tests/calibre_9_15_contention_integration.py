"""Disposable native-cache contention and Auto Add checks; never opens live libraries."""
import os
import sys
import tempfile
import threading
import queue
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'plugins'))
from calibre.db.legacy import LibraryDatabase
from calibre.ebooks.metadata.book.base import Metadata
from calibre.srv.library_broker import GuiLibraryBroker
from calibre.db.backup import MetadataBackup
from calibre.utils.filenames import is_case_sensitive
from calibre_umcp_plugin.bridge import CalibreRpcBridge

def require(ok, detail):
    if not ok:
        raise RuntimeError(str(detail))


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    source = LibraryDatabase(str(root / 'source'), is_second_db=True)
    destination = LibraryDatabase(str(root / 'destination'), is_second_db=True)
    destination.close()
    broker = GuiLibraryBroker(source)
    bridge = CalibreRpcBridge(SimpleNamespace(current_db=source, library_broker=broker))
    api = source.new_api
    ids = []
    epub = Path(os.environ['CALIBRE_RUNTIME_ROOT']) / 'resources/quick_start/eng.epub'
    for n in range(12):
        bid = api.create_book_entry(Metadata('Overlap %s' % n, ['Fixture']), add_duplicates=True)
        api.add_format(bid, 'EPUB', str(epub), run_hooks=False)
        ids.append(bid)
    author_id = next(iter(api.all_field_ids('authors')))
    stop = threading.Event()
    errors = []
    counts = {'annotations': 0, 'notes': 0, 'backup': 0}
    original_write_backup = api.write_backup
    def observed_write_backup(*args):
        counts['backup'] += 1
        return original_write_backup(*args)
    api.write_backup = observed_write_backup
    def writer():
        try:
            while not stop.is_set():
                for bid in ids:
                    api.set_annotations_for_book(bid, 'EPUB', [({'type': 'bookmark', 'title': 'Overlap', 'timestamp': '2026-12-05T00:00:00Z', 'pos': 'epubcfi(/2/2)'}, time.time())])
                    counts['annotations'] += 1
                api.set_notes_for('authors', author_id, '<p>Concurrent note</p>', searchable_text='Concurrent note')
                counts['notes'] += 1
        except Exception as exc:
            errors.append(repr(exc))
    api.mark_as_dirty(set(ids))
    backup = MetadataBackup(api)
    backup.interval = 0.002
    backup.scheduling_interval = 0.001
    backup.start()
    thread = threading.Thread(target=writer)
    thread.start()
    deadline = time.monotonic() + 5
    while (not counts['notes'] or not counts['backup']) and not errors and time.monotonic() < deadline:
        time.sleep(0.01)
    try:
        result = bridge._copy_library_worker(str(root / 'source'), str(root / 'destination'), tuple(ids), 'add', {}, abort=threading.Event(), log=print, notifications=queue.Queue())
        require(result['ok'], result)
        require(len(result['copied']) == 12, result)
        require(not errors, errors)
        require(counts['annotations'] > 0 and counts['notes'] > 0 and counts['backup'] > 0, counts)
        # Broker cache is still live; a worker must not close it or the source.
        target = broker.get_library(str(root / 'destination'))
        require(target.new_api.has_id(result['copied'][0]['destination_book_id']), 'Destination closed')
        require(api.has_id(ids[0]), 'Source closed')
        # Hold the same source cache lock as annotation/backup writes. A copy
        # blocks then completes after release, instead of a second APSW handle.
        started = threading.Event()
        released = threading.Event()
        def hold():
            with api.write_lock:
                started.set()
                released.wait(2)
        holder = threading.Thread(target=hold)
        holder.start()
        started.wait(2)
        outcome = []
        def copy_locked():
            outcome.append(bridge._copy_library_worker(str(root / 'source'), str(root / 'destination'), (ids[0],), 'skip', {}, abort=threading.Event(), log=print, notifications=queue.Queue()))
        copier = threading.Thread(target=copy_locked)
        copier.start()
        time.sleep(0.05)
        require(copier.is_alive(), 'Copy did not wait for cache lock')
        released.set()
        holder.join(2)
        copier.join(5)
        require(outcome and outcome[0]['ok'], outcome)
        # External handles can STILL contend: sharing caches is not a universal
        # SQLite BusyError remedy. Exercise real native connection transaction.
        import apsw
        external = apsw.Connection(str(root / 'source' / 'metadata.db'))
        external_busy = False
        competing = apsw.Connection(str(root / 'source' / 'metadata.db'))
        # A deliberately held write transaction makes contention deterministic.
        stop.set()
        thread.join(5)
        backup.stop()
        backup.join(5)
        external.execute('BEGIN IMMEDIATE')
        try:
            try:
                competing.execute('BEGIN IMMEDIATE')
            except apsw.BusyError:
                external_busy = True
            require(external_busy, 'Expected external-handle contention')
        finally:
            external.execute('ROLLBACK')
            competing.close()
        external_busy = False
        try:
            try:
                external.execute('BEGIN IMMEDIATE')
                external.execute('CREATE TABLE overlap_probe (n INTEGER)')
            except apsw.BusyError:
                external_busy = True
        finally:
            if not external.getautocommit():
                external.execute('ROLLBACK')
            external.close()
        print('external handle BusyError observed:', external_busy, flush=True)
        # Auto Add extension eligibility when watch root is a library: native
        # case-sensitivity probe is a .txt file, eligible with auto_add_everything.
        import calibre.gui2.auto_add as auto_add
        from calibre.gui2 import gprefs
        old = gprefs['auto_add_everything']
        gprefs['auto_add_everything'] = True
        worker = auto_add.Worker(str(root / 'source'), lambda *args: None)
        try:
            require('txt' in worker.allowed, 'Probe eligibility')
            drop = root / 'drop'
            drop.mkdir()
            is_case_sensitive(str(root / 'source'))
            require(not list(drop.iterdir()), 'Drop directory touched')
        finally:
            gprefs['auto_add_everything'] = old
        # Exercise actual move completion/trash against the source cache too.
        bid = ids[0]
        expected = result['source_snapshots'][str(bid)]
        job = bridge._record_job('move_books_to_library', {}, 'queued', 'native completion test')
        bridge._copy_context[job] = {'move': True, 'source_path': (root / 'source').resolve(),
                                     'destination_path': (root / 'destination').resolve(), 'book_ids': (bid,)}
        move_result = {'ok': True, 'copied': [result['copied'][0]], 'source_snapshots': {str(bid): expected}}
        bridge._copy_library_done(job, SimpleNamespace(killed=False, failed=False, result=move_result))
        require(bridge.job_records[job]['status'] == 'completed', bridge.job_records[job])
        require(not api.has_id(bid), 'Native source trash did not complete')
        require(target.new_api.has_id(result['copied'][0]['destination_book_id']), 'Destination lost')
        print('PASS shared-cache copy:12 books; annotation+notes+native MetadataBackup overlap; held-cache-lock recovery; Auto Add housekeeping eligibility; verified copy-before-trash', counts, flush=True)
    finally:
        stop.set()
        thread.join(5)
        backup.stop()
        backup.join(5)
        bridge.close()
        broker.close()
        source.close()
