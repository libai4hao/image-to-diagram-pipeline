"""Configuration resolution with an explicit, documented precedence chain.

Priority (high to low): explicit overrides > CLI flags > ``IMG2DIAGRAM_*`` env >
``OPENAI_*`` env > config file > built-in defaults. The config file never stores
a raw key: ``api_key_env`` names an environment variable to read instead, so a
committed file cannot leak a secret.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_FIELDS = ("base_url", "api_key", "model", "timeout", "verify_tls")


def _toml_loader():
    """Return a TOML parser: stdlib on 3.11+, ``tomli`` on 3.10."""
    try:
        import tomllib
    except ModuleNotFoundError:  # Python 3.10
        import tomli as tomllib
    return tomllib


def load_config_file(path: str | Path) -> dict[str, Any]:
    """Read a TOML (``tomllib``/``tomli``) or JSON config file."""
    file_path = Path(path)
    text = file_path.read_text(encoding="utf-8")
    data = json.loads(text) if file_path.suffix.lower() == ".json" else _toml_loader().loads(text)
    if not isinstance(data, dict):
        raise TypeError("config file must contain a table/object")
    return data


def _from_file(data: Mapping[str, Any], env: Mapping[str, str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for field in ("base_url", "model", "timeout", "verify_tls"):
        if field in data:
            out[field] = data[field]
    if "api_key_env" in data:
        name = data["api_key_env"]
        if env.get(name):
            out["api_key"] = env[name]
    return out


def _from_env(env: Mapping[str, str], prefix: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    mapping = {
        "base_url": f"{prefix}_BASE_URL",
        "api_key": f"{prefix}_API_KEY",
        "model": f"{prefix}_MODEL",
        "timeout": f"{prefix}_TIMEOUT",
        "verify_tls": f"{prefix}_VERIFY_TLS",
    }
    for field, name in mapping.items():
        if prefix == "OPENAI" and field in {"timeout", "verify_tls"}:
            continue
        if env.get(name):
            out[field] = env[name]
    return out


def _coerce(values: dict[str, Any]) -> dict[str, Any]:
    out = dict(values)
    if "timeout" in out:
        out["timeout"] = float(out["timeout"])
    if "verify_tls" in out:
        raw = out["verify_tls"]
        out["verify_tls"] = raw if isinstance(raw, bool) else str(raw).lower() not in {"0", "false", "no"}
    return out


def resolve(
    *,
    overrides: Mapping[str, Any] | None = None,
    cli: Mapping[str, Any] | None = None,
    env: Mapping[str, str] | None = None,
    file: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Return (config kwargs, provenance) honouring the precedence chain."""
    env = os.environ if env is None else env
    layers = [
        ("default", {}),
        ("file", _from_file(file or {}, env)),
        ("env:OPENAI", _from_env(env, "OPENAI")),
        ("env:IMG2DIAGRAM", _from_env(env, "IMG2DIAGRAM")),
        ("cli", {k: v for k, v in (cli or {}).items() if v is not None}),
        ("explicit", {k: v for k, v in (overrides or {}).items() if v is not None}),
    ]
    merged: dict[str, Any] = {}
    provenance: dict[str, str] = {}
    for label, layer in layers:
        for field in _FIELDS:
            if field in layer:
                merged[field] = layer[field]
                provenance[field] = label
    return _coerce(merged), provenance


def masked(provenance: Mapping[str, str], values: Mapping[str, Any]) -> dict[str, str]:
    """Human-readable provenance for ``--show-config``; secrets are masked."""
    out: dict[str, str] = {}
    for field in _FIELDS:
        source = provenance.get(field, "default")
        if field == "api_key":
            # ``values`` always carries every field, so ask for the value itself: a
            # missing key must read as "unset", not as a masked secret.
            out[field] = f"{source} (masked)" if values.get(field) else "default (unset)"
        else:
            out[field] = f"{source} = {values.get(field)!r}"
    return out
