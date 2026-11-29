"""Atomic text writes, so an interrupted run cannot leave half a file behind.

`.canvas` / `.md` / `graph.json` are read by Obsidian and by downstream tools the
moment they land in the output directory; a truncated file is worse than a
missing one. Every artifact write therefore goes through a sibling temp file and
``os.replace`` (same directory, so the rename is atomic on every platform).
"""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

# 与 cache.py / merge.py 的原子写法保持一致：临时文件放在目标同目录，
# 才能保证 os.replace 是同一卷内的原子改名。
__all__ = ["write_text_atomic"]

# Windows 上 os.replace 会在目标文件被其他线程/进程短暂占用时抛
# PermissionError（WinError 5）。并发渲染到同一路径属于正常用法（同一个
# 请求被多个 worker 处理），短暂退避重试即可，不应当成写失败。
_REPLACE_ATTEMPTS = 6
_REPLACE_BACKOFF = 0.01


def write_text_atomic(path: str | Path, text: str, *, encoding: str = "utf-8") -> Path:
    """Write ``text`` to ``path`` atomically and return the resolved target.

    The parent directory is created when missing. On any failure the temporary
    file is removed and the previous content of ``path`` is left untouched.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=f".{target.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding) as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_with_retry(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return target


def _replace_with_retry(tmp: Path, target: Path) -> None:
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(_REPLACE_BACKOFF * (attempt + 1))
