import random

import pytest

from output_compression.decoder import decode
from output_compression.encoder import encode_change, encode_edit, encode_new, macroize

NEW_FILE = '''from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field


@dataclass
class Item:
    sku: str
    qty: int = 0
    tags: list[str] = field(default_factory=list)

    def label(self) -> str:
        return f"{self.sku}:{self.qty}"


@dataclass(frozen=True)
class Money:
    cents: int
    currency: str = "USD"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Report items")
    parser.add_argument("path", type=str, help="Input file")
    parser.add_argument("--low", type=int, default=5, help="Low stock threshold")
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    return parser


def run(args: argparse.Namespace) -> int:
    print(json.dumps({"path": args.path}))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
'''

OLD = "\n".join(f"line {i}" if i % 7 else f"    def f{i}(self):" for i in range(1, 61)) + "\n"


def rt_new(text, **kw):
    s = encode_new("p/x.py", text, **kw)
    assert decode(s, {}).files == {"p/x.py": text}
    return s


def test_new_file_roundtrip_with_and_without_macros():
    small = rt_new(NEW_FILE)
    big = rt_new(NEW_FILE, macros=False)
    assert len(small) < len(big)
    for name in ("!fut", "!dc Item", "!dcf Money", "!cli ", "!main", "!guard", "!imp argparse,json"):
        assert name in small, name


def test_macros_off_is_identity_on_text():
    assert decode(encode_new("x.py", "a\nb\n", macros=False), {}).files["x.py"] == "a\nb\n"


@pytest.mark.parametrize("line", ["!bang", "  !bang", "%pct", "%end", "    %x"])
def test_escaping_of_literal_sigil_lines(line):
    text = f"a\n{line}\nb\n"
    assert decode(encode_new("x.py", text), {}).files["x.py"] == text


def test_tricky_macro_candidates_fall_back_to_literal():
    # help text containing ';' or '|' cannot be expressed in the macro; must stay literal and still round-trip
    text = '''def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="A | B")
    parser.add_argument("x", help="a; b")
    return parser
'''
    s = rt_new(text)
    assert "!cli" not in s
    text2 = "@dataclass\nclass A:\n    x: int = 1; y = 2\n"
    rt_new(text2)


def check_edit(old, new, **kw):
    s = encode_edit("f.py", old, new, **kw)
    got = decode(s, {"f.py": old}).files.get("f.py", old)
    assert got == new, s
    return s


def test_edit_roundtrip_simple_cases():
    old = "a\nb\nc\nd\ne\nf\n"
    for new in ["a\nB\nc\nd\ne\nf\n", "b\nc\nd\ne\nf\n", "a\nb\nc\nd\ne\nf\ng\n", "X\na\nb\nc\nd\ne\nf\n",
                "a\nc\ne\n", "a\nb\nc\nd\ne\n", "z\n"]:
        for style in ("lines", "anchors"):
            check_edit(old, new, style=style)


def test_edit_identical_gives_empty_stream():
    assert encode_edit("f.py", "a\nb\n", "a\nb\n") == ""


def test_edit_uses_copy_for_moved_block_and_is_shorter():
    body = "".join(f"    stmt_{i} = compute({i}) + other_{i}\n" for i in range(1, 15))
    old = "def big():\n" + body + "    return 1\n\n\ndef end():\n    pass\n"
    new = old + "\n\ndef helper():\n" + body
    s = check_edit(old, new)
    assert "%cp" in s
    assert len(s) < len(new) / 2
    s2 = check_edit(old, new, copy=False)
    assert len(s) < len(s2)


def test_edit_copy_with_indent_shift():
    old = "def f():\n    a = compute(1) + other(1)\n    b = compute(2) + other(2)\n    c = compute(3) + other(3)\n    d = compute(4)\n    return d\n"
    new = "def f():\n    pass\n\n\nclass K:\n    def g(self):\n        a = compute(1) + other(1)\n        b = compute(2) + other(2)\n        c = compute(3) + other(3)\n        d = compute(4)\n        return d\n"
    s = check_edit(old, new)
    assert "%cp 2-6 >4" in s


def test_edit_anchor_style_roundtrip_and_fallback():
    old = "x = 1\nx = 1\nunique_line_here = 2\nz = 3\n"
    new = "x = 1\nx = 1\nunique_line_here = 20\nz = 3\n"
    s = check_edit(old, new, style="anchors")
    assert "~unique_line_" in s
    old2 = "dup_line_alpha = 1\ndup_line_alpha = 1\n"
    check_edit(old2, "dup_line_alpha = 1\nnew\n", style="anchors")  # duplicate -> falls back to line numbers


def test_random_edits_roundtrip():
    rng = random.Random(7)
    for trial in range(60):
        n = rng.randint(1, 25)
        old_lines = [f"    value_{rng.randint(0, 9)} = call({i})" for i in range(n)]
        new_lines = list(old_lines)
        for _ in range(rng.randint(0, 5)):
            op = rng.choice(["del", "ins", "rep", "dup"])
            i = rng.randrange(len(new_lines)) if new_lines else 0
            if op == "del" and new_lines:
                del new_lines[i]
            elif op == "ins":
                new_lines.insert(i, f"    extra = {rng.randint(0, 99)}")
            elif op == "rep" and new_lines:
                new_lines[i] = f"    replaced = {rng.randint(0, 99)}"
            elif op == "dup" and new_lines:
                new_lines[i:i] = new_lines[: rng.randint(1, len(new_lines))]
        old, new = "\n".join(old_lines) + "\n", "\n".join(new_lines) + ("\n" if new_lines else "")
        if not new_lines:
            continue
        for style in ("lines", "anchors"):
            check_edit(old, new, style=style, min_copy=2)


def test_encode_change_whole_roundtrip():
    old = {"a.py": "x = 1\ny = 2\n", "gone.py": "bye\n"}
    new = {"a.py": "x = 1\ny = 3\n", "b/new.py": NEW_FILE, "gone.py": "bye\n"}
    s = encode_change(old, new)
    res = decode(s, old)
    assert res.files == {"a.py": "x = 1\ny = 3\n", "b/new.py": NEW_FILE}
    s = encode_change(old, {"a.py": "x = 1\ny = 2\n"}, rm_missing=True)
    assert decode(s, old).deleted == ["gone.py"]


def test_macroize_only_when_shorter():
    assert macroize(["import os"]) == ["import os"]
    assert macroize(["import os", "import sys"]) == ["!imp os,sys"]
