from __future__ import annotations

import contextlib
import io
import json
import unittest
from enum import IntEnum

from thunderctl.completion import completed_size


class _DummyEnum(IntEnum):
    THREE = 3
    ONE = 1
    ZERO = 0


def _subtask(
    index: int = 0,
    is_select: object = 1,
    state: object = 3,
    file_size: object = 1024,
    download_size: object = 1024,
    checked_size: object = 1024,
) -> dict[str, object]:
    return {
        "index": index,
        "is_select": is_select,
        "state": state,
        "file_size": file_size,
        "download_size": download_size,
        "checked_size": checked_size,
    }


def _info(*items: object, extra: dict[str, object] | None = None) -> str:
    payload: dict[str, object] = {"subtask": list(items)}
    if extra:
        payload.update(extra)
    return json.dumps(payload)


class TestCompletedSize(unittest.TestCase):
    def test_valid_single_and_multi_with_unselected(self) -> None:
        raw = _info(
            _subtask(0, 1, 3, 100, 100, 100),
            {"index": 1, "is_select": 0, "state": 0, "file_size": 999},
            _subtask(2, 1, 3, "250", 250, "00250"),
            extra={"name": "bundle"},
        )
        self.assertEqual(completed_size(3, "1700000000", [2, 0], raw), 350)

    def test_valid_zero_byte_selected_and_large_64bit(self) -> None:
        self.assertEqual(
            completed_size(3, 1, [0], _info(_subtask(0, 1, 3, 0, "0", 0))),
            0,
        )
        big = 10**13
        self.assertEqual(
            completed_size(3, "01", [0], _info(_subtask(0, 1, 3, big, str(big), big))),
            big,
        )

    def test_parent_state_strict_int_three(self) -> None:
        raw = _info(_subtask())
        for bad_state in (0, 1, 2, 4, -3, None, True, False, 3.0, "3", [3], _DummyEnum.THREE):
            with self.subTest(bad_state=bad_state):
                self.assertIsNone(completed_size(bad_state, 1, [0], raw))

    def test_finish_time_adversarial(self) -> None:
        raw = _info(_subtask())
        bad_times = (
            0,
            "0",
            "000",
            -1,
            "-1",
            None,
            True,
            False,
            1.0,
            "1.0",
            "",
            " 1",
            "1 ",
            "+1",
            "1_0",
            "1e2",
            "١",
            "²",
            "9" * 5000,
            [1],
            {},
            _DummyEnum.ONE,
        )
        for bad_ft in bad_times:
            with self.subTest(bad_ft=bad_ft):
                self.assertIsNone(completed_size(3, bad_ft, [0], raw))

    def test_selection_adversarial(self) -> None:
        raw = _info(_subtask(0), _subtask(1))
        bad_selections = (
            [],
            None,
            (0,),
            {0},
            "0",
            {"0": 0},
            [0, 0],
            [1, 0, 1],
            [-1],
            [0, -1],
            [True],
            [False],
            [0, False],
            ["0"],
            [0.0],
            [[0]],
            [{}],
            [None],
            [_DummyEnum.ZERO],
        )
        for bad_sel in bad_selections:
            with self.subTest(bad_sel=bad_sel):
                self.assertIsNone(completed_size(3, 1, bad_sel, raw))

    def test_bt_task_info_json_adversarial(self) -> None:
        bad_infos = (
            None,
            123,
            b'{"subtask": []}',
            {"subtask": [_subtask()]},
            "",
            "{invalid",
            "[]",
            "null",
            "123",
            '"text"',
            "{}",
            '{"subtask": null}',
            '{"subtask": {}}',
            '{"subtask": "[]"}',
            '{"subtask": []}',
            '{"subtask": [null]}',
            '{"subtask": [1]}',
            '{"subtask": [{"index": 0, "is_select": 1, "state": 3, "file_size": NaN, "download_size": NaN, "checked_size": NaN}]}',
        )
        for bad_info in bad_infos:
            with self.subTest(bad_info=bad_info):
                self.assertIsNone(completed_size(3, 1, [0], bad_info))

    def test_subtask_index_and_is_select_adversarial(self) -> None:
        cases = (
            _info({"is_select": 1, "state": 3, "file_size": 1, "download_size": 1, "checked_size": 1}),
            _info(_subtask(index=-1)),
            _info(_subtask(index=True)),
            _info(_subtask(index=False)),
            _info(_subtask(index="0")),
            _info(_subtask(index=0.0)),
            _info(_subtask(index=0, is_select=1), _subtask(index=0, is_select=0)),
            _info(_subtask(index=0, is_select=1), _subtask(index=1, is_select=0), _subtask(index=1, is_select=0)),
            _info({"index": 0, "state": 3}),
            _info(_subtask(index=0, is_select=True)),
            _info(_subtask(index=0, is_select=False)),
            _info(_subtask(index=0, is_select=2)),
            _info(_subtask(index=0, is_select=-1)),
            _info(_subtask(index=0, is_select="1")),
            _info(_subtask(index=0, is_select=1.0)),
            _info(_subtask(index=0, is_select=1), _subtask(index=1, is_select="0")),
            _info(_subtask(index=0, is_select=1), _subtask(index=1, is_select=False)),
            _info(_subtask(index=0, is_select=1), _subtask(index=1, is_select=2)),
        )
        for raw in cases:
            with self.subTest(raw=raw):
                self.assertIsNone(completed_size(3, 1, [0], raw))

    def test_selection_mismatch_and_selected_subtask_checks(self) -> None:
        self.assertIsNone(completed_size(3, 1, [0, 1], _info(_subtask(0, 1), _subtask(1, 0))))
        self.assertIsNone(completed_size(3, 1, [0], _info(_subtask(0, 1), _subtask(1, 1))))
        self.assertIsNone(completed_size(3, 1, [0], _info(_subtask(1, 1))))

        for bad_sub_state in (0, 1, 2, 4, None, True, "3", 3.0):
            with self.subTest(bad_sub_state=bad_sub_state):
                self.assertIsNone(completed_size(3, 1, [0], _info(_subtask(state=bad_sub_state))))

        bad_sizes = (
            (10, 9, 10),
            (10, 10, 9),
            (9, 10, 10),
            (-1, -1, -1),
            ("-1", "-1", "-1"),
            (True, True, True),
            (False, False, False),
            (1.0, 1.0, 1.0),
            ("1.0", "1.0", "1.0"),
            (" 10", " 10", " 10"),
            ("+10", "+10", "+10"),
            ("1_0", "1_0", "1_0"),
            ("١٠", "١٠", "١٠"),
            ("", "", ""),
            (None, None, None),
        )
        for fs, ds, cs in bad_sizes:
            with self.subTest(fs=fs, ds=ds, cs=cs):
                self.assertIsNone(completed_size(3, 1, [0], _info(_subtask(file_size=fs, download_size=ds, checked_size=cs))))

        missing_size_item = {"index": 0, "is_select": 1, "state": 3, "file_size": 10, "download_size": 10}
        self.assertIsNone(completed_size(3, 1, [0], _info(missing_size_item)))

    def test_no_output_on_errors(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertIsNone(completed_size("bad", "9" * 5000, [0], "{bad"))
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(err.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
