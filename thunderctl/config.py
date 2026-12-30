"""State directory initialization and private configuration loading."""
from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

from .storage import paths_overlap, pin_root, volume

DEFAULT_STATE = Path.home() / "Library/Application Support/thunderctl-public"
DEFAULT_PORT = 18767
CONFIG_FILENAME = "config.json"
SCHEMA_VERSION = 1


class ConfigError(ValueError):
    """Raised when configuration or state directory validation fails."""


def _normalize_state(state: Path | str) -> Path:
    if not isinstance(state, (str, os.PathLike)):
        raise ConfigError("state path must be a path string or Path")
    return Path(state).expanduser()


def _validate_port(port: int) -> int:
    if type(port) is not int or not (1 <= port <= 65535):
        raise ConfigError("port must be an integer between 1 and 65535")
    return port


def _validate_roots(roots: object) -> list[dict[str, str]]:
    if not isinstance(roots, list) or not roots:
        raise ConfigError("config roots must be a nonempty list")
    validated: list[dict[str, str]] = []
    for entry in roots:
        if not isinstance(entry, dict) or set(entry) != {'path', 'volume_uuid', 'mount_path'}:
            raise ConfigError("each pinned root must be a dictionary")
        path = entry.get("path")
        volume_uuid = entry.get("volume_uuid")
        mount_path = entry.get("mount_path")
        if (
            not isinstance(path, str)
            or not Path(path).is_absolute() or '..' in Path(path).parts
            or not isinstance(volume_uuid, str)
            or not volume_uuid
            or not isinstance(mount_path, str)
            or not Path(mount_path).is_absolute()
        ):
            raise ConfigError("pinned root is missing required fields")
        if any(paths_overlap(path, old['path']) for old in validated):
            raise ConfigError('download roots must not overlap')
        validated.append(
            {
                "path": path,
                "volume_uuid": volume_uuid,
                "mount_path": mount_path,
            }
        )
    return validated


def _check_separation(state: Path, roots: list) -> None:
    a = state.resolve()
    for entry in roots:
        b = Path(entry["path"]).resolve()
        if paths_overlap(a, b):
            raise ConfigError("state and download roots must not overlap")


def _write_private_json(target: Path, payload: dict, *, replace=False) -> None:
    encoded = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    tmp_path = target.parent / f".{target.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp"
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        if replace:
            os.replace(tmp_path, target)
            return
        # A concurrent initializer must never replace the winning token.
        os.link(tmp_path, target)
    finally:
        tmp_path.unlink(missing_ok=True)


def update(state: Path, *, port=None, add_root=None, remove_root=None, rotate_token=False) -> None:
    """Change one setting while holding the service lock; never silently re-pin a root."""
    if sum([port is not None, add_root is not None, remove_root is not None, rotate_token]) != 1:
        raise ConfigError('choose exactly one setting')
    data = load(state)
    if port is not None:
        data['port'] = _validate_port(port)
    elif add_root is not None:
        data['roots'].append(pin_root(add_root, probe=volume))
    elif remove_root is not None:
        from .queue import uses_root
        path = str(Path(remove_root))
        if not any(r['path'] == path for r in data['roots']):
            raise ConfigError('root_not_found')
        if len(data['roots']) == 1:
            raise ConfigError('last_root')
        if uses_root(state, path):
            raise ConfigError('root_in_use')
        data['roots'] = [r for r in data['roots'] if r['path'] != path]
    else:
        data['token'] = secrets.token_urlsafe(32)
    data['schema_version'] = SCHEMA_VERSION
    _check_separation(state, _validate_roots(data['roots']))
    _write_private_json(_normalize_state(state) / CONFIG_FILENAME, data, replace=True)


def initialize(state: Path, root: str, port: int = DEFAULT_PORT, *, probe=volume) -> None:
    """Initialize a fresh private state directory and config.json."""
    state_path = _normalize_state(state)
    valid_port = _validate_port(port)

    if state_path.is_symlink():
        raise ConfigError("state directory must not be a symlink")
    if state_path.exists() and not state_path.is_dir():
        raise ConfigError("state path exists and is not a directory")
    config_path = state_path / CONFIG_FILENAME
    if config_path.exists() or config_path.is_symlink():
        raise ConfigError("config already exists; refusing to overwrite")
    if state_path.exists() and any(state_path.iterdir()):
        raise ConfigError("state directory is not empty; refusing existing or legacy state")

    pinned = pin_root(root, probe=probe)
    _check_separation(state_path, [pinned])
    payload = {
        "schema_version": SCHEMA_VERSION,
        "roots": [pinned],
        "port": valid_port,
        "token": secrets.token_urlsafe(32),
    }

    state_path.mkdir(parents=True, exist_ok=True)
    os.chmod(state_path, 0o700)
    _write_private_json(config_path, payload)


def load(state: Path, *, snapshot=False) -> dict:
    """Load and validate an initialized state directory's config.json."""
    state_path = _normalize_state(state)
    if state_path.is_symlink() or not state_path.is_dir():
        raise ConfigError("initialized state directory does not exist")
    if not snapshot and os.path.lexists(state_path / 'manifest.json'):
        raise ConfigError('a backup is not a working state directory')

    config_path = state_path / CONFIG_FILENAME
    if config_path.is_symlink() or not config_path.is_file():
        raise ConfigError("missing config.json in state directory")

    for item in (state_path, config_path):
        st = item.stat()
        if st.st_uid != os.getuid() or st.st_mode & 0o077 or (item == config_path and st.st_nlink != 1):
            raise ConfigError("state and config must be private to the current user")
    try:
        raw = config_path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConfigError("invalid config.json") from exc

    if not isinstance(data, dict):
        raise ConfigError("config.json must contain a JSON object")
    if type(data.get('schema_version')) is not int or data.get("schema_version") != SCHEMA_VERSION:
        raise ConfigError("unsupported or legacy config schema_version")
    if set(data.keys()) != {"schema_version", "roots", "port", "token"}:
        raise ConfigError("unexpected fields in config.json")

    roots = _validate_roots(data.get("roots"))
    _check_separation(state_path, roots)
    port = _validate_port(data.get("port"))
    token = data.get("token")
    if not isinstance(token, str) or not token:
        raise ConfigError("config token must be a nonempty string")

    return {
        "roots": roots,
        "port": port,
        "token": token,
    }
