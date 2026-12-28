"""Short-lived response replay on the originating Web instance only."""
from collections import OrderedDict
from threading import Lock
from time import monotonic

from .storage_common import Conflict


class GuestReplay:
    def __init__(self):
        self.entries = OrderedDict()
        self.lock = Lock()

    def _prune(self):
        now = monotonic()
        while self.entries and next(iter(self.entries.values()))[0] <= now:
            self.entries.popitem(last=False)

    def lookup(self, key, fingerprint):
        with self.lock:
            self._prune()
            entry = self.entries.get(key)
            if not entry:
                return None
            _, _, previous, body = entry
            if fingerprint != previous:
                raise Conflict("IDEMPOTENCY_CONFLICT")
            return body

    def remember(self, key, session, fingerprint, body):
        with self.lock:
            self._prune()
            self.entries[key] = (monotonic() + 300, session, fingerprint, body)
            while len(self.entries) > 128 or sum(len(row[3]) for row in self.entries.values()) > 16 * 1024 * 1024:
                self.entries.popitem(last=False)

    def clear(self, session):
        with self.lock:
            for key in [k for k, row in self.entries.items() if row[1] == session]:
                del self.entries[key]
