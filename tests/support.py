"""Test helpers: a small reference implementation of Codex apply_patch semantics, used to check that
the patch bodies we generate really reproduce the decoder's result."""
from __future__ import annotations


def apply_patch_text(patch: str, files: dict) -> dict:
    """Apply a '*** Begin Patch' body to {path: text}; return the new {path: text}."""
    lines = patch.split("\n")
    assert lines[0] == "*** Begin Patch", lines[0]
    end = max(i for i, l in enumerate(lines) if l == "*** End Patch")
    out = dict(files)
    i = 1
    while i < end:
        head = lines[i]
        if head.startswith("*** Add File: "):
            path = head[len("*** Add File: "):]
            body = []
            i += 1
            while i < end and not lines[i].startswith("*** "):
                assert lines[i].startswith("+"), lines[i]
                body.append(lines[i][1:])
                i += 1
            out[path] = "".join(l + "\n" for l in body)
        elif head.startswith("*** Delete File: "):
            del out[head[len("*** Delete File: "):]]
            i += 1
        elif head.startswith("*** Update File: "):
            path = head[len("*** Update File: "):]
            text = out[path]
            cur = text.split("\n")[:-1] if text.endswith("\n") else text.split("\n")
            i += 1
            pos = 0
            while i < end and not lines[i].startswith("*** "):
                assert lines[i].startswith("@@"), lines[i]
                i += 1
                old, new = [], []
                while i < end and not lines[i].startswith("@@") and not lines[i].startswith("*** "):
                    tag, rest = lines[i][:1], lines[i][1:]
                    if tag == " ":
                        old.append(rest); new.append(rest)
                    elif tag == "-":
                        old.append(rest)
                    elif tag == "+":
                        new.append(rest)
                    else:
                        raise AssertionError(f"bad hunk line {lines[i]!r}")
                    i += 1
                at = next(k for k in range(pos, len(cur) - len(old) + 1) if cur[k:k + len(old)] == old)
                cur[at:at + len(old)] = new
                pos = at + len(new)
            out[path] = "".join(l + "\n" for l in cur)
        else:
            raise AssertionError(f"unexpected patch line {head!r}")
    return out
