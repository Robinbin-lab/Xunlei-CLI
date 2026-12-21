from __future__ import annotations

import json
from typing import Any


def _nonneg(value: Any) -> int | None:
    if type(value) is str and 0 < len(value) <= 19 and value.isascii() and value.isdecimal():
        value = int(value)
    return value if type(value) is int and 0 <= value < 2**63 else None


def reported_complete(state, finish_time):
    """Persisted client report only, not verification of file contents."""
    return type(state) is int and state == 3 and (_nonneg(finish_time) or 0) > 0


def completed_size(
    state: Any, finish_time: Any, selection: Any, bt_task_info: Any
) -> int | None:
    """Return total selected bytes for a verified complete BT task, else None."""
    try:
        if not reported_complete(state, finish_time):
            return None
        if type(selection) is not list or not selection:
            return None
        if any(type(i) is not int or i < 0 for i in selection):
            return None
        sel_set = set(selection)
        if len(sel_set) != len(selection) or type(bt_task_info) is not str:
            return None
        info = json.loads(bt_task_info)
        subtasks = info.get("subtask") if type(info) is dict else None
        if type(subtasks) is not list:
            return None
        seen: set[int] = set()
        picked: set[int] = set()
        total = 0
        for item in subtasks:
            if type(item) is not dict:
                return None
            idx, sel = item.get("index"), item.get("is_select")
            if type(idx) is not int or idx < 0 or idx in seen:
                return None
            if type(sel) is not int or sel not in (0, 1):
                return None
            seen.add(idx)
            if sel == 0:
                continue
            if type(item.get("state")) is not int or item["state"] != 3:
                return None
            fs = _nonneg(item.get("file_size"))
            ds = _nonneg(item.get("download_size"))
            cs = _nonneg(item.get("checked_size"))
            if fs is None or fs != ds or fs != cs:
                return None
            picked.add(idx)
            total += fs
        return total if picked == sel_set else None
    except Exception:
        return None
