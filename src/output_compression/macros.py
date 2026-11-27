"""CF macro dictionary: small, deterministic Python boilerplate expanders.

Each macro takes a list of string arguments (split on '|' by the decoder) and
returns a list of lines (no indentation, no trailing newlines).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


class MacroError(ValueError):
    pass


@dataclass(frozen=True)
class Macro:
    name: str
    min_args: int
    max_args: int
    fn: Callable[[list[str]], list[str]]
    usage: str
    doc: str


_FACTORY = {"[]": "list", "{}": "dict", "set()": "set"}


def _fields(s: str) -> list[str]:
    return [f.strip() for f in s.split(";") if f.strip()]


def _dataclass(args: list[str], frozen: bool) -> list[str]:
    name = args[0]
    fields = _fields(args[1]) if len(args) > 1 else []
    doc = args[2] if len(args) > 2 else ""
    if not name.isidentifier():
        raise MacroError(f"dataclass name {name!r} is not an identifier")
    out = ["@dataclass(frozen=True)" if frozen else "@dataclass", f"class {name}:"]
    if doc:
        out.append(f'    """{doc}"""')
    if not fields and not doc:
        out.append("    pass")
    for f in fields:
        fname, colon, rest = f.partition(":")
        fname = fname.strip()
        ftype, eq, default = rest.partition("=")
        ftype, default = ftype.strip(), default.strip()
        if not colon or not fname.isidentifier() or not ftype:
            raise MacroError(f"bad dataclass field {f!r}; expected name:type or name:type=default")
        line = f"    {fname}: {ftype}"
        if eq:
            if not default:
                raise MacroError(f"empty default in field {f!r}")
            if default in _FACTORY:
                line += f" = field(default_factory={_FACTORY[default]})"
            else:
                line += f" = {default}"
        out.append(line)
    return out


def m_fut(a):
    return ["from __future__ import annotations"]


def m_imp(a):
    names = [n.strip() for n in a[0].split(",") if n.strip()]
    if not names:
        raise MacroError("imp needs at least one module")
    return [f"import {n}" for n in names]


def m_frm(a):
    names = [n.strip() for n in a[1].split(",") if n.strip()]
    if not a[0].strip() or not names:
        raise MacroError("frm needs: module|name1,name2")
    return [f"from {a[0].strip()} import {', '.join(names)}"]


def m_dc(a):
    return _dataclass(a, False)


def m_dcf(a):
    return _dataclass(a, True)


def _quote(s: str) -> str:
    if '"' in s or "\\" in s:
        raise MacroError(f"string {s!r} may not contain a double quote or backslash")
    return f'"{s}"'


def m_cli(a):
    desc = a[0]
    specs = _fields(a[1]) if len(a) > 1 else []
    out = [
        "def build_parser() -> argparse.ArgumentParser:",
        f"    parser = argparse.ArgumentParser(description={_quote(desc)})",
    ]
    for s in specs:
        name, ty, default, help_ = (s.split(":", 3) + ["", "", "", ""])[:4]
        name, ty, default, help_ = name.strip(), ty.strip(), default.strip(), help_.strip()
        if not name:
            raise MacroError(f"bad cli arg spec {s!r}; expected name:type:default:help")
        call = f'    parser.add_argument({_quote(name)}'
        if ty == "bool":
            call += ', action="store_true"'
        elif ty:
            call += f", type={ty}"
        if default:
            call += f", default={default}"
        if help_:
            call += f", help={_quote(help_)}"
        out.append(call + ")")
    out.append("    return parser")
    return out


def m_main(a):
    fn = a[0].strip() if a else "run"
    if not fn.isidentifier():
        raise MacroError(f"main target {fn!r} is not an identifier")
    return [
        "def main(argv: list[str] | None = None) -> int:",
        "    args = build_parser().parse_args(argv)",
        f"    return {fn}(args)",
    ]


def m_guard(a):
    return ['if __name__ == "__main__":', "    raise SystemExit(main())"]


def m_ptest(a):
    names = [n.strip() for n in a[1].split(",") if n.strip()]
    if not a[0].strip() or not names:
        raise MacroError("ptest needs: module|name1,name2")
    return ["import pytest", "", f"from {a[0].strip()} import {', '.join(names)}"]


def m_tparam(a):
    name = a[0].strip()
    argnames = [n.strip() for n in a[1].split(",") if n.strip()]
    rows = _fields(a[2])
    check = a[3].strip()
    if not name.isidentifier() or not argnames or not rows or not check:
        raise MacroError("tparam needs: name|arg1,arg2|row;row|check line")
    out = [f'@pytest.mark.parametrize("{", ".join(argnames)}", [']
    out += [f"    {r}," for r in rows]
    out += ["])", f"def test_{name}({', '.join(argnames)}):", f"    {check}"]
    return out


def m_log(a):
    return ["import logging", "", "log = logging.getLogger(__name__)"]


def m_raises(a):
    return [f"with pytest.raises({a[0].strip()}):", f"    {a[1].strip()}"]


MACROS: dict[str, Macro] = {
    m.name: m
    for m in [
        Macro("fut", 0, 0, m_fut, "!fut", "from __future__ import annotations"),
        Macro("imp", 1, 1, m_imp, "!imp mod1,mod2 as m", "one 'import X' line per comma-separated module"),
        Macro("frm", 2, 2, m_frm, "!frm module|a,b", "from module import a, b"),
        Macro("dc", 2, 3, m_dc, "!dc Name|f:type;g:type=default[|docstring]",
              "@dataclass class; default [] {} set() become field(default_factory=...) (needs 'from dataclasses import dataclass, field')"),
        Macro("dcf", 2, 3, m_dcf, "!dcf Name|f:type;...[|docstring]", "same as dc but @dataclass(frozen=True)"),
        Macro("cli", 1, 2, m_cli, "!cli description|name:type:default:help;--flag:bool:::help",
              "def build_parser() -> argparse.ArgumentParser with add_argument per spec; type bool = store_true; default is a Python literal; no ; | or quotes in text"),
        Macro("main", 0, 1, m_main, "!main [run]",
              "def main(argv=None) -> int: parse args with build_parser(), return run(args)"),
        Macro("guard", 0, 0, m_guard, "!guard", 'if __name__ == "__main__": raise SystemExit(main())'),
        Macro("ptest", 2, 2, m_ptest, "!ptest module|f,g", "import pytest + from module import f, g"),
        Macro("tparam", 4, 4, m_tparam, "!tparam name|a,b|(1, 2);(3, 4)|assert f(a) == b",
              "@pytest.mark.parametrize test function test_name with one check line"),
        Macro("log", 0, 0, m_log, "!log", "import logging + log = logging.getLogger(__name__)"),
        Macro("raises", 2, 2, m_raises, "!raises ValueError|f(1)", "with pytest.raises(E): expr"),
    ]
}


def dictionary_text() -> str:
    """Human/model-readable dictionary used in the benchmark system prompt."""
    return "\n".join(f"{m.usage}\n    -> {m.doc}" for m in MACROS.values())
