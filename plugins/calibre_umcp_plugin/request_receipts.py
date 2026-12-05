"""Durable admission before Qt dispatch; unresolved admissions are never replayed."""
import hashlib
import json
import sqlite3
import threading
import os
from pathlib import Path
from contextlib import contextmanager


class RequestReceipts:
    def __init__(self, path=None):
        self.lock = threading.RLock()
        self.path = str(path) if path else None
        self.memory = {}
        if self.path:
            target = Path(self.path)
            target.parent.mkdir(parents=True, exist_ok=True)
            flags = os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
            fd = os.open(target, flags, 0o600)
            try:
                info = os.fstat(fd)
                if info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode & 0o077:
                    raise PermissionError('Unsafe request receipt file')
            finally:
                os.close(fd)
            with self.connection() as db:
                db.execute('CREATE TABLE IF NOT EXISTS requests (key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, response TEXT)')

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=0.2)
        try:
            with db:
                yield db
        finally:
            db.close()

    def claim(self, key, method, params):
        fingerprint = hashlib.sha256(json.dumps([method, params], sort_keys=True,
                                               separators=(',', ':')).encode()).hexdigest()
        with self.lock:
            if self.path:
                with self.connection() as db:
                    row = db.execute('SELECT fingerprint, response FROM requests WHERE key=?', (key,)).fetchone()
                    if row is None:
                        db.execute('INSERT INTO requests VALUES (?, ?, NULL)', (key, fingerprint))
            else:
                row = self.memory.get(key)
                if row is None:
                    self.memory[key] = (fingerprint, None)
            if row is None:
                return True, None
            if row[0] != fingerprint:
                raise ValueError('REQUEST_ID_CONFLICT')
            return False, json.loads(row[1]) if row[1] is not None else None

    def finish(self, key, response):
        with self.lock:
            value = json.dumps(response)
            if self.path:
                with self.connection() as db:
                    db.execute('UPDATE requests SET response=? WHERE key=?', (value, key))
            else:
                fingerprint, _ = self.memory[key]
                self.memory[key] = (fingerprint, value)
