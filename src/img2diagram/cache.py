"""Content-addressed cache of validated graph JSON (never rendered artifacts).

The key hashes the image bytes plus canonical request parameters *including an
extraction fingerprint* (system prompt, user-side instruction template and the
image-preparation limits), so editing any of them cannot hit stale results.
Only graphs that passed validation are stored, and a stored entry that no longer
validates is treated as a miss, so failures are neither cached nor sticky.
Because rendered output is not cached, layout improvements need no invalidation.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Protocol

from .fsutil import write_text_atomic

# 每条缓存记录只有几十 KB，但键里含图片哈希、模型名与提示词哈希，一台机器跑久了
# 会为每个「图 + 模型 + 提示词」组合各留一个文件且再也不会被读到。这两个上限就是
# 给长期运行的开发机兜底的，设 0 表示不限制。
DEFAULT_MAX_ENTRIES = 512
DEFAULT_TTL_SECONDS = 30 * 24 * 60 * 60


def _env_number(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except ValueError:
        return default
    return value if math.isfinite(value) and value >= 0 else default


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
    include_coordinates: bool = False,
    base_url: str | None = None,
) -> str:
    params = json.dumps(
        {
            "version": 3,
            "kind": kind,
            "title": title,
            "model": model,
            "schema_version": schema_version,
            "prompt": prompt_hash,
            "direction": direction,
            "matrix_type": matrix_type,
            "include_coordinates": include_coordinates,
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
    """Local directory store with atomic writes, a TTL and a size bound.

    Pruning happens on the write path (and is skipped entirely when neither
    limit is set), so a cache hit never pays for a directory scan.
    """

    def __init__(
        self,
        root: str | Path,
        *,
        max_entries: int | None = None,
        ttl: float | None = None,
    ) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        entries = (
            _env_number("IMG2DIAGRAM_CACHE_MAX_ENTRIES", DEFAULT_MAX_ENTRIES) if max_entries is None else max_entries
        )
        seconds = _env_number("IMG2DIAGRAM_CACHE_TTL", DEFAULT_TTL_SECONDS) if ttl is None else ttl
        # 0 表示该项不限制；负数按 0 处理，避免调用方传错值时把缓存清空。
        self.max_entries = max(0, int(entries))
        self.ttl = max(0.0, float(seconds))

    def _path(self, key: str) -> Path:
        return self.root / f"{key}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        path = self._path(key)
        if not path.is_file():
            return None
        if self.ttl > 0:
            try:
                age = time.time() - path.stat().st_mtime
            except OSError:
                return None
            if age > self.ttl:
                _unlink(path)
                return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def put(self, key: str, graph: dict[str, Any]) -> None:
        # Same atomic write as every other artifact: fsync plus the Windows
        # replace-retry that concurrent writers of one key rely on.
        write_text_atomic(self._path(key), json.dumps(graph, ensure_ascii=False))
        self.prune()

    def prune(self) -> int:
        """Drop expired entries, then the oldest until ``max_entries`` holds.

        Returns the number of files removed. Only ``*.json`` under the cache
        root is touched; in-flight ``.tmp`` files from concurrent writers stay.
        """
        if self.ttl <= 0 and self.max_entries <= 0:
            return 0
        now = time.time()
        entries: list[tuple[float, Path]] = []
        for path in self.root.glob("*.json"):
            try:
                entries.append((path.stat().st_mtime, path))
            except OSError:
                continue
        removed = 0
        if self.ttl > 0:
            survivors: list[tuple[float, Path]] = []
            for mtime, path in entries:
                if now - mtime > self.ttl:
                    removed += _unlink(path)
                else:
                    survivors.append((mtime, path))
            entries = survivors
        if self.max_entries > 0 and len(entries) > self.max_entries:
            entries.sort(key=lambda item: item[0])
            for _, path in entries[: len(entries) - self.max_entries]:
                removed += _unlink(path)
        return removed


def _unlink(path: Path) -> int:
    try:
        path.unlink()
    except OSError:
        return 0
    return 1


def default_cache_root() -> Path:
    """Per-user cache directory: ``%LOCALAPPDATA%`` on Windows, XDG elsewhere.

    ``~/.cache`` is a POSIX convention; on Windows it lands in a dot-directory
    that no cleanup tool or user looks at, so the documented location is the
    local app data folder instead.
    """
    configured = os.getenv("IMG2DIAGRAM_CACHE_DIR")
    if configured:
        return Path(configured)
    if os.name == "nt":
        base = os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
        return Path(base) / "img2diagram" / "Cache"
    xdg = os.getenv("XDG_CACHE_HOME")
    return (Path(xdg) if xdg else Path.home() / ".cache") / "img2diagram"


class _LockEntry:
    __slots__ = ("error", "lock", "users")

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.users = 0
        #: Failure of the in-flight extraction, shared with the callers that
        #: queued behind it so a burst of identical failing requests does not
        #: each pay for its own upstream attempt.
        self.error: Exception | None = None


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
            if entry.users == 0:
                # A brand-new flight: forget the previous attempt's failure so a
                # later retry is not poisoned by an idle lock entry.
                entry.error = None
            entry.users += 1
        try:
            with entry.lock:
                yield entry
        finally:
            with self._guard:
                entry.users -= 1
                self._prune_idle(self.max_entries)
