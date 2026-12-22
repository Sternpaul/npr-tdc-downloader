"""The download queue: order, status and what survives a restart (no GUI code)."""
from __future__ import annotations

from . import core

FILE = "queue.json"
WAITING, ACTIVE, SAVED, FAILED, CANCELLED = "waiting", "active", "saved", "failed", "cancelled"


class JobQueue:
    def __init__(self):
        self.items, self._id = [], 0
        for d in core.load_json(FILE, []):
            try:
                if d["fmt"] in core.FORMAT_BY_KEY and d["status"] in (WAITING, FAILED):
                    self._append(str(d["url"]), d["fmt"], str(d["name"]), d["status"], str(d.get("error", "")))
            except (KeyError, TypeError):
                pass

    def _append(self, url, fmt, name, status=WAITING, error=""):
        self._id += 1
        item = {"id": str(self._id), "url": url, "fmt": fmt, "name": name, "status": status, "error": error}
        self.items.append(item)
        return item

    def save(self):
        """Unfinished downloads are kept; the running one counts as waiting."""
        core.save_json(FILE, [{**i, "status": WAITING if i["status"] == ACTIVE else i["status"]}
                              for i in self.items if i["status"] in (WAITING, ACTIVE, FAILED)])

    def with_status(self, *status):
        return [i for i in self.items if i["status"] in status]

    def add(self, url, fmt, name):
        """The new item, or None if this download is already waiting or running."""
        same = [i for i in self.items if (i["url"], i["fmt"]) == (url, fmt)]
        if any(i["status"] in (WAITING, ACTIVE) for i in same):
            return None
        self.items = [i for i in self.items if i not in same]
        item = self._append(url, fmt, name)
        self.save()
        return item

    def next(self):
        item = next(iter(self.with_status(WAITING)), None)
        if item:
            item["status"] = ACTIVE
            self.save()
        return item

    def finish(self, item, status, error=""):
        item["status"], item["error"] = status, error
        self.save()

    def remove(self, ids):
        self.items = [i for i in self.items if i["id"] not in ids or i["status"] == ACTIVE]
        self.save()

    def to_front(self, ids):
        self.items.sort(key=lambda i: 0 if i["status"] == ACTIVE else 1 if i["id"] in ids else 2)
        self.save()

    def retry(self):
        items = self.with_status(FAILED, CANCELLED)
        for i in items:
            i["status"], i["error"] = WAITING, ""
        self.save()
        return len(items)

    def cancel_waiting(self):
        for i in self.with_status(WAITING):
            i["status"] = CANCELLED
        self.save()

    def clear_finished(self):
        self.items = self.with_status(WAITING, ACTIVE)
        self.save()
