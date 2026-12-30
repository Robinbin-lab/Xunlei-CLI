"""Strict validation and metadata inspection for magnet and ed2k links."""

from __future__ import annotations

import base64
import re
import unicodedata
from urllib.parse import unquote
from typing import Union

_MAX_LINK_LENGTH = 4096
_MAX_TOTAL_SIZE = (1 << 63) - 1


class NotBound(Exception):
    """The native guard proved the link never reached the form."""

_HEX40_RE = re.compile(r"[0-9a-fA-F]{40}")
_BASE32_32_RE = re.compile(r"[A-Za-z2-7]{32}")
_HEX32_RE = re.compile(r"[0-9a-fA-F]{32}")
_POS_INT_RE = re.compile(r"[1-9][0-9]*")
_BAD_PCT_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")

_FORBIDDEN_NAME_CHARS = frozenset('<>:"/\\|?*')
_FORBIDDEN_UNICODE_CATS = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
_WINDOWS_RESERVED = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def _parse_positive_size(raw: str) -> int:
    if not _POS_INT_RE.fullmatch(raw):
        raise ValueError("invalid size")
    size = int(raw)
    if size > _MAX_TOTAL_SIZE:
        raise ValueError("size exceeds maximum")
    return size


def _decode_percent_utf8(raw: str) -> str:
    if _BAD_PCT_RE.search(raw):
        raise ValueError("invalid percent-encoding")
    try:
        return unquote(raw, errors='strict')
    except UnicodeDecodeError:
        raise ValueError("invalid utf-8 name") from None


def _validate_safe_name(raw: str) -> None:
    name = _decode_percent_utf8(raw)
    if not name or name != name.strip() or len(name.encode()) > 255 or "%" in name:
        raise ValueError("unsafe filename")
    if set(name) <= {"."} or name.endswith("."):
        raise ValueError("unsafe filename")
    if any(
        ch in _FORBIDDEN_NAME_CHARS
        or ord(ch) < 0x20
        or ord(ch) == 0x7F
        or unicodedata.category(ch) in _FORBIDDEN_UNICODE_CATS
        for ch in name
    ):
        raise ValueError("unsafe filename")
    stem = name.split(".", 1)[0].rstrip().upper()
    if stem in _WINDOWS_RESERVED:
        raise ValueError("unsafe filename")


def _inspect_magnet(link: str, reserve_bytes) -> dict[str, Union[str, int]]:
    query = link[len("magnet:?") :]
    if not query:
        raise ValueError("missing magnet parameters")
    params: dict[str, str] = {}
    for part in query.split("&"):
        key, sep, value = part.partition("=")
        if not sep or key not in {"xt", "xl", "dn"} or key in params:
            raise ValueError("invalid magnet parameter")
        params[key] = value
    if "xt" not in params or ('xl' in params) == (reserve_bytes is not None):
        raise ValueError("missing required magnet parameter")

    xt = params["xt"]
    if not xt.startswith("urn:btih:"):
        raise ValueError("unsupported magnet urn")
    digest = xt[len("urn:btih:") :]
    if _HEX40_RE.fullmatch(digest):
        identity = digest.lower()
    elif _BASE32_32_RE.fullmatch(digest):
        identity = base64.b32decode(digest.upper()).hex()
    else:
        raise ValueError("invalid btih digest")

    total_size = _parse_positive_size(params['xl']) if reserve_bytes is None else reserve_bytes
    if "dn" in params:
        _validate_safe_name(params["dn"])
    return {"kind": "magnet", "identity": identity, "total_size": total_size}


def _inspect_ed2k(link: str) -> dict[str, Union[str, int]]:
    parts = link[len("ed2k://") :].split("|")
    if len(parts) not in (6, 7) or parts[:2] != ["", "file"] or parts[-1] != "/":
        raise ValueError("invalid ed2k link")
    # Permit only the standard optional AICH root. Keep the original URI intact;
    # this is syntax validation, not verification of the downloaded data.
    if len(parts) == 7 and not (parts[5].startswith('h=') and _BASE32_32_RE.fullmatch(parts[5][2:])):
        raise ValueError('invalid ed2k extension')
    raw_name, raw_size, raw_hash = parts[2:5]
    _validate_safe_name(raw_name)
    total_size = _parse_positive_size(raw_size)
    if not _HEX32_RE.fullmatch(raw_hash):
        raise ValueError("invalid ed2k hash")
    return {"kind": "ed2k", "identity": f"ed2k:{raw_hash.lower()}", "total_size": total_size}


def inspect(link: str, reserve_bytes=None) -> dict[str, Union[str, int]]:
    """Validate a strict magnet or ed2k link and return kind, identity, and total_size."""
    if not isinstance(link, str) or not link or len(link) > _MAX_LINK_LENGTH:
        raise ValueError("invalid link")
    if not link.isascii() or "#" in link or any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in link):
        raise ValueError("invalid link characters")
    if reserve_bytes is not None and (type(reserve_bytes) is not int or not 0 < reserve_bytes <= _MAX_TOTAL_SIZE):
        raise ValueError('invalid byte reservation')
    if link.startswith("magnet:?"):
        return _inspect_magnet(link, reserve_bytes)
    if link.startswith("ed2k://") and reserve_bytes is None:
        return _inspect_ed2k(link)
    raise ValueError("unsupported link scheme")
