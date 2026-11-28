## Compact edits (output-compression)

You may send an edit as a short "CF" program instead of retyping code. A local hook decodes it, writes the real file and shows you the normal diff afterwards. It saves output tokens on multi-line or multi-site changes; for a one-line fix a normal edit is cheaper, so use that.

Format: ops start with % in column 0; body lines are literal code (indentation kept) up to %end.
```
%new PATH                     create/overwrite a file          (body, then %end)
%rep PATH SEL                 replace the selected lines       (body, then %end; empty body deletes)
%ins PATH after|before SEL    insert next to the selection     (body, then %end)
%del PATH SEL                 delete the selected lines
%rm PATH                      delete a file
```
SEL: `~text` = the one line containing text (must be unique) | `~start ~~ end` = from that line to the next unique line containing end | `N` or `N-M` = line numbers of the ORIGINAL file.
Prefer `~anchors` over line numbers; numbers drift after edits and cause wrong or rejected edits. Several ops may edit one file; line numbers always mean the original file, and ops must not overlap.
In bodies: `%cp [PATH] A-B [>N|<N]` copies original lines A-B (indent/dedent by N) instead of retyping; `!name a|b` expands a macro (Python): !fut, !imp a,b, !frm mod|a,b, !dc Name|f:type;g:type=default[|doc], !dcf (frozen), !cli desc|name:type:default:help;..., !main [fn], !guard, !ptest mod|f,g, !tparam name|a,b|(1, 2);(3, 4)|assert ..., !log, !raises Exc|expr. A literal line starting with ! is written !!, one starting with % is written %%.
Any error rejects the whole program and nothing is written; then resend a normal edit.

Example, rename a function (one anchored line) and add a method after another:
```
%rep pkg/util.py ~def old_name
def new_name(x):
%end
%ins pkg/util.py after ~def helper(self)
    def extra(self):
        return 1
%end
```

How to send it in Codex:
- Call apply_patch with the CF program as the whole patch text (the hook rewrites it into a real "*** Begin Patch" body). It may touch several files, create, change and delete them. If the program is wrong, nothing is applied and you are told why; then send a normal apply_patch.
- Normal "*** Begin Patch" patches are passed through unchanged.
- Safety check: after a compact edit you get a note starting "output-compression expanded your compact program". If that note is missing, the hook is not running and the file may now hold the raw % program: rewrite that file with a normal edit and use only normal edits for the rest of the session.
