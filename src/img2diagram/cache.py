"""Content-addressed cache of validated graph JSON (never rendered artifacts).

The key hashes the image bytes plus canonical request parameters *including a
hash of the system prompt*, so upgrading the prompt cannot hit stale results.
Only graphs that passed validation are stored; failures are never cached.
Because rendered output is not cached, layout improvements need no invalidation.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Protocol


class Cache(Protocol):
    def get(self, key: str) -> dict[str, Any] | None: ...
    def put(self, key: str, graph: dict[str, Any]) -> None: ...


def cache_key(
    image_bytes: list[bytes],
    *,
    kind: str,
    title: str | None,
    model: str | None,
    prompt_hash: str,
    schema_version: str = "1.0",
    direction: str | None = None,
    matrix_type: str | None = None,
    base_url: str | None = None,
) -> str:
    params = json.dumps(
        {
            "version": 2,
            "kind": kind,
            "title": title,
            "model": model,
            "schema_version": schema_version,
            "prompt": prompt_hash,
            "direction": direction,
            "matrix_type": matrix_type,
            "base_url": base_url,
        },
        sort_keys=True,
        ensure_ascii=False,
    ).encode("utf-8")
    digest = hashlib.sha256()
    digest.update(len(image_bytes).to_bytes(8, "big"))
    for raw in image_bytes:
        digest.update(len(raw).to_bytes(8, "big"))
        digest.update(raw)
    digest.update(len(params).to_bytes(8, "big"))
    digest.update(params)
    return digest.hexdigest()


class DirCache:
    """Local directory store with atomic writes (temp file + rename)."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.root / f"{key}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        path = self._path(key)
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def put(self, key: str, graph: dict[str, Any]) -> None:
        fd, tmp = tempfile.mkstemp(dir=self.root, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(graph, handle, ensure_ascii=False)
            os.replace(tmp, self._path(key))
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)


def default_cache_root() -> Path:
    return Path(os.getenv("IMG2DIAGRAM_CACHE_DIR", Path.home() / ".cache" / "img2diagram"))


class _LockEntry:
    __slots__ = ("lock", "users")

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.users = 0


class SingleFlight:
    """Collapse concurrent work on the same cache key into one upstream call.

    The first entrant performs the work; later entrants block on the same lock
    and then re-read the cache, so a burst of identical requests pays for one
    extraction. Keys are content hashes, so the lock table is pruned when it
    grows past ``max_entries`` instead of accumulating forever.
    """

    def __init__(self, max_entries: int = 512) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be at least 1")
        self._locks: dict[str, _LockEntry] = {}
        self._guard = threading.Lock()
        self.max_entries = max_entries

    def _prune_idle(self, target: int) -> None:
        if len(self._locks) <= target:
            return
        for key, entry in list(self._locks.items()):
            if entry.users == 0:
                del self._locks[key]
                if len(self._locks) <= target:
                    return

    @contextmanager
    def key(self, key: str):
        with self._guard:
            self._prune_idle(self.max_entries - 1)
            entry = self._locks.setdefault(key, _LockEntry())
            entry.users += 1
        try:
            with entry.lock:
                yield
        finally:
            with self._guard:
                entry.users -= 1
                self._prune_idle(self.max_entries)
