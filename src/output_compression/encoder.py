"""CF encoder: full file / (old -> new) edit  ->  compact CF stream.

Used (1) to build the few-shot examples for the benchmark prompt and (2) to measure the
IDEAL compression a perfect model could reach on the reference solutions.
Every macro substitution is verified by expanding it again, so encode->decode is exact.
"""
from __future__ import annotations

import difflib
import re
from typing import Mapping

from .macros import MACROS, MacroError

_FACTORY_REV = {"list": "[]", "dict": "{}", "set": "set()"}


def _expand(name: str, args: list[str]) -> list[str] | None:
    try:
        return MACROS[name].fn(args)
    except (MacroError, KeyError):
        return None


def _escape(line: str) -> str:
    s = line.lstrip(" \t")
    if s.startswith("!"):
        return line[: len(line) - len(s)] + "!" + s
    if line.startswith("%"):
        return "%" + line
    return line


# ---------------------------------------------------------------- macro recognition
def _try(lines: list[str], i: int, name: str, args: list[str], n: int):
    """Return (macro_line, n) if expanding the macro gives exactly lines[i:i+n] and is shorter."""
    if any(("|" in a) for a in args):
        return None
    exp = _expand(name, args)
    macro_line = "!" + name + (" " + "|".join(args) if args else "")
    if exp is not None and exp == lines[i : i + n] and len(macro_line) < sum(len(l) + 1 for l in exp):
        return macro_line, n
    return None


_IMPORT = re.compile(r"^import ([A-Za-z_][\w.]*(?: as \w+)?)$")
_FROM = re.compile(r"^from ([A-Za-z_][\w.]*) import ([A-Za-z_][\w]*(?: as \w+)?(?:, [A-Za-z_]\w*(?: as \w+)?)*)$")
_DC_HEAD = re.compile(r"^@dataclass(\(frozen=True\))?$")
_CLASS = re.compile(r"^class (\w+):$")
_FIELD = re.compile(r"^    (\w+): ([^=]+?)(?: = (.+))?$")
_ARG = re.compile(
    r'^    parser\.add_argument\("([^"\\]+)"(?:, action="store_true"|, type=(\w+))?(?:, default=([^,]+?))?(?:, help="([^"\\]*)")?\)$'
)


def _rec_simple(lines, i):
    for name, n in (("fut", 1), ("guard", 2), ("log", 3)):
        r = _try(lines, i, name, [], n)
        if r:
            return r


def _rec_imports(lines, i):
    j = i
    mods = []
    while j < len(lines) and _IMPORT.match(lines[j]):
        mods.append(_IMPORT.match(lines[j])[1])
        j += 1
    if len(mods) >= 2:
        r = _try(lines, i, "imp", [",".join(mods)], len(mods))
        if r:
            return r
    m = _FROM.match(lines[i])
    if m and "__future__" not in m[1]:
        return _try(lines, i, "frm", [m[1], m[2].replace(" as ", " as ")], 1)


def _rec_dc(lines, i):
    m = _DC_HEAD.match(lines[i])
    if not m or i + 1 >= len(lines):
        return None
    c = _CLASS.match(lines[i + 1])
    if not c:
        return None
    j = i + 2
    doc = ""
    dm = re.match(r'^    """([^"|;]*)"""$', lines[j]) if j < len(lines) else None
    if dm:
        doc = dm[1]
        j += 1
    fields = []
    while j < len(lines):
        f = _FIELD.match(lines[j])
        if not f or ";" in lines[j] or lines[j].strip().startswith(("def ", "@")):
            break
        name, ty, default = f[1], f[2].strip(), f[3]
        spec = f"{name}:{ty}"
        if default is not None:
            fd = re.match(r"^field\(default_factory=(list|dict|set)\)$", default)
            spec += "=" + (_FACTORY_REV[fd[1]] if fd else default)
        fields.append(spec)
        j += 1
    args = [c[1], ";".join(fields)] + ([doc] if doc else [])
    return _try(lines, i, "dcf" if m[1] else "dc", args, j - i)


def _rec_cli(lines, i):
    if lines[i] != "def build_parser() -> argparse.ArgumentParser:" or i + 1 >= len(lines):
        return None
    d = re.match(r'^    parser = argparse\.ArgumentParser\(description="([^"\\]*)"\)$', lines[i + 1])
    if not d:
        return None
    j = i + 2
    specs = []
    while j < len(lines) and (a := _ARG.match(lines[j])):
        raw = lines[j]
        ty = "bool" if 'action="store_true"' in raw else (a[2] or "")
        specs.append(f"{a[1]}:{ty}:{a[3] or ''}:{a[4] or ''}".rstrip(":"))
        j += 1
    if j >= len(lines) or lines[j] != "    return parser":
        return None
    return _try(lines, i, "cli", [d[1], ";".join(specs)], j + 1 - i)


def _rec_main(lines, i):
    if not lines[i].startswith("def main(argv"):
        return None
    if i + 2 < len(lines):
        m = re.match(r"^    return (\w+)\(args\)$", lines[i + 2])
        if m:
            return _try(lines, i, "main", [] if m[1] == "run" else [m[1]], 3)


_RECOGNIZERS = [_rec_simple, _rec_dc, _rec_cli, _rec_main, _rec_imports]


def macroize(lines: list[str]) -> list[str]:
    out, i = [], 0
    while i < len(lines):
        for rec in _RECOGNIZERS:
            r = rec(lines, i)
            if r:
                out.append(r[0])
                i += r[1]
                break
        else:
            out.append(_escape(lines[i]))
            i += 1
    return out


# ---------------------------------------------------------------- copy detection
def _indent(s: str) -> int:
    return len(s) - len(s.lstrip(" "))


def _find_copies(new: list[str], old: list[str], min_lines: int):
    """Yield items for 'new': either ('lit', line) or ('cp', a, b, shift) (1-based a..b of old)."""
    index: dict[str, list[int]] = {}
    for q, l in enumerate(old):
        if l.strip():
            index.setdefault(l.strip(), []).append(q)
    items, p = [], 0
    while p < len(new):
        best = None
        if new[p].strip():
            for q in index.get(new[p].strip(), []):
                shift = _indent(new[p]) - _indent(old[q])
                k = 0
                while p + k < len(new) and q + k < len(old):
                    a, b = new[p + k], old[q + k]
                    if a.strip() != b.strip():
                        break
                    if a.strip() and _indent(a) - _indent(b) != shift:
                        break
                    k += 1
                while k and not new[p + k - 1].strip():
                    k -= 1
                if k >= min_lines and (best is None or k > best[0]):
                    best = (k, q, shift)
        if best:
            k, q, shift = best
            saved = sum(len(l) + 1 for l in new[p : p + k])
            cost = len(f"%cp {q + 1}-{q + k} >{abs(shift)}") + 1
            if saved > cost + 8:
                items.append(("cp", q + 1, q + k, shift))
                p += k
                continue
        items.append(("lit", new[p]))
        p += 1
    return items


def _render_body(new: list[str], old: list[str], path: str, min_copy: int, macros: bool, copy: bool) -> list[str]:
    items = _find_copies(new, old, min_copy) if copy else [("lit", l) for l in new]
    out, lits = [], []

    def flush():
        if lits:
            out.extend(macroize(lits) if macros else [_escape(l) for l in lits])
            lits.clear()

    for it in items:
        if it[0] == "lit":
            lits.append(it[1])
        else:
            flush()
            _, a, b, shift = it
            ref = f"{a}-{b}" if b != a else f"{a}"
            out.append(f"%cp {ref}" + (f" >{shift}" if shift > 0 else f" <{-shift}" if shift < 0 else ""))
    flush()
    return out


# ---------------------------------------------------------------- public API
def encode_new(path: str, text: str, macros: bool = True) -> str:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    body = macroize(lines) if macros else [_escape(l) for l in lines]
    return "\n".join([f"%new {path}", *body, "%end"]) + "\n"


def _anchor_for(lines: list[str], i: int) -> str | None:
    """Shortest-ish substring of lines[i] that matches no other line, or None."""
    s = lines[i].strip()
    if len(s) < 6:
        return None
    for n in (12, 20, 32, len(s)):
        cand = s[:n].strip()
        if cand and sum(1 for l in lines if cand in l) == 1 and " ~~ " not in cand:
            return cand
    return None


def _sel(old: list[str], i1: int, i2: int, style: str) -> str:
    """Selector for old lines [i1,i2) (0-based)."""
    if style == "anchors":
        a = _anchor_for(old, i1)
        b = _anchor_for(old, i2 - 1)
        if a and (i2 - i1 == 1):
            return f"~{a}"
        if a and b:
            return f"~{a} ~~ {b}"
    return f"{i1 + 1}-{i2}" if i2 - i1 > 1 else f"{i1 + 1}"


def encode_edit(path: str, old: str, new: str, style: str = "lines", min_copy: int = 3,
                macros: bool = False, copy: bool = True) -> str:
    """Ops turning old into new. style: 'lines' (line numbers) or 'anchors' (unique text, falls back to lines)."""
    o = old.split("\n")
    n = new.split("\n")
    if o and o[-1] == "":
        o.pop()
    if n and n[-1] == "":
        n.pop()
    sm = difflib.SequenceMatcher(None, o, n, autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        body = _render_body(n[j1:j2], o, path, min_copy, macros, copy)
        if tag == "delete":
            out.append(f"%del {path} {_sel(o, i1, i2, style)}")
        elif tag == "insert":
            if i1 == 0:
                out.append(f"%ins {path} after 0")
            else:
                out.append(f"%ins {path} after {_sel(o, i1 - 1, i1, style)}")
            out += body + ["%end"]
        else:
            out.append(f"%rep {path} {_sel(o, i1, i2, style)}")
            out += body + ["%end"]
    return "\n".join(out) + ("\n" if out else "")


def encode_change(old_files: Mapping[str, str], new_files: Mapping[str, str], **kw) -> str:
    """Encode a whole change: new files via encode_new, changed files via encode_edit, missing via %rm."""
    parts = []
    for path, text in new_files.items():
        if path not in old_files:
            parts.append(encode_new(path, text, macros=kw.get("macros_new", True)))
        elif old_files[path] != text:
            parts.append(encode_edit(path, old_files[path], text,
                                     **{k: v for k, v in kw.items() if k not in ("macros_new", "rm_missing")}))
    if kw.get("rm_missing"):
        for path in old_files:
            if path not in new_files:
                parts.append(f"%rm {path}\n")
    return "".join(parts)
