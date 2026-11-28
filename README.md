# output-compression

**Your AI coding assistant can type less and still make the same code changes.** Usually when Claude Code or Codex edits a file, it types out the code, sometimes the whole file. With this tool it can send a short "change recipe" instead, like "replace this function" or "copy lines 10-20 here". A small program on your computer turns the recipe back into the real change and saves the file. Typing less makes answers come back faster and uses less of your plan or budget. It helps a lot on big edits, a little on small ones, and it can cost a bit more on tiny one-line fixes. It works with **Claude Code** and **Codex**.

> **Honest status:** the recipe format was measured in a benchmark (numbers below). The parts that hook it into Claude Code and Codex are new. They pass unit tests and an installer test in a throwaway home folder, but **nobody has tried them in a real Claude Code or Codex session yet.**

## Install (one line)

```sh
gh repo clone vafc21/output-compression && cd output-compression && ./install.sh
```

- **This repo is private**, so you need a GitHub login that can see it. If `gh` is not signed in yet, run `gh auth login` first. (If you don't have `gh`: https://cli.github.com)
- **No flags needed.** The installer checks your computer first (Python 3.10 or newer, bash), finds Claude Code and/or Codex by itself, backs up every settings file before it changes it, and tests itself at the end. If something is missing, it tells you in plain English how to fix it.
- **Then:** restart Claude Code (or open a new session). If you use Codex, start it, type `/hooks` and trust the new output-compression hooks (Codex skips hooks you have not trusted).
- **That's it.** You don't have to do anything different. The AI decides when a compact edit is worth it and makes normal edits the rest of the time.

| Want to... | Run |
|---|---|
| See what it would change first, changing nothing | `./install.sh --dry-run` |
| Check that it still works | `./install.sh --check` |
| Remove it (only what it added; your other settings stay) | `./install.sh --uninstall` |

Works on Linux and macOS. No sudo.

## Does it help me?

| Your situation | Will it help? |
|---|---|
| The AI often **rewrites whole files** to change a few lines | ✅ **Yes, a lot.** In the benchmark: -74.6% typing, -52.6% time. |
| Your changes touch **many places** (rename across a file, refactors) | ✅ **Yes.** These were the biggest wins against normal patches. |
| The AI already makes small, neat patches | 🟡 **A little.** -39.4% typing, but only -7.9% time, and the cost can go either way. |
| Mostly **one-line fixes** | ❌ **Probably not.** The extra instructions the AI has to read can cost more than the typing it saves. For these it is told to make a normal edit. |
| Long chats with lots of tiny edits, where the AI saw the code only once | ❌ **No savings.** In that test it typed 17.5% *more* than with normal patches. |
| You need something proven in daily use | ⚠️ **Not yet.** Not tried in a live Claude Code or Codex session. |

## The numbers, at a glance

From one benchmark: one model (**Claude Sonnet 5.5** through the Claude Code CLI on a subscription, so nothing was spent), five small Python tasks, each run 3 times (n = 3). It is a measurement, not a proof. Dollar amounts are **estimates at list price**. Codex was not benchmarked. Full write-up: [docs/REPORT.md](docs/REPORT.md).

The three ways the AI could make the same edit:
- **Compact**: this tool's short recipe.
- **Normal patch**: the usual "find this text, replace it with that" edit. This is the fair comparison.
- **Whole file**: retyping the entire file.

| Median per run | Compact | Normal patch | Whole file |
|---|---|---|---|
| **Words the AI has to type** (output tokens) | **592** | 977 | 2,329 |
| **Time to finish** (seconds, incl. start-up) | **5.9** | 6.4 | 12.5 |
| **Got it right on the first try** (runs) | **15/15** | 10/15 | 15/15 |
| **Estimated cost** (list price) | **$0.0137** | $0.0159 | $0.0266 |

"Words the AI has to type" is a friendly name for **output tokens**: the pieces of text the AI generates. They are the slowest and priciest part of a reply.

**Words the AI has to type** (shorter is better)
```
Compact       █████░░░░░░░░░░░░░░░    592
Normal patch  ████████░░░░░░░░░░░░    977   compact: -39.4%
Whole file    ████████████████████  2,329   compact: -74.6%
```

**Time to finish** (shorter is better)
```
Compact       █████████░░░░░░░░░░░   5.9 s
Normal patch  ██████████░░░░░░░░░░   6.4 s   compact: -7.9%
Whole file    ████████████████████  12.5 s   compact: -52.6%
```

**Estimated cost** (shorter is better)
```
Compact       ██████████░░░░░░░░░░  $0.0137
Normal patch  ████████████░░░░░░░░  $0.0159   compact: -14.1% (with caching) / +13.5% (no caching)
Whole file    ████████████████████  $0.0266   compact: -48.6%
```

What the numbers mean:
- **Against retyping whole files it is a clear win:** -74.6% typing, -52.6% time, about -48% estimated cost (-48.6% with caching as it happened, -47.8% with no caching, -39.2% if every call were a cold cache write).
- **Against normal patches the win is modest:** -39.4% typing (-34.9% counting only the patch method's first attempts), -7.9% time. The cost can go either way: -14.1% when the tool's instructions come from the cache, **+13.5% with no caching**, because the AI has to read about 1,283 extra tokens of instructions on every call (1,489 vs whole file).
- **Reliability:** compact got 15/15 right on the first try with no broken replies, while 5 of 21 first attempts with normal patches were rejected. In the longer second benchmark, though, every method had some broken first replies (8.9% compact, 12.2% compact with expanded history, 11.1% normal patches).
- **Understanding the code:** in a second benchmark (5-turn chats, code shown once), the AI answered questions about the code about 99% correctly whichever method it used (the questions were easy for this model, so a loss smaller than about 2 points could not have been seen). But **keeping only the compact recipes in the chat history hurt follow-up edits**:

```
Edit turns that passed their tests (of 90)
Compact, recipes only in history   █████████████████░░░  77/90
Compact + normal diff in history   ███████████████████░  87/90   <- what this tool does by default
Normal patch                       ███████████████████░  88/90
```

That is why, by default, the tool shows the AI a normal diff of what changed right after every compact edit. One difference: the benchmark *replaced* the recipe in the history. A hook cannot do that, so here the recipe stays and the diff is added next to it. Whether that works as well has not been tested.

- **Not covered:** other models, bigger projects, languages other than Python, and Codex.

![Benchmark overview: output tokens, input tokens, latency, cost estimate, first-try pass rate, malformed replies](results/chart.png)

![Comprehension benchmark: probe accuracy, final pass rate, malformed replies, tokens, latency, cost estimate](results/chart-comprehension.png)

## Limits (please read)

- **Tiny edits:** for one-line fixes it can cost *more* than a normal edit. The AI is told to make a normal edit for those.
- **If the tool breaks, your edits keep working.** If its private Python goes missing (for example after a system Python upgrade), or the hook crashes or times out, it steps aside and Claude Code / Codex make normal edits as usual. The catch: if the AI sends a recipe while the hook is not running, Claude Code can save the raw recipe text into the file. The AI is told to watch for this (every real compact edit is followed by an "output-compression expanded..." note) and to redo the file with a normal edit if the note is missing. Run `./install.sh --check` to see whether everything works. A broken recipe is always refused when the hook *is* running, so it is never written into a file.
- **Not tried live:** unit-tested and installer-tested only. No real Claude Code or Codex session has run these hooks yet.
- **The compact recipe stays in the chat history** next to the normal diff. The AI's own message can't be rewritten (see [docs/HOOKS.md](docs/HOOKS.md)).
- **Small benchmark:** one model, one language (Python), small projects, n = 3. Treat the numbers as an early result.

## Words used here

| Word | What it means |
|---|---|
| **Token** | A small piece of text (part of a word, a word, or a symbol). AI usage and limits are counted in tokens. |
| **Output tokens** | The tokens the AI *writes*. Here: "words the AI has to type". They are the slow and expensive part. |
| **Patch / diff** | A short description of a change ("remove this line, add that one") instead of the whole file. |
| **Hook** | A small script that Claude Code or Codex runs automatically before or after the AI uses a tool, such as saving a file. This project uses hooks to expand the recipe. |
| **MCP** | Model Context Protocol: a standard way to give the AI extra tools. This project has an optional one called `apply_compact`. |
| **Context / history** | Everything the AI can "see" in the current chat, including its own earlier messages and tool results. |
| **Claude Code** | Anthropic's AI coding assistant that runs in your terminal. |
| **Codex** | OpenAI's AI coding assistant that runs in your terminal. |
| **CLI** | Command-line interface: a program you run by typing commands in a terminal. |
| **Fail open** | If this tool breaks, it steps aside so your normal edits keep working, instead of blocking them. |

---

## More detail (for the curious)

### Install options

- `--claude-only` / `--codex-only`: set up just one of them (by default it sets up whichever is on your PATH).
- `--with-mcp`: also register the `apply_compact` MCP tool with Claude Code (through `claude mcp add --scope user`).
- `--check` (or `--doctor`): checks the private Python, the hook entries, the instruction blocks, and runs a tiny compact edit through the installed hook in a temporary folder (never your project). Exit 0 if healthy, otherwise a numbered fix list.
- `PYTHON=python3.12 ./install.sh` picks a specific Python. `NO_COLOR=1` turns colors off (they are also off when the output is not a terminal).
- Without `gh`: `git clone` the repo with any login that can see it, then run `./install.sh` inside it.

What the installer does:
1. Creates a private Python environment at `~/.local/share/output-compression/venv` and installs the package there. The hooks use that Python, not your system one.
2. Adds two hook entries to `~/.claude/settings.json` and/or `~/.codex/hooks.json`. It also adds a short, clearly marked instruction block (under 3 KB) to `~/.claude/CLAUDE.md` and/or `~/.codex/AGENTS.md` that teaches the AI the format. The benchmark used a longer prompt, so the real extra input cost of this shorter block has not been measured.
3. Respects `$CLAUDE_CONFIG_DIR` and `$CODEX_HOME`. Before it edits any config file, it saves a copy next to it as `<file>.bak-output-compression-YYYYMMDD-HHMMSS`. Running it again leaves the config files byte-for-byte the same (it does refresh the private environment).

Uninstall removes only this installer's entries. It finds its hook handlers by `output_compression.hooks` in their command and its instruction blocks by the `output-compression:begin/end` markers. Files the installer created are deleted if nothing else is in them, the MCP registration is removed if the installer made one, and `~/.local/share/output-compression` is deleted. Backups are left in place.

### How it works

```mermaid
flowchart LR
    M["Model emits compact CF"] --> H{"Hook or MCP tool"}
    H -- "not CF (normal Write / Edit / patch)" --> P["Passed through unchanged"]
    H -- "valid CF" --> D["Local decoder expands it<br/>(path and symlink sandbox)"]
    D --> F["Files updated<br/>(atomic, all or nothing)"]
    F --> X["Unified diff goes back<br/>into the model's context"]
    H -- "malformed or unsafe CF" --> E["Blocked: error to the model,<br/>nothing written"]
```

The recipe format is called **CF**. A CF program that renames a function by anchor and inserts a method:

```
%rep pkg/util.py ~def old_name
def new_name(x):
%end
%ins pkg/util.py after ~def helper(self)
    def extra(self):
        return 1
%end
```

- **Claude Code:** a PreToolUse hook on Write and Edit swaps the compact input for the expanded one, and a PostToolUse hook adds the diff. The program goes in as the full `content` of a Write call for that one file (or through the MCP tool for several files). The hooks **fail open**: the script always exits 0, and the entry has no `onFailure: "block"`, so a missing Python, a crash or a timeout never blocks an ordinary Write/Edit. A compact program that cannot be applied safely is refused ("deny"), never written. Details and the trade-off: [docs/HOOKS.md](docs/HOOKS.md).
- **Codex:** a PreToolUse hook on `apply_patch` rewrites a compact program into a real `*** Begin Patch` body, and a PostToolUse hook adds the diff. The Pre hook answers `permissionDecision: "allow"` (required for a rewrite). The Codex docs do not say whether that skips the approval prompt, so do not rely on Codex asking first.
- **MCP (optional):** `apply_compact` takes a program, applies it atomically and returns the diff. This is the cleanest route for several files or deletes.
- **Not CF, not touched:** ordinary Write/Edit calls and normal patches pass through exactly as sent. Malformed CF is refused with an error and never written to a file.
- Anchors (`~text`, `~start ~~ end`) are preferred over line numbers, which drift. Grammar: [docs/GRAMMAR.md](docs/GRAMMAR.md). Hook contracts and gaps: [docs/HOOKS.md](docs/HOOKS.md).
- As a library: `from output_compression import decode, Workspace`. `Workspace(path).apply_program(text)` applies a program under `path` and returns the plan (`unified_diff(plan)` renders it).

### What is and is not tested

- **Tested (pytest):** the decoder/encoder (the 103 prototype tests), the path and symlink sandbox, atomic apply and rollback, hook input/output for Claude Code and Codex (compact to expanded input, non-CF pass-through, malformed CF blocked and never written, path escape rejected, diff returned afterwards), the MCP server, config merge/uninstall, fail-open behaviour (crash, unreadable input, missing Python), the `--check` doctor, prerequisite messages, and the full installer cycle (dry run, install, check, re-install, uninstall, backups, preserved settings) against a throwaway HOME with stub `claude`/`codex` programs.
- **Not tested:** a real Claude Code or Codex session with these hooks. The hook contracts follow the vendors' documentation, and some details are undocumented (for example whether Edit validates `old_string` before or after PreToolUse hooks; whether a Codex model can send non-patch text to `apply_patch`). Neither the token savings through hooks nor the accuracy effect of "diff after the call" has been measured.
- Python 3.10+, Linux/macOS shell. The test run used Python 3.14 on Linux. Windows is not supported by `install.sh`.

### Fine print

- On Codex, if the hook times out or cannot start, the raw recipe reaches `apply_patch`, which should reject it as an invalid patch (not verified; see [docs/HOOKS.md](docs/HOOKS.md)). Normal patches are never blocked.
- Savings need the current file contents to be visible to the model. Line numbers drift, so prefer anchors.
- Project directory: the tools refuse to run with a filesystem root or your home directory as the project. Symlink aliases of one file in one program are rejected. CRLF handling through Codex apply_patch is untested (lines may end up mixed), and a file with any CRLF line is rewritten as all-CRLF.
- A compact program cannot write .git, .claude, .codex, .mcp.json, .env*, .ssh, anything starting with .git (.github, .gitmodules ...), .aws, .gnupg, .vscode, .husky, .devcontainer, .npmrc, .netrc, .pypirc, .docker or .kube paths, and it cannot use paths like ./a.py or a//b.py. Use a normal edit for those. A program wrapped in a code fence or indented is rejected with an error rather than written.
- The macro dictionary is Python-flavoured. The rest of the format is language-neutral.
- A file whose first line starts with `%new`, `%rep`, `%ins`, `%del`, `%rm`, `%end`, `%cp` (or a one-letter typo of one) is mistaken for CF and blocked. Put another line first.
- Benchmark details behind the summary above: the "Time" figures are wall time per run including CLI start-up. Most calls hit Claude Code's prompt cache, so the "with caching" dollar figures are the optimistic end. The 5-turn comprehension benchmark is in [docs/REPORT.md](docs/REPORT.md) section 10.

### Develop

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[test]'
.venv/bin/python -m pytest          # unit + hook + installer tests (installer tests take about 30 s)
```

Layout: `src/output_compression/` (decoder, encoder, macros, apply, hooks/, mcp_server, setup_config), `integrations/` (instruction snippets, reference hook entries), `docs/`, `results/` (benchmark summaries and charts; the 188 raw per-call JSON files stay in the research folder), `tests/`.

Docs: [REPORT](docs/REPORT.md) (full write-up and limits) | [GRAMMAR](docs/GRAMMAR.md) | [HOOKS](docs/HOOKS.md) | [HOOKS-RESEARCH](docs/HOOKS-RESEARCH.md) | [PRIOR-ART](docs/PRIOR-ART.md)

## License

[MIT](LICENSE) © 2026 Vladimir Petrosyan
