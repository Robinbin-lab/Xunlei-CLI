"""Read-only BitTorrent v1 metadata and path validation."""
import hashlib
import re
import unicodedata


class MetadataError(ValueError):
    pass


def decode(data):
    pos = 0
    info_span = None

    def parse(depth=0):
        nonlocal pos, info_span
        if depth > 64:
            raise MetadataError('bencode nesting exceeds parser limit (64)')
        start = pos
        marker = data[pos:pos + 1]
        if marker == b'i':
            end = data.find(b'e', pos + 1)
            token = data[pos + 1:end] if end >= 0 else b''
            if not re.fullmatch(rb'0|-?[1-9][0-9]{0,18}', token):
                raise MetadataError('invalid bencode integer')
            pos = end + 1
            return int(token)
        if marker in (b'l', b'd'):
            pos += 1
            out = [] if marker == b'l' else {}
            while data[pos:pos + 1] != b'e':
                if pos >= len(data):
                    raise MetadataError('unterminated bencode container')
                if marker == b'l':
                    out.append(parse(depth + 1))
                else:
                    key = parse(depth + 1)
                    if not isinstance(key, bytes) or key in out:
                        raise MetadataError('dictionary key must be unique bytes')
                    begin = pos
                    out[key] = parse(depth + 1)
                    if depth == 0 and key == b'info':
                        info_span = (begin, pos)
            pos += 1
            return out
        end = data.find(b':', pos)
        token = data[pos:end] if end >= 0 else b''
        if not re.fullmatch(rb'0|[1-9][0-9]{0,8}', token):
            raise MetadataError('invalid bencode string length')
        length = int(token)
        pos = end + 1
        if length > len(data) - pos:
            raise MetadataError('truncated bencode string')
        value = data[pos:pos + length]
        pos += length
        return value

    obj = parse()
    if pos != len(data) or not isinstance(obj, dict) or info_span is None:
        raise MetadataError('expected one torrent dictionary with info')
    return obj, data[slice(*info_span)]


def text_field(raw):
    if not isinstance(raw, bytes):
        raise MetadataError('torrent name/path component must be bytes')
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return None


def safe_component(value):
    return value is not None and bool(value) and value not in ('.', '..') and not any(c in value for c in ('/', '\\', '\0', ':'))


def inspect(data):
    if not isinstance(data, bytes) or not 0 < len(data) <= 1048576:
        raise MetadataError("expected 1..1048576 bytes")
    obj, info_bytes = decode(data)
    info = obj[b'info']
    if not isinstance(info, dict):
        raise MetadataError('info must be a dictionary')
    if b'meta version' in info:
        raise MetadataError('v2/hybrid torrents are not supported by this version')
    name_raw = info.get(b'name')
    name = text_field(name_raw)
    if not safe_component(name) or info.get(b'name.utf-8', name_raw) != name_raw:
        raise MetadataError('unsafe or ambiguous name')
    multi = b'files' in info
    if multi and b'length' in info:
        raise MetadataError('ambiguous single-file/multi-file torrent')
    entries = info[b'files'] if multi else [{**info, b'path': [name_raw]}]
    if not isinstance(entries, list) or not entries:
        raise MetadataError('expected nonempty file list')
    seen = set()
    total = 0
    for entry in entries:
        if not isinstance(entry, dict):
            raise MetadataError('invalid file entry')
        size = entry.get(b'length')
        parts_raw = entry.get(b'path.utf-8', entry.get(b'path')) if multi else [name_raw]
        if type(size) is not int or size < 0 or not isinstance(parts_raw, list) or not parts_raw:
            raise MetadataError('invalid file length or path')
        parts = [text_field(p) for p in parts_raw]
        attributes = entry.get(b'attr', b'')
        padding = (isinstance(attributes, bytes) and b'p' in attributes) or any(
            b'_____padding_file_' in p or p == b'.pad' for p in parts_raw)
        if (padding or attributes or b'symlink path' in entry or not all(map(safe_component, parts))
                or (multi and entry.get(b'path') != parts_raw)):
            raise MetadataError('unsafe or ambiguous file')
        key = tuple(unicodedata.normalize('NFC', p).casefold() for p in parts)
        if key in seen:
            raise MetadataError('duplicate path')
        seen.add(key)
        total += size
    ordered = sorted(seen)
    if any(child[:len(parent)] == parent for parent, child in zip(ordered, ordered[1:])):
        raise MetadataError('file conflicts with directory')
    piece_length = info.get(b'piece length')
    pieces = info.get(b'pieces')
    if type(piece_length) is not int or piece_length <= 0 or not isinstance(pieces, bytes):
        raise MetadataError('expected v1 piece length and hashes')
    count = (total + piece_length - 1) // piece_length
    if len(pieces) != count * 20:
        raise MetadataError('piece hash count does not match total file length')
    if not total or total >= 2**63:
        raise MetadataError('invalid total size')
    return {'btih': hashlib.sha1(info_bytes).hexdigest(), 'total_size': total}
