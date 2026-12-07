# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""On-demand single-DFP downloader for Microchip ATDF / EDC (.PIC) silicon parts.

When a user boots any of the 840 boards or 3,196 active Microchip chips on a
fresh machine without pre-downloading gigabytes of `.atpack` archives, this
module looks up the exact owning DFP in `dfp_index.json`, downloads just that
single `.atpack` from `packs.download.microchip.com` into `~/.mchp_packs` (or
`$PP_MCHP_PACKS`), extracts it safely with Windows extended-length path support,
and lets `atdf_cache` / `edc_cache` compile the device immediately.

Set `PP_NO_AUTO_FETCH=1` to disable network downloads (e.g. strict offline CI).
"""

from __future__ import annotations

import io
import json
import os
import ssl
import threading
import urllib.request
import zipfile
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any

HERE = Path(__file__).resolve().parent
INDEX_PATH = HERE / "dfp_index.json"
_DOWNLOAD_LOCK = threading.Lock()


def mchp_packs_root() -> Path:
    """Return `<root>` where Microchip packs live at `<root>/Microchip/<DFP>/<ver>/`."""
    override = os.environ.get("PP_MCHP_PACKS")
    if override:
        return Path(override)
    return Path.home() / ".mchp_packs"


def mchp_vendor_dir() -> Path:
    return mchp_packs_root() / "Microchip"


def device_cache_dir() -> Path:
    override = os.environ.get("PP_DEVICE_CACHE")
    if override:
        return Path(override)
    return Path.home() / ".pp" / "cache" / "devices"


def auto_fetch_enabled() -> bool:
    val = os.environ.get("PP_NO_AUTO_FETCH", "").strip().lower()
    return val not in ("1", "true", "yes", "on")


@lru_cache(maxsize=1)
def load_index() -> dict[str, Any]:
    if not INDEX_PATH.is_file():
        return {"packs": {}, "atdf_devices": {}, "edc_devices": {}}
    return json.loads(INDEX_PATH.read_text(encoding="utf-8"))


def _ssl_context() -> ssl.SSLContext:
    if os.name == "nt":
        try:
            import truststore  # type: ignore
            return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        except Exception:
            pass
    return ssl.create_default_context()


def _validate_zip_members(zf: zipfile.ZipFile, dest: Path) -> None:
    dest_resolved = dest.resolve()
    for member in zf.infolist():
        name = member.filename.replace("\\", "/")
        parts = PurePosixPath(name)
        target = (dest_resolved / Path(*parts.parts)).resolve()
        if (
            parts.is_absolute()
            or ".." in parts.parts
            or ":" in name
            or (target != dest_resolved and dest_resolved not in target.parents)
        ):
            raise ValueError(f"Refusing unsafe archive path {member.filename!r}")


def ensure_pack(pack_name: str, *, packs_root: Path | None = None) -> Path | None:
    """Ensure `<packs_root>/Microchip/<pack_name>/<version>/` is unpacked locally."""
    idx = load_index()
    meta = (idx.get("packs") or {}).get(pack_name)
    if not meta:
        return None

    root = packs_root if packs_root is not None else mchp_packs_root()
    ver = meta["version"]
    url = meta["url"]
    dest = root / "Microchip" / pack_name / ver
    marker = dest / ".pp-unpacked"
    if marker.is_file() or (dest.is_dir() and any(dest.iterdir())):
        return dest

    if not auto_fetch_enabled():
        return None

    with _DOWNLOAD_LOCK:
        if marker.is_file() or (dest.is_dir() and any(dest.iterdir())):
            return dest
        req = urllib.request.Request(url, headers={"User-Agent": "Peripheral-Pretender/1.0"})
        with urllib.request.urlopen(req, timeout=180, context=_ssl_context()) as resp:
            payload = resp.read()

        dest.mkdir(parents=True, exist_ok=True)
        extract_root = (
            Path("\\\\?\\" + str(dest.resolve())) if os.name == "nt" else dest
        )
        with zipfile.ZipFile(io.BytesIO(payload)) as zf:
            _validate_zip_members(zf, dest)
            zf.extractall(extract_root)
        marker.write_text(f"{url}\n", encoding="utf-8")
        return dest


def ensure_device_pack(device_id: str, *, kind: str = "any") -> Path | None:
    """Download the owning DFP for @device_id if missing.

    @kind: 'atdf', 'edc', or 'any'. Returns unpacked DFP directory or None.
    """
    dev_l = device_id.strip().lower()
    idx = load_index()
    pack_name: str | None = None
    if kind in ("atdf", "any"):
        pack_name = (idx.get("atdf_devices") or {}).get(dev_l)
    if pack_name is None and kind in ("edc", "any"):
        pack_name = (idx.get("edc_devices") or {}).get(dev_l)
    if not pack_name:
        return None
    return ensure_pack(pack_name)
