"""Sandbox-safe apply of a CF program, plus normal-form renderings of the result.

A CF program (see docs/GRAMMAR.md) is decoded against the files that already exist under a
workspace root. Nothing is written unless the whole program decodes and every path stays inside
the root. The same plan can then be rendered as

* a unified diff (what the model sees afterwards: "expanded history"),
* an `apply_patch` body (Codex),
* full file content or an old_string / new_string pair (Claude Code Write / Edit).
"""
from __future__ import annotations

import difflib
import os
import posixpath
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .decoder import CFError, decode

__all__ = [
    "ApplyError",
    "CFError",
    "Change",
    "Plan",
    "Workspace",
    "looks_like_cf",
    "unified_diff",
    "to_apply_patch",
    "edit_pair",
    "result_to_unified_diff",
]

MAX_FILE_BYTES = 2_000_000
# Files that can change what later runs execute or hold credentials. A compact program (MCP tool, Codex allow-rewrite)
# must not be a way around the user's own permission prompts for these.
PROTECTED_NAMES = {".claude", ".codex", ".mcp.json", ".ssh", ".github", ".gnupg", ".aws", ".husky", ".vscode",
                   ".devcontainer", ".npmrc", ".netrc", ".pypirc", ".docker", ".kube"}

# First non-blank line of a CF program: a % directive at column 0.
_CF_START = re.compile(r"^%([a-z]+)(?:[ \t]|$)")
_EXACT_WORDS = {"new", "rep", "ins", "del", "rm", "end", "cp"}
_TYPO_TARGETS = ["new", "rep", "ins", "del"]
# Directives that name a file (cp's first token is a path only when it is not a line range).
_PATH_DIRECTIVE = re.compile(r"^%(new|rep|ins|del|rm)[ \t]+(\S+)")
_CP_DIRECTIVE = re.compile(r"^%cp[ \t]+(\S+)")
_RANGE = re.compile(r"^\d+(?:-\d+)?$")


def _umask() -> int:
    m = os.umask(0)
    os.umask(m)
    return m


class ApplyError(Exception):
    """The program cannot be applied safely. Nothing was written."""


def looks_like_cf(text: str) -> bool:
    """True if the first non-blank line is a CF directive (or a one-letter typo of one).

    Ordinary code and normal patches return False. Typos count as CF on purpose: a model that
    meant to send a compact program but mistyped an op must get an error back, not have the raw
    text written into a file. Lines like "%matplotlib inline" or "%run x" are not CF.
    """
    fenced = False
    for line in text.lstrip("\ufeff").splitlines():
        s = line.strip()
        if not s:
            continue
        if not fenced and s.startswith("```"):
            fenced = True      # a program wrapped in a code fence is still a program: answer it with an error
            continue
        m = _CF_START.match(line.lstrip(" \t"))   # indentation does not make it ordinary code
        if not m:
            return False
        word = m.group(1)
        return word in _EXACT_WORDS or bool(difflib.get_close_matches(word, _TYPO_TARGETS, n=1, cutoff=0.66))
    return False


@dataclass
class Change:
    path: str                  # POSIX path relative to the workspace root, as written in the program
    old: str | None            # LF-normalised text before (None = file did not exist)
    new: str | None            # LF-normalised text after (None = file is deleted)
    crlf: bool = False         # the file on disk uses CRLF; keep it that way when writing

    @property
    def changed(self) -> bool:
        return self.old != self.new

    @property
    def kind(self) -> str:
        if self.old is None:
            return "created"
        if self.new is None:
            return "deleted"
        return "modified"

    def _raw(self, text):
        if text is None:
            return None
        return text.replace("\n", "\r\n") if self.crlf else text

    @property
    def old_raw(self) -> str | None:
        return self._raw(self.old)

    @property
    def new_raw(self) -> str | None:
        return self._raw(self.new)


@dataclass
class Plan:
    root: Path
    changes: list = field(default_factory=list)
    ops: int = 0

    @property
    def changed(self) -> list:
        return [c for c in self.changes if c.changed]


class Workspace:
    """A directory tree the model may edit. Paths that leave it are refused."""

    def __init__(self, root):
        self.root = Path(os.path.realpath(root))
        home = Path(os.path.realpath(os.path.expanduser("~")))
        if self.root == Path(self.root.anchor) or self.root == home:
            raise ApplyError(f"refusing to use {str(self.root)!r} as the project directory (it is a filesystem root or your home directory); start the tool inside a project folder")

    # -- paths -----------------------------------------------------------
    def resolve(self, path) -> Path:
        """Real path of *path* (relative to root, or absolute); ApplyError if it leaves the root."""
        p = Path(path)
        if not p.is_absolute():
            p = self.root / p
        real = Path(os.path.realpath(p))   # follows symlinks in every existing component
        if real != self.root and self.root not in real.parents:
            raise ApplyError(f"path escapes the workspace: {str(path)!r}")
        for part in real.relative_to(self.root).parts:
            low = part.casefold()
            if low.startswith(".git"):   # .git, .gitmodules, .gitattributes, .github ...
                raise ApplyError(f"refusing to touch {part}: {str(path)!r}")
            if low in PROTECTED_NAMES or low.startswith(".env"):
                raise ApplyError(
                    f"refusing to write {str(path)!r}: tool/credential config ({part}) is not editable through compact programs; use a normal edit")
        return real

    def rel(self, path) -> str:
        return self.resolve(path).relative_to(self.root).as_posix()

    # -- reading ---------------------------------------------------------
    @staticmethod
    def referenced_paths(program: str) -> list:
        seen: list = []
        for line in program.splitlines():
            m = _PATH_DIRECTIVE.match(line)
            if m:
                cand = m.group(2)
            else:
                m = _CP_DIRECTIVE.match(line)
                if not m or _RANGE.match(m.group(1)):
                    continue
                cand = m.group(1)
            if cand not in seen:
                seen.append(cand)
        return seen

    def _read(self, rel: str):
        real = self.resolve(rel)
        if not real.exists():
            return None
        if not real.is_file():
            raise ApplyError(f"{rel!r} is not a regular file")
        if real.stat().st_size > MAX_FILE_BYTES:
            raise ApplyError(f"{rel!r} is larger than {MAX_FILE_BYTES} bytes")
        try:
            raw = real.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            raise ApplyError(f"{rel!r} is not UTF-8 text") from None
        return raw.replace("\r\n", "\n"), "\r\n" in raw

    # -- plan / apply -----------------------------------------------------
    def plan(self, program: str) -> Plan:
        """Decode *program* against the files under the root. Raises CFError / ApplyError; writes nothing."""
        originals: dict = {}
        crlf: dict = {}
        for rel in self.referenced_paths(program):
            if rel and not rel.startswith("/") and ".." not in rel.split("/") and "\\" not in rel \
                    and posixpath.normpath(rel) != rel:
                raise ApplyError(f"path {rel!r} is not in canonical form (write it as {posixpath.normpath(rel)!r})")
            if rel.startswith("/") or "\\" in rel or ".." in rel.split("/"):
                continue  # the decoder reports these with a line number
            got = self._read(rel)
            if got is not None:
                originals[rel], crlf[rel] = got
        res = decode(program, originals)
        plan = Plan(root=self.root, ops=res.ops)
        for rel, new in sorted(res.files.items()):
            real = self.resolve(rel)  # symlink / .git escape check on every output path
            if real.exists() and not real.is_file():
                raise ApplyError(f"{rel!r} exists and is not a regular file")
            if rel in originals:
                old, cr = originals[rel], crlf[rel]
            else:
                got = self._read(rel)
                old, cr = got if got is not None else (None, False)
            plan.changes.append(Change(rel, old, new, cr))
        for rel in res.deleted:
            self.resolve(rel)
            plan.changes.append(Change(rel, originals[rel], None, crlf.get(rel, False)))
        seen: dict = {}
        for c in plan.changes:   # two different names for one real file (symlink, case-insensitive disk) must not both be edited
            key = str(self.resolve(c.path)).casefold()
            if key in seen and seen[key] != c.path:
                raise ApplyError(f"{seen[key]!r} and {c.path!r} are the same file (symlink or case-insensitive name); name it once")
            seen[key] = c.path
        return plan

    def apply(self, plan: Plan) -> None:
        """Write the plan atomically: files are staged first; on any failure everything is rolled back."""
        todo = plan.changed
        staged: list = []
        saved: dict = {}
        made_dirs: list = []
        committed: list = []
        try:
            for c in todo:
                real = self.resolve(c.path)
                if c.new is None:
                    continue
                for d in reversed([real.parent, *real.parent.parents]):
                    if (d == self.root or self.root in d.parents) and not d.exists():
                        d.mkdir()
                        made_dirs.append(d)
                fd, tmp = tempfile.mkstemp(dir=real.parent, prefix=".oc-", suffix=".tmp")
                with os.fdopen(fd, "wb") as f:
                    f.write(c.new_raw.encode("utf-8"))
                if real.exists():
                    shutil.copymode(real, tmp)
                else:
                    os.chmod(tmp, 0o666 & ~_umask())
                staged.append((real, tmp))
            for real, tmp in staged:
                saved[real] = real.read_bytes() if real.exists() else None
                os.replace(tmp, real)
                committed.append(real)
            for c in todo:
                if c.new is None:
                    real = self.resolve(c.path)
                    saved[real] = real.read_bytes()
                    real.unlink()
                    committed.append(real)
        except Exception as e:
            for _, tmp in staged:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            for real in committed:
                old = saved.get(real)
                try:
                    if old is None:
                        if real.exists():
                            real.unlink()
                    else:
                        real.write_bytes(old)
                except OSError:
                    pass
            for d in reversed(made_dirs):
                try:
                    d.rmdir()
                except OSError:
                    pass
            raise ApplyError(f"could not write files (rolled back): {e}") from e

    def apply_program(self, program: str) -> Plan:
        plan = self.plan(program)
        self.apply(plan)
        return plan


# ---- renderings --------------------------------------------------------------------------

def _lines(text) -> list:
    if text is None or text == "":
        return []
    parts = text.split("\n")
    return parts[:-1] if text.endswith("\n") else parts


def unified_diff(plan: Plan, max_chars=24000) -> str:
    """Unified diff (git-style a/ b/ headers) of every changed file. '' if nothing changed."""
    out: list = []
    for c in plan.changed:
        a = "/dev/null" if c.old is None else f"a/{c.path}"
        b = "/dev/null" if c.new is None else f"b/{c.path}"
        out.extend(difflib.unified_diff(_lines(c.old), _lines(c.new), fromfile=a, tofile=b, lineterm=""))
    text = "\n".join(out)
    if max_chars and len(text) > max_chars:
        cut = text[:max_chars].rsplit("\n", 1)[0]
        dropped = text.count("\n") - cut.count("\n")
        text = f"{cut}\n... [diff truncated: {dropped} more line(s); read the files for the rest]"
    return text


def result_to_unified_diff(originals: dict, result, max_chars=24000) -> str:
    """Unified diff for a decoder Result against originals (no filesystem involved)."""
    plan = Plan(root=Path("."))
    for rel, new in sorted(result.files.items()):
        plan.changes.append(Change(rel, originals.get(rel), new))
    for rel in result.deleted:
        plan.changes.append(Change(rel, originals.get(rel), None))
    return unified_diff(plan, max_chars)


def _hunks(old: list, new: list, ctx: int) -> list:
    """List of (old_lines, new_lines) hunks with ctx lines of context."""
    sm = difflib.SequenceMatcher(None, old, new, autojunk=False)
    out = []
    for group in sm.get_grouped_opcodes(ctx):
        o, n = [], []
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                o.extend(old[i1:i2]); n.extend(old[i1:i2])
            else:
                o.extend(old[i1:i2]); n.extend(new[j1:j2])
        out.append((o, n))
    return out


def _first_match_apply(old: list, hunks: list):
    """Apply hunks the way apply_patch does (each hunk at the first match after the previous one). None if one misses."""
    cur, pos = list(old), 0
    for o, n in hunks:
        at = next((k for k in range(pos, len(cur) - len(o) + 1) if cur[k:k + len(o)] == o), None)
        if at is None:
            return None
        cur[at:at + len(o)] = n
        pos = at + len(n)
    return cur


def to_apply_patch(plan: Plan) -> str:
    """Render the plan as a Codex apply_patch body (*** Begin Patch ... *** End Patch).

    Each update is checked by re-applying its hunks with first-match semantics; context is widened until that
    reproduces the decoder's result (so repetitive code cannot be patched at the wrong place).
    Raises ApplyError for a change apply_patch cannot express (for example only the final newline differs).
    """
    out = ["*** Begin Patch"]
    for c in plan.changed:
        if c.old is None:
            out.append(f"*** Add File: {c.path}")
            out.extend("+" + l for l in _lines(c.new))
        elif c.new is None:
            out.append(f"*** Delete File: {c.path}")
        else:
            old, new = _lines(c.old), _lines(c.new)
            if old == new:
                raise ApplyError(f"{c.path!r}: only the final newline changes; apply_patch cannot express that")
            out.append(f"*** Update File: {c.path}")
            for ctx in (3, 8, 25, 100, max(len(old), len(new)) + 1):
                hunks = _hunks(old, new, ctx)
                if _first_match_apply(old, hunks) == new:
                    break
            else:
                raise ApplyError(f"{c.path!r}: could not build an unambiguous patch")
            for o, n in hunks:
                out.append("@@")
                sm = difflib.SequenceMatcher(None, o, n, autojunk=False)
                for tag, i1, i2, j1, j2 in sm.get_opcodes():
                    if tag == "equal":
                        out.extend(" " + l for l in o[i1:i2])
                    else:
                        out.extend("-" + l for l in o[i1:i2])
                        out.extend("+" + l for l in n[j1:j2])
    out.append("*** End Patch")
    return "\n".join(out) + "\n"


def edit_pair(old: str, new: str):
    """An (old_string, new_string) pair for the Claude Code Edit tool that turns old into new.

    Trims the common leading/trailing lines, then widens the context until old_string occurs
    exactly once in old. Raises ApplyError when no such pair exists (e.g. no change).
    """
    if old == new:
        raise ApplyError("the program does not change the file")
    ol, nl = old.splitlines(True), new.splitlines(True)
    i = 0
    while i < min(len(ol), len(nl)) and ol[i] == nl[i]:
        i += 1
    j = 0
    while j < min(len(ol), len(nl)) - i and ol[len(ol) - 1 - j] == nl[len(nl) - 1 - j]:
        j += 1
    for ctx in range(0, max(len(ol), len(nl)) + 1):
        a, b = max(0, i - ctx), min(len(ol), len(ol) - j + ctx)
        old_s = "".join(ol[a:b])
        new_s = "".join(nl[a : len(nl) - (len(ol) - b)])
        if old_s and old.count(old_s) == 1:
            return old_s, new_s
    raise ApplyError("could not build a unique old_string for the Edit tool; use Write or the apply_compact MCP tool")
