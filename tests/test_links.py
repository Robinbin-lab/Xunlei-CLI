"""Synthetic unit tests for thunderctl.links.inspect."""

from __future__ import annotations

import base64
import unittest
from urllib.parse import quote

from thunderctl.links import inspect

MAX_SIZE = (1 << 63) - 1


def _sample_btih() -> tuple[bytes, str, str]:
    raw = bytes((i * 7 + 3) % 256 for i in range(20))
    return raw, raw.hex(), base64.b32encode(raw).decode("ascii")


def _sample_ed2k_hash() -> str:
    return bytes((i * 11 + 5) % 256 for i in range(16)).hex()


def _magnet(
    btih: str | None = None,
    xl: str = "1024",
    dn: str | None = None,
    extra: list[str] | None = None,
    xl_first: bool = False,
) -> str:
    if btih is None:
        _, btih, _ = _sample_btih()
    parts = [f"xl={xl}", f"xt=urn:btih:{btih}"] if xl_first else [f"xt=urn:btih:{btih}", f"xl={xl}"]
    if dn is not None:
        parts.append(f"dn={dn}")
    if extra:
        parts.extend(extra)
    return "magnet:?" + "&".join(parts)


def _ed2k(name: str = "sample.bin", size: str = "2048", digest: str | None = None, suffix: str = "/") -> str:
    if digest is None:
        digest = _sample_ed2k_hash()
    return "ed2k://" + f"|file|{name}|{size}|{digest}|{suffix}"


class InspectLinksTests(unittest.TestCase):
    def test_valid_magnet_variants(self) -> None:
        _, hex_id, b32_id = _sample_btih()
        for btih in (hex_id, hex_id.upper(), b32_id, b32_id.lower()):
            res = inspect(_magnet(btih=btih, xl="1"))
            self.assertEqual(res, {"kind": "magnet", "identity": hex_id, "total_size": 1})

        utf8_dn = quote("\u6d4b\u8bd5 [01] (demo).mkv", safe="")
        res = inspect(_magnet(xl=str(MAX_SIZE), dn=utf8_dn, xl_first=True))
        self.assertEqual(res, {"kind": "magnet", "identity": hex_id, "total_size": MAX_SIZE})

    def test_valid_ed2k_variants(self) -> None:
        digest = _sample_ed2k_hash()
        for h in (digest, digest.upper()):
            res = inspect(_ed2k(name=quote("\u6837\u4f8b 01.iso", safe=""), size="4096", digest=h))
            self.assertEqual(res, {"kind": "ed2k", "identity": f"ed2k:{digest}", "total_size": 4096})

    def test_ed2k_optional_aich_only(self) -> None:
        root = _sample_btih()[2]
        for valid in (root, root.lower()):
            self.assertEqual(inspect(_ed2k(suffix=f'h={valid}|/')), inspect(_ed2k()))
        for suffix in ('h=|/', f'h={root}|', f'h={root[:-1]}|/', f'h={root}A|/',
                       f'h={root[1:]}0|/', f'h={root}|h={root}|/', f's={root}|/',
                       f'h={root}|sources,example.invalid|/', f'h={root}|/extra'):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                inspect(_ed2k(suffix=suffix))

    def test_length_boundary(self) -> None:
        prefix = _magnet(dn="")
        exact_4096 = prefix + "a" * (4096 - len(prefix))
        with self.assertRaises(ValueError):
            inspect(exact_4096)
        self.assertEqual(inspect(prefix + "a" * 255)["kind"], "magnet")
        with self.assertRaises(ValueError):
            inspect(exact_4096 + "a")

    def test_rejects_invalid_inputs_and_never_leaks_input(self) -> None:
        _, hex_id, _ = _sample_btih()
        ed2k_h = _sample_ed2k_hash()
        bad_cases: list[object] = [
            None,
            123,
            "",
            "http://example.com/file",
            f"magnet:xt=urn:btih:{hex_id}&xl=1",
            "magnet:?" + f"xt=urn:btih:{hex_id}",
            "magnet:?xl=1",
            "magnet:?" + f"xt=urn:sha1:{hex_id}&xl=1",
            "magnet:?" + f"xt=urn:btih:{hex_id[:-1]}&xl=1",
            "magnet:?" + f"xt=urn:btih:{'0' * 32}&xl=1",
            _magnet(xl="0"),
            _magnet(xl="-1"),
            _magnet(xl="012"),
            _magnet(xl="+12"),
            _magnet(xl=str(MAX_SIZE + 1)),
            _magnet(extra=[f"xt=urn:btih:{hex_id}"]),
            _magnet(extra=["xl=2"]),
            _magnet(dn="a.bin", extra=["dn=b.bin"]),
            _magnet(extra=["tr=http://tracker.invalid/announce"]),
            _magnet(extra=["ws=http://webseed.invalid/a"]),
            _magnet() + "&",
            _magnet() + "#frag",
            " " + _magnet(),
            _magnet(dn="a b.bin"),
            _magnet(dn="\u975eascii.bin"),
            _magnet(dn=""),
            _magnet(dn="%"),
            _magnet(dn="%2"),
            _magnet(dn="%2G"),
            _magnet(dn="%FF%FE"),
            _magnet(dn="%252F"),
            _magnet(dn="%C0%AF"),
            _magnet(dn="a/b.bin"),
            _magnet(dn="a%2Fb.bin"),
            _magnet(dn="a%5Cb.bin"),
            _magnet(dn=".."),
            _magnet(dn="."),
            _magnet(dn="..."),
            _magnet(dn="name."),
            _magnet(dn="%20lead.bin"),
            _magnet(dn="%20%20"),
            _magnet(dn="CON"),
            _magnet(dn="nul.txt"),
            _magnet(dn="LPT1.bin"),
            _magnet(dn="a:b"),
            _magnet(dn="a*b"),
            _magnet(dn="a%00b"),
            _magnet(dn="a%0Ab"),
            _magnet(dn="a%7Fb"),
            _magnet(dn="a%C2%85b"),
            _magnet(dn="a%E2%80%AEb"),
            f"ed2k://|server|{ed2k_h}|10|/",
            _ed2k(suffix=""),
            _ed2k(suffix="/extra"),
            "ed2k://" + f"|file|a.bin|10|{ed2k_h}|h={ed2k_h}|/",
            _ed2k(size="0"),
            _ed2k(size=str(MAX_SIZE + 1)),
            _ed2k(digest=ed2k_h[:-1]),
            _ed2k(name="sub%2Ffile.bin"),
            _ed2k(name="COM1.iso"),
        ]
        for case in bad_cases:
            with self.assertRaises(ValueError) as ctx:
                inspect(case)  # type: ignore[arg-type]
            msg = str(ctx.exception)
            if isinstance(case, str) and case:
                self.assertNotIn(case, msg)
                self.assertNotIn(hex_id, msg)
                self.assertNotIn(ed2k_h, msg)


if __name__ == "__main__":
    unittest.main()
