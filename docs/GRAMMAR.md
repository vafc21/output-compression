# CF: compact edit/macro format

Line-oriented. A stream is a sequence of ops. Blank lines between ops are ignored.
Directives start with `%` in column 0 (never valid at the start of a Python line).
Line numbers always refer to the ORIGINAL files, even when several ops edit one file.

## Ops
```
%new PATH            create (or overwrite) a file with the body lines, up to %end
%rep PATH SEL        replace the selected original lines with the body, up to %end (empty body = delete)
%ins PATH after|before SEL   insert the body next to the selected line(s), up to %end
%del PATH SEL        delete the selected lines
%rm PATH             delete a whole file
%end                 closes %new / %rep / %ins
```
SEL (selector) is one of
- `N` or `N-M`: 1-based inclusive line numbers of the original file (`after 0` = very top of file)
- `~text`: the one original line containing `text` (must match exactly one line)
- `~start ~~ end`: from the one line containing `start` to the one line containing `end` at or after it (each must be unique)

## Inside a body
- Plain lines are literal code, exactly as written (indentation included).
- `%cp [PATH] A-B [>N|<N]` copies original lines A..B (default: the file being edited; PATH needed inside %new), optionally indented (>N) or dedented (<N) by N spaces. Use it to move or reuse existing code instead of retyping it.
- `!name arg|arg|...` expands a macro (dictionary below); the expansion is indented like the `!` line. Arguments are separated by `|`.
- Escapes: a literal line that starts with `!` (after indent) is written `!!...`; one that starts with `%` is written `%%...`.

## Errors (decoder rejects, nothing is applied)
unknown op / macro, wrong macro arg count, anchor not found or not unique, line range outside the file,
`%cp` range outside its file, overlapping edits to one file, `%rm` of a file the same program also writes or edits (use `%new` alone to overwrite), missing `%end`, text outside a block.

## Macro dictionary
See `macros.py` (`dictionary_text()`); the benchmark prompt includes it verbatim. Summary:
`!fut` `!imp a,b` `!frm mod|a,b` `!dc Name|f:type;g:type=default[|doc]` `!dcf` (frozen) `!cli desc|name:type:default:help;...`
`!main [fn]` `!guard` `!ptest mod|f,g` `!tparam name|a,b|(1, 2);(3, 4)|assert ...` `!log` `!raises Exc|expr`

## Example
```
%new pkg/models.py
!fut
!frm dataclasses|dataclass,field
!dc Item|sku:str;qty:int=0;tags:list[str]=[]
    def label(self) -> str:
        return f"{self.sku}:{self.qty}"
%end
%rep pkg/util.py ~def old_name
def new_name(x):
%end
%ins pkg/util.py after 12
%cp 3-9 >4
%end
%del pkg/util.py 40-44
```

## Style notes (added when packaging)
- Prefer anchored selectors (`~text`, `~start ~~ end`) over line numbers. Line numbers always mean the original file, and in a long session the model has to recompute them from memory; the comprehension benchmark's compact-only failures are consistent with that (docs/REPORT.md, section 10b). The grammar is unchanged: both selector kinds work.
- Anchors must match exactly one line. Pick text that is unique (a `def` line, a distinctive constant) and keep it short.
- A program may touch several files. Through a Claude Code Write/Edit hook it must touch only that call's file; use the MCP tool or Codex apply_patch for several files (docs/HOOKS.md).
- The decoder is deterministic and applies nothing if any op is invalid. src/output_compression/apply.py adds the file-system layer: path/symlink sandbox, atomic write, unified diff, apply_patch rendering.
