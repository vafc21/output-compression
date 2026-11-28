"""CF streaming decoder.

Usage:
    dec = Decoder({"a.py": "old text"})     # originals the stream may edit/copy from
    for chunk in model_output_chunks:       # chunks of ANY size (even 1 char)
        dec.feed(chunk)                     # parses + expands macros incrementally
    result = dec.close()                    # result.files {path: new text}, result.deleted

Deterministic. Raises CFError (with a line number) on malformed input.
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from typing import Mapping

from .macros import MACROS, MacroError


class CFError(ValueError):
    def __init__(self, msg: str, line: int | None = None):
        self.msg = msg
        self.line = line
        super().__init__(f"CF error at stream line {line}: {msg}" if line else f"CF error: {msg}")


@dataclass
class Result:
    files: dict[str, str] = field(default_factory=dict)   # new / changed files
    deleted: list[str] = field(default_factory=list)
    ops: int = 0


@dataclass
class _Edit:
    start: int   # inclusive index into original lines
    end: int     # exclusive; start == end is a pure insertion
    lines: list[str]
    seq: int
    lineno: int


@dataclass
class Op:
    kind: str                 # new | rep | ins | del | rm
    path: str
    lineno: int
    lines: list[str] = field(default_factory=list)


_RANGE = re.compile(r"^(\d+)(?:-(\d+))?$")
_CP_SHIFT = re.compile(r"^([<>])(\d+)$")


def _split(text: str) -> tuple[list[str], bool]:
    text = text.replace("\r\n", "\n")
    ends_nl = True if text == "" else text.endswith("\n")
    lines = text.split("\n")
    if text.endswith("\n") or text == "":
        lines.pop()
    return lines, ends_nl


def _check_path(path: str, ln: int) -> str:
    if not path or path.startswith("/") or ".." in path.split("/") or "\\" in path:
        raise CFError(f"bad path {path!r} (must be relative, no '..')", ln)
    return path


class Decoder:
    def __init__(self, files: Mapping[str, str] | None = None):
        self._orig: dict[str, tuple[list[str], bool]] = {p: _split(t) for p, t in (files or {}).items()}
        self._buf = ""
        self._lineno = 0
        self._cur: Op | None = None
        self._cur_edit: tuple | None = None
        self.completed: list[Op] = []
        self._new: dict[str, list[str]] = {}
        self._edits: dict[str, list[_Edit]] = {}
        self._rm: list[str] = []
        self._seq = 0
        self._closed = False

    # ---- public API -------------------------------------------------
    def feed(self, chunk: str) -> list[Op]:
        """Consume a chunk of any size. Returns ops completed by this chunk."""
        if self._closed:
            raise CFError("feed() after close()")
        before = len(self.completed)
        self._buf += chunk
        parts = self._buf.split("\n")
        self._buf = parts.pop()
        for line in parts:
            self._line(line)
        return self.completed[before:]

    def close(self) -> Result:
        if self._closed:
            raise CFError("close() called twice")
        if self._buf != "":
            line, self._buf = self._buf, ""
            self._line(line)
        self._closed = True
        if self._cur is not None:
            raise CFError(f"unterminated block %{self._cur.kind} {self._cur.path} (missing %end)", self._cur.lineno)
        res = Result(ops=len(self.completed))
        res.files.update({p: "\n".join(ls) + "\n" if ls else "" for p, ls in self._new.items()})
        for path, edits in self._edits.items():
            res.files[path] = self._apply(path, edits)
        res.deleted = list(self._rm)
        return res

    # ---- line handling ----------------------------------------------
    def _line(self, line: str) -> None:
        self._lineno += 1
        line = line.rstrip("\r")
        if self._cur is None:
            self._top(line)
        else:
            self._body(line)

    def _top(self, line: str) -> None:
        ln = self._lineno
        if line.strip() == "":
            return
        if not line.startswith("%"):
            raise CFError(f"text outside a block (expected a %directive): {line[:40]!r}", ln)
        word, _, rest = line[1:].partition(" ")
        rest = rest.strip()
        if word == "end":
            raise CFError("%end without an open block", ln)
        if word == "new":
            self._open(Op("new", _check_path(rest, ln), ln), None)
        elif word == "rm":
            path = _check_path(rest, ln)
            if path not in self._orig:
                raise CFError(f"%rm of unknown file {path!r}", ln)
            if path in self._rm:
                raise CFError(f"%rm of {path!r} twice", ln)
            if path in self._new or path in self._edits:
                raise CFError(f"%rm of {path!r}, which this stream also writes", ln)
            self._rm.append(path)
            self.completed.append(Op("rm", path, ln))
        elif word in ("rep", "del", "ins"):
            path, _, sel_text = rest.partition(" ")
            path = _check_path(path, ln)
            if path not in self._orig:
                raise CFError(f"%{word} on unknown file {path!r} (not in the originals)", ln)
            where = None
            if word == "ins":
                where, _, sel_text = sel_text.strip().partition(" ")
                if where not in ("after", "before"):
                    raise CFError("%ins needs 'after' or 'before': %ins PATH after|before SELECTOR", ln)
            sel = self._parse_sel(sel_text, ln)
            if word == "del":
                s, e = self._resolve(path, sel, ln)
                self._add_edit(path, _Edit(s, e, [], self._next(), ln))
                self.completed.append(Op("del", path, ln))
            else:
                self._open(Op(word, path, ln), (sel, where))
        else:
            raise CFError(f"unknown op '%{word}'", ln)

    def _open(self, op: Op, extra) -> None:
        if op.kind == "new" and (op.path in self._new or op.path in self._edits):
            raise CFError(f"%new {op.path!r}: file already written in this stream", op.lineno)
        if op.kind == "new" and op.path in self._rm:
            raise CFError(f"%new {op.path!r}, which this stream also removes (use %new alone to overwrite)", op.lineno)
        if op.kind in ("rep", "ins") and op.path in self._new:
            raise CFError(f"edit of {op.path!r}, which this stream also created", op.lineno)
        self._cur, self._cur_edit = op, extra

    def _body(self, line: str) -> None:
        ln, op = self._lineno, self._cur
        if line.rstrip() == "%end":
            self._finish()
            return
        if line.startswith("%%"):
            op.lines.append(line[1:])
            return
        if line.startswith("%"):
            word = line[1:].split(" ", 1)[0]
            if word == "cp":
                op.lines.extend(self._copy(line[3:].split(), op, ln))
                return
            raise CFError(f"unexpected directive '%{word}' inside block (missing %end for %{op.kind} at line {op.lineno}?)", ln)
        stripped = line.lstrip(" \t")
        indent = line[: len(line) - len(stripped)]
        if stripped.startswith("!!"):
            op.lines.append(indent + stripped[1:])
        elif stripped.startswith("!"):
            op.lines.extend(self._macro(stripped[1:], indent, ln))
        else:
            op.lines.append(line)

    def _macro(self, text: str, indent: str, ln: int) -> list[str]:
        name, _, argtext = text.partition(" ")
        m = MACROS.get(name)
        if m is None:
            raise CFError(f"unknown macro '!{name}' (known: {', '.join(MACROS)})", ln)
        args = [a.strip() for a in argtext.split("|")] if argtext.strip() else []
        if not (m.min_args <= len(args) <= m.max_args):
            raise CFError(f"macro !{name} takes {m.min_args}-{m.max_args} args, got {len(args)} (usage: {m.usage})", ln)
        try:
            lines = m.fn(args)
        except MacroError as e:
            raise CFError(f"macro !{name}: {e}", ln) from None
        return [indent + l if l else l for l in lines]

    def _copy(self, toks: list[str], op: Op, ln: int) -> list[str]:
        path = None
        if toks and not _RANGE.match(toks[0]):
            path = _check_path(toks.pop(0), ln)
        if not toks or not _RANGE.match(toks[0]):
            raise CFError("%cp needs a line range: %cp [PATH] a-b [>N|<N]", ln)
        m = _RANGE.match(toks.pop(0))
        a, b = int(m[1]), int(m[2] or m[1])
        shift = 0
        if toks:
            sm = _CP_SHIFT.match(toks.pop(0))
            if not sm:
                raise CFError("bad %cp shift; use >N (indent) or <N (dedent)", ln)
            shift = int(sm[2]) * (1 if sm[1] == ">" else -1)
        if toks:
            raise CFError("extra tokens after %cp", ln)
        if path is None:
            if op.kind == "new":
                raise CFError("%cp inside %new needs a PATH", ln)
            path = op.path
        if path not in self._orig:
            raise CFError(f"%cp from unknown file {path!r}", ln)
        lines = self._orig[path][0]
        if not (1 <= a <= b <= len(lines)):
            raise CFError(f"%cp range {a}-{b} outside {path} (1-{len(lines)})", ln)
        out = lines[a - 1 : b]
        if shift > 0:
            out = [" " * shift + l if l.strip() else l for l in out]
        elif shift < 0:
            n = -shift
            res = []
            for l in out:
                if l.strip() and (len(l) - len(l.lstrip(" "))) < n:
                    raise CFError(f"%cp dedent {n} but a copied line has less indentation", ln)
                res.append(l[n:] if l.strip() else l)
            out = res
        return out

    # ---- selectors ----------------------------------------------------
    def _parse_sel(self, text: str, ln: int):
        text = text.strip()
        if text.startswith("~"):
            parts = text[1:].split(" ~~ ")
            if len(parts) > 2:
                raise CFError("at most two anchors: ~start ~~ end", ln)
            a = parts[0].strip()
            b = parts[1].strip() if len(parts) == 2 else None
            if not a or b == "":
                raise CFError("empty anchor text", ln)
            return ("anchor", a, b)
        m = _RANGE.match(text)
        if not m:
            raise CFError(f"bad selector {text!r}; use N, N-M, ~anchor or ~start ~~ end", ln)
        return ("lines", int(m[1]), int(m[2] or m[1]))

    def _resolve(self, path: str, sel, ln: int, allow_zero: bool = False) -> tuple[int, int]:
        lines = self._orig[path][0]
        n = len(lines)
        if sel[0] == "lines":
            _, a, b = sel
            if allow_zero and a == 0 and b == 0:
                return (0, 0)
            if not (1 <= a <= b <= n):
                raise CFError(f"bad line range {a}-{b} for {path} (file has {n} lines)", ln)
            return (a - 1, b)
        _, a, b = sel
        hits = [i for i, l in enumerate(lines) if a in l]
        if not hits:
            raise CFError(f"anchor not found in {path}: {a!r}", ln)
        if len(hits) > 1:
            raise CFError(f"anchor not unique in {path}: {a!r} matches lines {[h + 1 for h in hits[:5]]}", ln)
        start = hits[0]
        if b is None:
            return (start, start + 1)
        hits2 = [i for i in range(start, n) if b in lines[i]]
        if not hits2:
            raise CFError(f"end anchor not found after line {start + 1} in {path}: {b!r}", ln)
        if len(hits2) > 1:
            raise CFError(f"end anchor not unique after line {start + 1} in {path}: {b!r}", ln)
        return (start, hits2[0] + 1)

    # ---- finishing ops --------------------------------------------------
    def _next(self) -> int:
        self._seq += 1
        return self._seq

    def _finish(self) -> None:
        op, extra = self._cur, self._cur_edit
        self._cur = self._cur_edit = None
        if op.kind == "new":
            self._new[op.path] = op.lines
        elif op.kind == "rep":
            s, e = self._resolve(op.path, extra[0], op.lineno)
            self._add_edit(op.path, _Edit(s, e, op.lines, self._next(), op.lineno))
        else:  # ins
            sel, where = extra
            s, e = self._resolve(op.path, sel, op.lineno, allow_zero=(where == "after"))
            if where == "after" and sel[0] == "lines" and sel[1] == 0:
                at = 0
            else:
                at = e if where == "after" else s
            self._add_edit(op.path, _Edit(at, at, op.lines, self._next(), op.lineno))
        self.completed.append(op)

    def _add_edit(self, path: str, ed: _Edit) -> None:
        if path in self._rm:
            raise CFError(f"edit of {path!r}, which this stream also removes", ed.lineno)
        for o in self._edits.get(path, []):
            lo, hi = (o, ed) if (o.start, o.end) <= (ed.start, ed.end) else (ed, o)
            if hi.start < lo.end:
                raise CFError(
                    f"overlapping edits in {path}: lines {lo.start + 1}-{lo.end} (stream line {lo.lineno}) "
                    f"and {hi.start + 1}-{hi.end} (stream line {hi.lineno})", ed.lineno)
        self._edits.setdefault(path, []).append(ed)

    def _apply(self, path: str, edits: list[_Edit]) -> str:
        lines, ends_nl = self._orig[path]
        out: list[str] = []
        pos = 0
        for ed in sorted(edits, key=lambda e: (e.start, e.end, e.seq)):
            out.extend(lines[pos : ed.start])
            out.extend(ed.lines)
            pos = ed.end
        out.extend(lines[pos:])
        return "\n".join(out) + ("\n" if (ends_nl and out) else "")


def decode(stream: str, files: Mapping[str, str] | None = None) -> Result:
    d = Decoder(files)
    d.feed(stream)
    return d.close()


if __name__ == "__main__":  # python decoder.py ROOTDIR < stream  -> writes result files under ROOTDIR
    import os

    root = sys.argv[1]
    orig = {}
    for dp, _, fns in os.walk(root):
        for fn in fns:
            p = os.path.join(dp, fn)
            if fn.endswith((".py", ".md", ".txt", ".json")) and "__pycache__" not in p:
                with open(p, encoding="utf-8") as f:
                    orig[os.path.relpath(p, root)] = f.read()
    try:
        res = decode(sys.stdin.read(), orig)
    except CFError as e:
        print(e, file=sys.stderr)
        raise SystemExit(2)
    for p, t in res.files.items():
        full = os.path.join(root, p)
        os.makedirs(os.path.dirname(full) or ".", exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(t)
    for p in res.deleted:
        os.remove(os.path.join(root, p))
    print(f"wrote {len(res.files)} file(s), deleted {len(res.deleted)}")
