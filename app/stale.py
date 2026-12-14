"""Keep the last answer to a slow question, so asking again is instant."""
import logging
import threading
import time

log = logging.getLogger("btrfs-ui")


class StaleCache:
    """Remembers the last answer for each key.

    Asked again, it hands back what it has straight away. If that answer is older than
    `fresh` seconds, a new one is worked out in the background, so the next ask is current.
    Only the very first ask for a key (or one after `keep` seconds of silence) has to wait.
    A refresh that fails throws the old answer away, so the next ask shows the real error
    instead of an out-of-date answer that looks healthy.
    """

    def __init__(self, fresh=15.0, keep=1800.0, clock=time.monotonic):
        self.fresh = fresh
        self.keep = keep
        self._clock = clock
        self._items = {}        # key -> (when, answer)
        self._busy = set()      # keys being refreshed right now
        self._lock = threading.Lock()

    def get(self, key, compute):
        """(answer, out_of_date). `compute` is called with no arguments."""
        with self._lock:
            hit = self._items.get(key)
            age = self._clock() - hit[0] if hit else None
            if hit and age <= self.fresh:
                return hit[1], False
            if hit and age <= self.keep:
                if key not in self._busy:
                    self._busy.add(key)
                    threading.Thread(target=self._refresh, args=(key, compute), daemon=True).start()
                return hit[1], True
        answer = compute()      # nothing usable yet: this ask waits for it
        with self._lock:
            self._items[key] = (self._clock(), answer)
        return answer, False

    def _refresh(self, key, compute):
        try:
            answer = compute()
        except Exception as e:  # noqa: BLE001 - whatever went wrong, do not keep the old answer
            log.warning("refreshing %s failed: %s", key, e)
            with self._lock:
                self._items.pop(key, None)
                self._busy.discard(key)
            return
        with self._lock:
            self._items[key] = (self._clock(), answer)
            self._busy.discard(key)
