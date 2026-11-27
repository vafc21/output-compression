# output-compression

Let a coding model write **less** when it edits code, and let a small local program put the rest back.

The model emits a compact edit program in a format called **CF** (anchored replace/insert/delete ops, copy-by-reference, a small macro dictionary). A deterministic local decoder expands it and applies it to your files. In the default mode the model's context then gets a **normal diff** of what changed, not the compact program ("expanded history"). It plugs into **Claude Code** and **Codex CLI** through their documented hook extension points, plus an optional MCP tool.

> Private repository. **No license has been chosen** (see [NOTICE](NOTICE)).
> Honest status: the format and decoder were benchmarked; the hooks, MCP tool and installer are new, unit- and installer-tested in a throwaway HOME, and **not yet tried in a live Claude Code or Codex session**. See [What is and is not tested](#what-is-and-is-not-tested).

## Results (from [docs/REPORT.md](docs/REPORT.md))

One model (Claude Sonnet 5.5 through the Claude Code CLI on a subscription, nothing was spent), five small synthetic Python tasks, n = 3 per task and method, text-only calls. A measurement, not a proof. Dollar figures are list-price **estimates**.

| | vs whole-file output | vs native patch-style edits (the fair comparison) |
|---|---|---|
| Output tokens (pooled median) | **592 vs 2,329, -74.6%** | **592 vs 977, -39.4%** (-34.9% counting only the patch method's first attempts) |
| Time | **-52.6%** | **-7.9%** |
| Estimated cost | **about -48%** (-48.6% with the observed cache split; -39.2% if every call were a cold cache write) | **-14.1%** with the observed cache, but **+13.5%** with no caching and +18.4% cold |
| Extra input from the grammar prompt | +1,489 tokens per call | +1,283 tokens per call |

What that means:
- Against rewriting whole files it is a clear win. Against a good native patch format the win is modest and **it can cost more on small edits**: the grammar prompt adds about 1,280-1,490 input tokens per call, which 35-40 saved output tokens do not pay back unless the prompt is served from cache.
- It pays where edits are large or multi-site, and where the current files are visible to the model.
- In **long back-and-forth sessions with tiny edits** (comprehension benchmark, 5 turns, repo shown once) compact saved **no** output: about +17.5% output vs patches.
- **No measurable comprehension loss** when asked questions about the code: about 99% correct for all three arms (99.2% compact, 99.7% expanded history, 99.7% native patch); but 29 of the 348 compact probe answers were too broken to score, against 5 and 0 for the other two, which the report reads as drift. The probes were near ceiling, so a loss smaller than about 2 points could not have been seen.
- **But compact-only history hurt follow-up edits**: 77/90 edit turns passed vs 88/90 for native patches. Putting normal patches back into the history gave **87/90**. That is why **expanded history is the default**.
- Reliability: in the first benchmark compact was never malformed (15/15 first try) while native patches had 5 of 21 first-attempt calls rejected. In the longer comprehension benchmark the picture was different: first-try malformed replies were 8.9% for compact, 12.2% for compact with expanded history and 11.1% for native patches.
- **Not covered:** other models, bigger repos, languages other than Python, and Codex (not benchmarked; the CLI was not installed).

![Benchmark overview: output tokens, input tokens, latency, cost estimate, first-try pass rate, malformed replies](results/chart.png)

![Comprehension benchmark: probe accuracy, final pass rate, malformed replies, tokens, latency, cost estimate](results/chart-comprehension.png)

## How it works

```mermaid
flowchart LR
    M["Model emits compact CF"] --> H{"Hook or MCP tool"}
    H -- "not CF (normal Write / Edit / patch)" --> P["Passed through unchanged"]
    H -- "valid CF" --> D["Local decoder expands it<br/>(path and symlink sandbox)"]
    D --> F["Files updated<br/>(atomic, all or nothing)"]
    F --> X["Unified diff goes back<br/>into the model's context"]
    H -- "malformed or unsafe CF" --> E["Blocked: error to the model,<br/>nothing written"]
```

- **Claude Code:** a PreToolUse hook on Write and Edit swaps the compact input for the expanded one; a PostToolUse hook adds the diff. The hook entry uses `onFailure: "block"` so a crashed decoder cannot let raw compact text be written, but the script itself exits 0 and stays silent for ordinary edits.
- **Codex:** a PreToolUse hook on `apply_patch` rewrites a compact program into a real `*** Begin Patch` body; a PostToolUse hook adds the diff.
- **MCP (optional):** `apply_compact` takes a program, applies it atomically and returns the diff. This is the cleanest route for several files or deletes.
- Details, documented contracts and gaps: [docs/HOOKS.md](docs/HOOKS.md).

## Install

Needs bash and Python 3.10+. Installs for whatever of `claude` / `codex` is on your PATH. User-level config only, no sudo.

```sh
gh repo clone vafc21/output-compression   # placeholder: the private repo does not exist yet
cd output-compression
./install.sh --dry-run     # shows exactly what would change; changes nothing
./install.sh               # installs
```

Options: `--claude-only`, `--codex-only`, `--with-mcp` (also registers the `apply_compact` MCP tool with Claude Code through `claude mcp add --scope user`), `--uninstall`.

What it does:
1. Creates a private venv at `~/.local/share/output-compression/venv` and installs the package there (hooks call that python, not your system one).
2. Merges two hook entries into `~/.claude/settings.json` and/or `~/.codex/hooks.json`, and adds a short marked instruction block to `~/.claude/CLAUDE.md` and/or `~/.codex/AGENTS.md` that teaches the grammar (about 2.5 KB; the benchmark used a longer prompt, so the real input overhead of this snippet is not measured).
3. Honors $CLAUDE_CONFIG_DIR and $CODEX_HOME. Before editing any config file it saves `<file>.bak-output-compression-YYYYMMDD-HHMMSS` next to it. Re-running leaves the config files byte-for-byte unchanged (it does refresh the private venv).

Then restart Claude Code (or open a new session). **Codex:** run `/hooks` and review and trust the new hooks, otherwise Codex skips them.

## Uninstall

```sh
./install.sh --uninstall
```

Removes only the entries this installer added (hook handlers are recognised by `output_compression.hooks` in their command; instruction blocks sit between `output-compression:begin/end` markers), your other settings and hooks stay as they are, files the installer created are deleted if nothing else is in them, the MCP registration is removed if it made one, and `~/.local/share/output-compression` is deleted. Backups are left in place.

## Use

After install nothing changes until the model chooses to send a compact program. The instruction block tells it how and when (and to prefer a plain edit for one-line fixes). A CF program that renames a function by anchor and inserts a method:

```
%rep pkg/util.py ~def old_name
def new_name(x):
%end
%ins pkg/util.py after ~def helper(self)
    def extra(self):
        return 1
%end
```

- **Claude Code:** sent as the full `content` of a Write call for that one file (or via the MCP tool for several files). The hook writes the expanded file and the model then sees the diff.
- **Codex:** sent as the whole `apply_patch` text; may touch several files.
- Anchors (`~text`, `~start ~~ end`) are preferred over line numbers, which drift. Grammar: [docs/GRAMMAR.md](docs/GRAMMAR.md).
- Not CF, not touched: ordinary Write/Edit calls and normal patches pass through exactly as sent.

Use it as a library too: `from output_compression import decode, Workspace`; `Workspace(path).apply_program(text)` applies a program under `path` and returns the plan (`unified_diff(plan)` renders it).

## What is and is not tested

- **Tested (pytest, see below):** the decoder/encoder (the 103 prototype tests, unchanged), path and symlink sandbox, atomic apply and rollback, hook stdin/stdout for Claude Code and Codex (compact -> expanded input, non-CF pass-through, malformed CF blocked and never written, path escape rejected, diff returned afterwards), the MCP server, config merge/uninstall, and the full installer cycle (dry run, install, re-install, uninstall, backups, preserved settings) against a throwaway HOME with stub `claude`/`codex` programs.
- **Not tested:** a real Claude Code or Codex session with these hooks. The hook contracts follow the vendors' documentation, and some details are undocumented (for example whether Edit validates `old_string` before or after PreToolUse hooks; whether a Codex model can send non-patch text to `apply_patch`). Neither the token savings through hooks nor the accuracy effect of "diff after the call" has been measured.
- **Python 3.10+, Linux/macOS shell.** The test run used Python 3.14 on Linux; Windows is not supported by `install.sh`.

## Limits and when not to bother

- Small one-line fixes can cost **more** than a normal edit (grammar prompt overhead). Use a plain edit.
- Savings need the current file contents to be visible to the model; line numbers drift, so prefer anchors.
- **Fail-closed on Claude Code:** the Write/Edit hook is installed with onFailure "block", and the script exits 2 if it crashes. If the venv python ever breaks (for example after a system Python upgrade), every Write and Edit is blocked until you run ./install.sh --uninstall (it uses the system python and does not need the venv) or re-run ./install.sh.
- On Codex the Pre hook answers permissionDecision "allow" (required for a rewrite). The Codex docs do not say whether that skips the approval prompt, so do not rely on Codex asking first.
- Project directory: the tools refuse to run with a filesystem root or your home directory as the project. Symlink aliases of one file in one program are rejected. CRLF handling through Codex apply_patch is untested (lines may end up mixed); a file with any CRLF line is rewritten as all-CRLF.
- A compact program cannot write .git, .claude, .codex, .mcp.json, .env*, .ssh, anything starting with .git (.github, .gitmodules ...), .aws, .gnupg, .vscode, .husky, .devcontainer, .npmrc, .netrc, .pypirc, .docker or .kube paths, or use paths like ./a.py or a//b.py; use a normal edit for those. A program wrapped in a code fence or indented is rejected with an error rather than written.
- A hook cannot rewrite the model's own tool call in the transcript, so the compact program stays in history next to the expanded diff (see [docs/HOOKS.md](docs/HOOKS.md)). The benchmark's good result ("87/90") came from replacing it.
- The macro dictionary is Python-flavoured; the rest of the format is language-neutral.
- A file whose first line starts with `%new`, `%rep`, `%ins`, `%del`, `%rm`, `%end`, `%cp` (or a one-letter typo) is mistaken for CF and blocked; put another line first.
- One model, one language, small repos, n = 3. Treat the numbers as a prototype result.

## Develop

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
.venv/bin/python -m pytest          # unit + hook + installer tests (installer tests take about 30 s)
```

Layout: `src/output_compression/` (decoder, encoder, macros, apply, hooks/, mcp_server, setup_config), `integrations/` (instruction snippets, reference hook entries), `docs/`, `results/` (benchmark summaries and charts; the 188 raw per-call JSON files stay in the research folder), `tests/`.

Docs: [REPORT](docs/REPORT.md) (full write-up and limits) | [GRAMMAR](docs/GRAMMAR.md) | [HOOKS](docs/HOOKS.md) | [HOOKS-RESEARCH](docs/HOOKS-RESEARCH.md) | [PRIOR-ART](docs/PRIOR-ART.md)

## License

None chosen. This is a private repository; all rights reserved until a license is added.
