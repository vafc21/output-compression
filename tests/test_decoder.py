import random

import pytest

from output_compression.decoder import CFError, Decoder, decode
from output_compression.encoder import encode_change, encode_edit, encode_new

ORIG = {
    "app.py": "import os\n\n\ndef a(x):\n    return x + 1\n\n\ndef b(y):\n    if y:\n        return y\n    return 0\n\n\ndef c():\n    return a(1)\n",
    "other.py": "# other\nVALUE = 1\n",
}
# app.py line numbers: 1 import os | 2 | 3 | 4 def a | 5 return x+1 | 6 | 7 | 8 def b | 9 if y | 10 return y | 11 return 0 | 12 | 13 | 14 def c | 15 return a(1)


def run(stream, files=ORIG):
    return decode(stream, files)


def test_new_file_plain():
    r = run("%new pkg/x.py\nx = 1\nprint(x)\n%end\n")
    assert r.files == {"pkg/x.py": "x = 1\nprint(x)\n"}


def test_new_file_without_trailing_newline_after_end():
    assert run("%new x.py\nx = 1\n%end").files["x.py"] == "x = 1\n"


def test_rep_lines():
    r = run("%rep app.py 5\n    return x + 2\n%end\n")
    assert r.files["app.py"].splitlines()[4] == "    return x + 2"
    assert r.files["app.py"].count("\n") == ORIG["app.py"].count("\n")


def test_rep_range_shrinks():
    r = run("%rep app.py 9-11\n    return y or 0\n%end\n")
    assert "if y" not in r.files["app.py"] and "return y or 0" in r.files["app.py"]


def test_rep_anchor_single_and_range():
    r = run("%rep app.py ~return x + 1\n    return x * 2\n%end\n")
    assert "return x * 2" in r.files["app.py"]
    r = run("%rep app.py ~def b ~~ return 0\ndef b(y):\n    return y\n%end\n")
    assert r.files["app.py"].count("def b") == 1 and "if y" not in r.files["app.py"]


def test_insert_after_before_and_zero():
    r = run("%ins app.py after 1\nimport sys\n%end\n").files["app.py"].splitlines()
    assert r[:2] == ["import os", "import sys"]
    r = run("%ins app.py before ~def c\n# helper\n%end\n").files["app.py"]
    assert "# helper\ndef c" in r
    r = run("%ins app.py after 0\n# top\n%end\n").files["app.py"]
    assert r.startswith("# top\nimport os")
    r = run("%ins app.py after ~def a(x):\n    '''doc'''\n%end\n").files["app.py"]
    assert "def a(x):\n    '''doc'''\n    return" in r


def test_delete():
    r = run("%del app.py 12-13\n").files["app.py"]
    assert "return 0\ndef c():" in r
    r = run("%del app.py ~def c ~~ return a(1)\n").files["app.py"]
    assert "def c" not in r


def test_rm_file():
    r = run("%rm other.py\n")
    assert r.deleted == ["other.py"] and r.files == {}


def test_copy_reference_and_indent_shift():
    r = run("%new copy.py\n%cp app.py 4-5\n%cp app.py 14-15 >4\nclass K:\n%cp app.py 4-5 >4\n%end\n")
    assert r.files["copy.py"] == (
        "def a(x):\n    return x + 1\n    def c():\n        return a(1)\nclass K:\n    def a(x):\n        return x + 1\n")
    r = run("%new d.py\n%cp app.py 9-10 <4\n%end\n")
    assert r.files["d.py"] == "if y:\n    return y\n"


def test_copy_inside_edit_defaults_to_same_file():
    r = run("%ins app.py after 15\n\n\n%cp 8-11\n%end\n").files["app.py"]
    assert r.count("def b(y):") == 2


def test_multiple_edits_use_original_coordinates():
    r = run("%rep app.py 5\n    return x + 100\n%end\n%ins app.py after 1\nimport sys\nimport re\n%end\n%del app.py 10\n")
    assert r.files["app.py"] == (
        "import os\nimport sys\nimport re\n\n\ndef a(x):\n    return x + 100\n\n\ndef b(y):\n    if y:\n    return 0\n\n\ndef c():\n    return a(1)\n")


def test_two_inserts_same_point_keep_order():
    r = run("%ins app.py after 1\nA\n%end\n%ins app.py after 1\nB\n%end\n").files["app.py"].splitlines()
    assert r[1:3] == ["A", "B"]


def test_macros_expand_with_indent_and_escapes():
    r = run("%new m.py\n!fut\n!imp os,sys\n!frm typing|Any,Optional\n!dc Pt|x:int;y:int=0;tags:list[str]=[]\nclass W:\n    !fut\n!!literal\n%%percent\n%end\n")
    t = r.files["m.py"]
    assert t.startswith("from __future__ import annotations\nimport os\nimport sys\nfrom typing import Any, Optional\n")
    assert "@dataclass\nclass Pt:\n    x: int\n    y: int = 0\n    tags: list[str] = field(default_factory=list)\n" in t
    assert "class W:\n    from __future__ import annotations\n" in t
    assert t.endswith("!literal\n%percent\n")


def test_macros_cli_main_guard_and_tests():
    r = run("%new c.py\n!cli Count words|path:str::File to read;--top:int:5:How many;--json:bool::Emit JSON\n!main\n!guard\n%end\n").files["c.py"]
    assert 'parser = argparse.ArgumentParser(description="Count words")' in r
    assert 'parser.add_argument("path", type=str, help="File to read")' in r
    assert 'parser.add_argument("--top", type=int, default=5, help="How many")' in r
    assert 'parser.add_argument("--json", action="store_true", help="Emit JSON")' in r
    assert "    return run(args)" in r and r.endswith('    raise SystemExit(main())\n')
    t = run("%new t.py\n!ptest mod|f,g\n!tparam f_ok|a,b|(1, 2);(3, 4)|assert f(a) == b\n!raises ValueError|f(None)\n!log\n%end\n").files["t.py"]
    assert 'import pytest\n\nfrom mod import f, g\n@pytest.mark.parametrize("a, b", [\n    (1, 2),\n    (3, 4),\n])\ndef test_f_ok(a, b):\n    assert f(a) == b\n' in t
    assert "with pytest.raises(ValueError):\n    f(None)\n" in t and "log = logging.getLogger(__name__)" in t


def test_crlf_input():
    assert run("%new x.py\r\na = 1\r\n%end\r\n").files["x.py"] == "a = 1\n"


def test_blank_lines_between_ops_ignored_and_empty_stream():
    assert run("\n\n%new x.py\na\n%end\n\n\n").files == {"x.py": "a\n"}
    assert run("").files == {}


def test_emits_completed_ops_incrementally():
    d = Decoder(ORIG)
    assert d.feed("%rep app.py 5\n    return 1\n") == []
    done = d.feed("%end\n%del app.py 15\n")
    assert [o.kind for o in done] == ["rep", "del"]
    assert d.feed("") == []


# ---------------------------------------------------------------- streaming boundaries
STREAM = (
    "%new pkg/m.py\n!fut\n!dc Pt|x:int;y:int=0\n!!bang\n%%pct\n%end\n"
    "%rep app.py ~def b ~~ return 0\ndef b(y):\n    return y\n%end\n"
    "%ins app.py after 15\n\n\n%cp 4-5\n%end\n%del other.py 1\n"
)


def test_one_char_chunks_equal_whole():
    whole = run(STREAM)
    d = Decoder(ORIG)
    for ch in STREAM:
        d.feed(ch)
    assert d.close() == whole


@pytest.mark.parametrize("seed", range(25))
def test_random_splits_equal_whole(seed):
    rng = random.Random(seed)
    whole = run(STREAM)
    d = Decoder(ORIG)
    i = 0
    while i < len(STREAM):
        n = rng.choice([1, 2, 3, 5, 8, 13, 40])
        d.feed(STREAM[i : i + n])
        i += n
    assert d.close() == whole


def test_crlf_split_between_cr_and_lf():
    d = Decoder({})
    for chunk in ["%new x.py\r", "\na = 1\r", "\n%end\r", "\n"]:
        d.feed(chunk)
    assert d.close().files == {"x.py": "a = 1\n"}


# ---------------------------------------------------------------- malformed input
BAD = [
    ("%bogus x\n", "unknown op"),
    ("hello\n", "outside a block"),
    ("%end\n", "without an open block"),
    ("%new x.py\na = 1\n", "unterminated"),
    ("%new x.py\n%rep app.py 1\n%end\n", "unexpected directive"),
    ("%new x.py\n!nosuchmacro 1\n%end\n", "unknown macro '!nosuchmacro'"),
    ("%new x.py\n!imp\n%end\n", "takes 1-1 args"),
    ("%new x.py\n!frm onlyone\n%end\n", "takes 2-2 args"),
    ("%new x.py\n!dc Pt|badfield\n%end\n", "bad dataclass field"),
    ("%rep app.py ~nowhere in file\nx\n%end\n", "anchor not found"),
    ("%rep app.py ~return\nx\n%end\n", "anchor not unique"),
    ("%rep app.py ~def a ~~ nothere\nx\n%end\n", "end anchor not found"),
    ("%rep app.py ~def a ~~ return\nx\n%end\n", "end anchor not unique"),
    ("%rep app.py 0\nx\n%end\n", "bad line range"),
    ("%rep app.py 9-3\nx\n%end\n", "bad line range"),
    ("%rep app.py 99\nx\n%end\n", "bad line range"),
    ("%rep app.py five\nx\n%end\n", "bad selector"),
    ("%del app.py 1-99\n", "bad line range"),
    ("%ins app.py 3\nx\n%end\n", "needs 'after' or 'before'"),
    ("%ins app.py before 0\nx\n%end\n", "bad line range"),
    ("%rep nofile.py 1\nx\n%end\n", "unknown file"),
    ("%rm nofile.py\n", "unknown file"),
    ("%new ../evil.py\nx\n%end\n", "bad path"),
    ("%new /abs.py\nx\n%end\n", "bad path"),
    ("%new x.py\n%cp app.py 1-99\n%end\n", "outside"),
    ("%new x.py\n%cp 1-2\n%end\n", "needs a PATH"),
    ("%new x.py\n%cp nofile.py 1-2\n%end\n", "unknown file"),
    ("%new x.py\n%cp app.py 1-2 >x\n%end\n", "bad %cp shift"),
    ("%new x.py\n%cp app.py 4-5 <2 extra\n%end\n", "extra tokens"),
    ("%new x.py\n%cp app.py 2\n%end\n", None),  # blank line copy is allowed
    ("%new x.py\n%cp app.py 5 <20\n%end\n", "less indentation"),
    ("%rep app.py 5\na\n%end\n%rep app.py 4-6\nb\n%end\n", "overlapping edits"),
    ("%rep app.py 5\na\n%end\n%rep app.py 5\nb\n%end\n", "overlapping edits"),
    ("%rep app.py 5-9\na\n%end\n%ins app.py after 6\nb\n%end\n", "overlapping edits"),
    ("%new x.py\na\n%end\n%new x.py\nb\n%end\n", "already written"),
    ("%new x.py\na\n%end\n%rep x.py 1\nb\n%end\n", "unknown file"),
    ("%rm other.py\n%rm other.py\n", "twice"),
    ("%rm other.py\n%del other.py 1\n", "removes"),
]


@pytest.mark.parametrize("stream,expect", BAD)
def test_malformed(stream, expect):
    if expect is None:
        run(stream)
        return
    with pytest.raises(CFError) as ei:
        run(stream)
    assert expect in str(ei.value)


def test_errors_carry_stream_line_numbers():
    with pytest.raises(CFError) as ei:
        run("%new x.py\na\n%end\n\n%rep app.py 99\nx\n%end\n")
    assert ei.value.line == 7 or ei.value.line == 5  # anchored to the op header (5) when resolved at %end
    assert "line" in str(ei.value)


def test_unterminated_reports_open_line():
    with pytest.raises(CFError) as ei:
        run("%new a.py\nx\n%end\n%new b.py\ny\n")
    assert ei.value.line == 4


def test_partial_last_line_without_newline_is_processed():
    with pytest.raises(CFError, match="unterminated"):
        run("%new x.py\nfoo")


def test_feed_after_close():
    d = Decoder({})
    d.close()
    with pytest.raises(CFError):
        d.feed("x")


def test_rep_on_file_without_trailing_newline_keeps_it():
    r = run("%rep f.py 1\nB\n%end\n", {"f.py": "A"})
    assert r.files["f.py"] == "B"
