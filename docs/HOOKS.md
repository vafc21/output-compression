# How the hooks and the MCP tool work

What this repo ships, what it relies on in the vendors' documentation, and what is *not* verified.
Vendor docs used (nothing else): Claude Code [hooks](https://code.claude.com/docs/en/hooks) and
[MCP](https://code.claude.com/docs/en/mcp); Codex [hooks](https://learn.chatgpt.com/docs/hooks) and
[MCP](https://learn.chatgpt.com/docs/extend/mcp); the MCP stdio transport spec. The longer reading notes from
the research phase are in [HOOKS-RESEARCH.md](HOOKS-RESEARCH.md).

## The idea: expanded history is the default

The model writes a compact CF program (see [GRAMMAR.md](GRAMMAR.md)). Before it touches a file, a local decoder
expands it. What gets written, and what is shown back to the model, is the normal form: real file content, a real
patch, a unified diff. The benchmark found that keeping *only* the compact replies in a long session cost edit
accuracy (77/90 edit turns passing vs 88/90 for plain patches), and that putting normal patches back into the
history recovered it (87/90); see [REPORT.md](REPORT.md) section 10.

**Honest gap.** In the benchmark the history was rewritten. A hook cannot rewrite what the model itself sent: in
Claude Code and Codex the model's own tool call (with the compact program) stays in the transcript. What the hooks
add is the real diff right after the call. Whether that restores the accuracy of the benchmark's rewritten-history arm is
untested.

```mermaid
sequenceDiagram
    participant M as Model
    participant Pre as PreToolUse hook
    participant T as Write / Edit / apply_patch
    participant Post as PostToolUse hook
    M->>Pre: tool call whose input is a CF program
    Pre->>Pre: decode against files under the project dir, sandbox check
    alt not CF
        Pre-->>T: (no output) input untouched
    else CF is fine
        Pre-->>T: updatedInput = expanded content / old+new / apply_patch body
        T->>Post: tool ran
        Post-->>M: unified diff of what really changed
    else malformed or unsafe CF
        Pre-->>M: deny + reason, nothing written
    end
```

## Claude Code (user settings, ~/.claude/settings.json)

| Hook | Matcher | Handler | What it does |
|---|---|---|---|
| PreToolUse | `Write\|Edit` | python -m output_compression.hooks claude-pre (timeout 30, onFailure "block") | If Write content or Edit new_string is CF: decode, return hookSpecificOutput.updatedInput. Otherwise print nothing, exit 0. |
| PostToolUse | `Write\|Edit` | python -m output_compression.hooks claude-post (timeout 30) | Adds the unified diff as hookSpecificOutput.additionalContext; if tool_response is a plain string also sets updatedToolOutput. |

Bash is not hooked. The command is the venv python of the install, so no system site-packages are needed.

Rules the code follows (all from the Claude Code hooks page):
- updatedInput replaces the whole input object, so unchanged fields (file_path, replace_all) are copied over.
- No permissionDecision is returned on a rewrite, so the user's normal permission flow still decides, on the expanded input.
- A deny is a hookSpecificOutput.permissionDecision = "deny" JSON answer with exit code 0. The script also exits 0 when the input is not CF.
- If the Pre script itself crashes or cannot read its input it exits 2, which blocks the call on every Claude Code version (exit 1 would not block on versions before onFailure existed). Consequence: a broken venv blocks every Write and Edit until the installer is re-run or --uninstall is used (uninstall runs on the system python).
- Auto mode: when a hook returns updatedInput without a permissionDecision, the Claude Code docs say auto mode can deny the changed call ("a hook changed this call's input after auto mode reviewed it"); the model can then repeat the call. Not tested here.
- onFailure "block" (Claude Code 2.1.295+) makes a crash or timeout block the call instead of letting raw compact text be written as the file. The installer checks the version and warns (and omits the field) on older versions.
- PostToolUse updatedToolOutput must match the tool's output shape and is ignored for built-in tools otherwise, so it is only used when the result is a plain string. The diff always goes in additionalContext, which has no shape rule.
- The Pre hook hands the diff to the Post hook through a small file named by tool_use_id under ~/.local/share/output-compression/state (override: OUTPUT_COMPRESSION_STATE_DIR); entries older than a day are dropped.

Write vs Edit:
- Write: content = the whole program for one file; the program may only touch the file named in file_path. The hook returns the full expanded file as content.
- Edit: new_string = the program (old_string can be anything). The hook computes a minimal old_string / new_string pair that is unique in the current file. Whether Claude Code validates old_string before or after PreToolUse hooks is not documented, so Write is the safer route (the CLAUDE.md snippet says so).
- Several files, deletes, or no Read first: use the MCP tool.

## Codex (user hooks, ~/.codex/hooks.json)

| Hook | Matcher | What it does |
|---|---|---|
| PreToolUse | apply_patch | tool_input.command is CF -> return permissionDecision "allow" + updatedInput {command: "*** Begin Patch ..."} (a string command field is required for apply_patch). Normal patches pass through. |
| PostToolUse | apply_patch | adds the unified diff as hookSpecificOutput.additionalContext (Codex trims model-visible hook output to roughly 2,500 tokens by default, so the diff is capped at about 9,000 characters). |

Codex notes:
- The Pre hook returns permissionDecision "allow" together with updatedInput, as the docs require. The docs do not say whether "allow" skips the approval prompt; protected paths are refused by the hook itself regardless.
- New or changed hooks must be reviewed and trusted in /hooks before they run.
- The Codex docs say a PreToolUse error, timeout or malformed response can let the tool run, and there is no onFailure field. The script exits 2 when it crashes (which Codex documents as a block), but a timeout or a failure to start (for example a missing venv python) can still let raw CF reach apply_patch, which should reject it as an invalid patch; not verified.
- Whether a Codex model can emit non-patch text into apply_patch at all (some setups constrain that tool's input by grammar) is not documented here and not tested. The Codex path was written from the docs only; Codex was not installed on the build machine.
- Codex MCP: paste integrations/codex/mcp-snippet.toml into config.toml if wanted; the installer does not edit TOML.

## MCP tool apply_compact

Stdio server, newline-delimited JSON-RPC, no dependencies (src/output_compression/mcp_server.py).
Arguments: program (string), dry_run (bool). Applies atomically under the server's working directory
(or OUTPUT_COMPRESSION_ROOT) and returns the summary plus the unified diff as the tool result, which is the cleanest
way to get the normal form back into the model's context. Errors come back as isError results; nothing is written.
Register it for Claude Code with ./install.sh --with-mcp (runs claude mcp add --scope user).

## Safety checks (src/output_compression/apply.py)

- Paths must be relative with no .., and every path (read or written) is resolved with symlinks followed and must stay inside the project directory; anything else is rejected, the whole program is rejected. .git is refused.
- All ops are decoded first; one bad op means nothing is applied. Files are staged then swapped in; a failure while writing rolls everything back.
- Existing files must be UTF-8 text under 2 MB. CRLF files stay CRLF.
- Sensitive paths (.claude, .codex, .mcp.json, .env*, .ssh, .aws, .gnupg, .vscode, .husky, .devcontainer, .npmrc, .netrc, .pypirc, .docker, .kube, and every name starting with .git, compared case-insensitively) are refused for every route, because the MCP tool and the Codex allow-rewrite would otherwise bypass the user's own permission prompts for them. Paths must be in canonical form (no ./ or // or ..).
- Codex patches are verified: each Update hunk is re-applied with first-match semantics and context is widened until it reproduces the decoder's result.
- Detection: the first non-blank line (after an optional code-fence line, ignoring indentation and a BOM) starts with %new, %rep, %ins, %del, %rm, %end, %cp or a one-letter typo of new/rep/ins/del. That is treated as CF, so a typo is answered with an error instead of being written into a file. Consequence: a real file whose first line begins that way (for example a LaTeX comment %new ...) is blocked; put any other line first. Lines like %matplotlib inline are not touched.
