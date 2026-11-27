# Hooks and extension points: can a local decoder expand compact model output?

Research notes, written 2026-11-27 (UTC). Sources are official docs only (code.claude.com for Claude Code; developers.openai.com, which now redirects to learn.chatgpt.com, and github.com/openai/codex for Codex). I fetched each page with web_fetch and read the full text (long pages through the saved fetch output). Nothing here was tested by running a hook; this is what the docs say. Where the docs are silent I write "not documented".

## Local facts recorded when this was written
- `claude --version` -> `2.1.323 (Claude Code)`
- `which codex` -> no output, exit status 1 (Codex CLI is not installed). That is the reason Codex could not be benchmarked in this job; Nothing was installed or signed in to.

## Short answer
| Question | Claude Code | Codex CLI |
| --- | --- | --- |
| Can a hook rewrite the **arguments of a file-edit/write tool call** before it runs? | **Yes.** PreToolUse `updatedInput` "replaces a tool's arguments before it runs" (Write: file_path, content; Edit: file_path, old_string, new_string, replace_all). | **Yes.** PreToolUse can "block or rewrite the call"; `updatedInput` with `permissionDecision: "allow"`; for apply_patch it "must include a string command field". |
| Can a hook rewrite the assistant's **plain-text reply** so the model/transcript keeps the expanded text? | **No.** MessageDisplay can replace the *displayed* text only; "the transcript and what Claude sees keep the original text". | **Not documented / no such event found** in the hooks page. |
| Can a hook **see** the final reply text and act on it (e.g. run a decoder that writes files)? | **Yes (as a side effect).** Stop hooks receive `last_assistant_message`; MessageDisplay receives the text; both can run any command. Nothing in the docs presents this as a decode feature, and it cannot change what the model sees. | **Yes (as a side effect).** Stop receives `last_assistant_message`; `notify` receives `last-assistant-message`. |
| Can the model **call a local decoder as a tool** with compact text? | **Yes**, via an MCP server (stdio/http/SSE) or an in-process SDK MCP tool. | **Yes**, via MCP servers in config.toml; and Codex has an apply_patch tool whose input a hook can rewrite. |
| Output styles / status line | Instructions only / display only; neither decodes anything. | n/a |

## Claude Code

### Hooks: events (https://code.claude.com/docs/en/hooks)
The docs list these events: SessionStart, Setup, UserPromptSubmit, UserPromptExpansion, PreSkillShellCommand, PreToolUse, PermissionRequest, PermissionDenied, PostToolUse, PostToolUseFailure, PostToolBatch, Notification, **MessageDisplay**, SubagentStart, SubagentStop, TaskCreated, TaskCompleted, **Stop**, StopFailure, TeammateIdle, InstructionsLoaded, ConfigChange, CwdChanged, DirectoryAdded, FileChanged, WorktreeCreate, WorktreeRemove, PreCompact, PostCompact, PreModelSwitch, PostModelSwitch, Elicitation, ElicitationResult, SessionEnd. Handler types: "command", "http", "mcp_tool", "prompt", or "agent". Hooks receive JSON on stdin (command) or as POST body (http).

The docs' own summary of what can be rewritten ("A few events can also rewrite content rather than only allow or block it"):
- **PreToolUse:** "updatedInput directly under hookSpecificOutput replaces a tool's arguments before it runs."
- **PermissionRequest:** updatedInput inside the decision object.
- **PostToolUse:** "updatedToolOutput replaces the tool's result" (what Claude sees; "The tool has already run by the time the hook fires, so any files written ... have already taken effect").
- **UserPromptSubmit:** "can't replace the prompt; it only injects additionalContext alongside it".

### PreToolUse + updatedInput (the supported place to expand compact tool input)
- "PreToolUse hooks can control whether a tool call proceeds ... plus the ability to modify tool input before execution." `updatedInput` "Modifies the tool's input parameters before execution. Replaces the entire input object, so include unchanged fields alongside modified ones. Claude Code evaluates permission rules ... against the input your hook returns, not the input Claude sent." Combine with permissionDecision "allow" to auto-approve, or "ask" to show the modified input to the user.
- The Write tool input is `file_path` + `content`; the Edit tool input is `file_path`, `old_string`, `new_string`, `replace_all` (same page, tool-input tables).
- So a hook *could* receive a Write whose `content` is compact text (macros, copy references) and return an `updatedInput` with the fully expanded content. The model's output tokens are the compact version; the file on disk is the expanded one.
- Caveats from the docs and gaps: (a) the transcript/model context keeps the model's original compact call; whether and how the model later sees the expanded file is not documented, so it would learn the result only by reading the file again or from a PostToolUse `updatedToolOutput`/additionalContext message you craft. (b) A timed-out hook does not block the call unless `onFailure: "block"` is set (needs v2.1.295+); an error in a decoder hook would therefore let the *raw compact text* be written unless configured to block. (c) Whether built-in validation of Edit (e.g. old_string must match the file, file must have been read) runs before or after the hook is not documented in the pages I read. (d) Hook default timeouts: 600 s for command/http/mcp_tool, with lower defaults on a few events.
- Hooks are also available in the Agent SDK (TypeScript and Python) as callbacks; PreToolUse "can block or modify" (https://code.claude.com/docs/en/agent-sdk/hooks).

### Rewriting or decoding the assistant's text reply
- **MessageDisplay** ("While assistant message text is displayed"): the hook gets the text in `delta` and may return `hookSpecificOutput.displayContent` "to replace the delta on screen". The docs say: "MessageDisplay is display-only: the replacement text changes only what is rendered on screen. The transcript and what Claude sees keep the original text, so Claude never sees the replacement, and verbose mode shows the original." "MessageDisplay hooks have no decision control. They can't block the message or change what is stored in the transcript or sent to Claude." Default timeout is 10 seconds. In non-interactive runs, "including Agent SDK queries and claude -p, MessageDisplay runs once per assistant message ... delta holds the entire message." The Agent SDK page lists MessageDisplay as TypeScript SDK only ("No" for Python). So: yes, a local decoder can *show* an expanded version of compact prose to a human; no, it cannot make the expanded text the real reply, and the text the model produced (and was billed for) stays compact in the transcript. A hook that writes the decoded result to a file as a side effect is possible because hooks run arbitrary commands, but that is composition, not a documented decoding feature.
- **Stop / SubagentStop:** receive `last_assistant_message` ("the text content of Claude's final response"). Output: `decision: "block"` with a `reason` makes Claude continue; otherwise nothing replaces the reply. A Stop hook could run a decoder on the last message and, if it is malformed, return `decision: "block"` with the error so the model corrects its output (there is an 8-consecutive-continuation cap, raisable with CLAUDE_CODE_STOP_HOOK_BLOCK_CAP).
- **UserPromptSubmit:** can only add context; cannot rewrite the user prompt. (Irrelevant to output decoding.)
- **PostToolUse:** can replace the tool result Claude sees, not the assistant's text.

### MCP custom tools (the cleanest closed-API route)
- Claude Code connects to MCP servers (`claude mcp add --transport http|sse ...`; stdio also; project `.mcp.json`; `--mcp-config` appears in the docs) (https://code.claude.com/docs/en/mcp). MCP tools appear to hooks as `mcp__<server>__<tool>` (https://code.claude.com/docs/en/hooks, tool-name examples).
- The Agent SDK can register in-process tools: "Define custom tools with the Claude Agent SDK's in-process MCP server so Claude can call your functions" (https://code.claude.com/docs/en/agent-sdk/custom-tools).
- A decoder exposed as, e.g., `apply_compact(program: string)` would receive the model's compact text as an ordinary tool argument and could apply it deterministically to the files, returning errors the model can fix. The model must be persuaded to call it (system prompt/skill instructions). Costs to consider: the tool schema/description counts as input tokens on each request, and tool-call JSON adds its own framing tokens. The docs pages I read do not quantify either (not verified).

### Output styles and status line (not decoding mechanisms)
- **Output styles** (https://code.claude.com/docs/en/output-styles): "a set of instructions that sets Claude's role, tone, and response format for every response in a session." The page says an output style "gives Claude instructions to follow. It doesn't guarantee that something always happens"; for guarantees use a hook. So a style could *teach* the model a compact grammar, but nothing expands it.
- **Status line** (https://code.claude.com/docs/en/statusline): "runs any shell script you configure. It receives JSON session data on stdin and displays whatever your script prints"; "runs locally and does not consume API tokens". It shows a status bar, not message text.
- **Headless / SDK** (https://code.claude.com/docs/en/headless): `claude -p` and the Agent SDK run the same agent loop; hooks (including MessageDisplay, per the hooks page) run in these modes.

### Claude Code: what is and is not possible
Possible (per docs): (1) expand compact Write/Edit input via PreToolUse `updatedInput`; (2) accept compact text through an MCP tool and expand/apply it in the tool server; (3) display-only expansion of reply text via MessageDisplay; (4) act on the final reply text from a Stop hook (side effects, or block with feedback so the model retries); (5) teach the grammar through a system prompt, output style or skill.
Not possible (per docs): rewriting the assistant's reply so the transcript/model sees the expansion (MessageDisplay is display-only); rewriting the user's prompt (UserPromptSubmit only adds context); changing what the model *generates* (no logit or sampling hook; hooks run after generation). Provider billing is unaffected by any hook: output tokens are counted when the model writes the compact form.

## Codex CLI

### Hooks (https://developers.openai.com/codex/hooks, which redirected to https://learn.chatgpt.com/docs/hooks)
- "Hooks are an extensibility framework for Codex. They let you run scripts or MCP tools during the agentic loop." Events: during a turn PreToolUse, PermissionRequest, PostToolUse, PreCompact, PostCompact, UserPromptSubmit, SubagentStop, Stop; per model request PreModelRequest, PostModelRequest; Interrupt; SessionStart, SubagentStart; SessionEnd. Configured in hooks.json or inline under [hooks] in config.toml; "Non-managed hooks must be reviewed and trusted before they run." "command and mcp_tool handlers are supported. prompt and agent handlers are parsed but skipped."
- **PreToolUse can rewrite a call:** "PreToolUse and PostToolUse can observe more than shell and MCP calls ... for PreToolUse, block or rewrite the call." The table lists apply_patch (matchable as apply_patch, Edit or Write), shell commands (Bash), MCP tools and other local function tools. Rewrite format: "To rewrite a supported tool call without blocking, return permissionDecision: "allow" with updatedInput". "For Bash commands and apply_patch, updatedInput must include a string command field. For MCP and other local function tools, updatedInput is the replacement arguments object. Return updatedInput only with permissionDecision: "allow"". The docs also warn: "Treat tool hooks as a useful guardrail, not a complete enforcement boundary", and "A PreToolUse error, timeout, or malformed response can let the tool run." Hosted tools (e.g. WebSearch) do not go through hooks.
- **Stop:** receives `last_assistant_message` ("Latest assistant message text, if available"); returning `{"decision":"block","reason":...}` keeps Codex going. No documented way to replace the reply.
- **PreModelRequest / PostModelRequest:** "Hook output is diagnostic only. It can't change the model's context or block a request." PostModelRequest carries `token_usage` "when available" (useful for measurement, not for rewriting).
- I found no Codex hook event equivalent to Claude Code's MessageDisplay in this page.

### config.toml, notify, MCP, apply_patch
- **notify** (https://developers.openai.com/codex/config-advanced): "trigger an external program whenever Codex emits supported events (currently only agent-turn-complete)"; the program gets one JSON argument with fields including `last-assistant-message`. Observation only.
- **MCP** (https://developers.openai.com/codex/mcp): MCP config lives in `~/.codex/config.toml` or project `.codex/config.toml`; "Configure each MCP server with a [mcp_servers.<server-name>] table"; `codex mcp add` exists. So a local decoder can be an MCP tool the model calls with compact text.
- **apply_patch:** hooks treat it as a tool whose input is a string `command` (the patch text), so a PreToolUse hook could expand a compact patch into a real patch before it is applied. (The OpenAI API-side description of apply_patch/V4A is in https://developers.openai.com/api/docs/guides/tools-apply-patch; that page is about the Responses API, where your own code applies the patch.)
- Config reference: https://developers.openai.com/codex/config-reference (opened; it is a settings index, nothing further relevant was extracted).
- Repo front page: https://github.com/openai/codex ("Codex CLI is a coding agent from OpenAI that runs locally on your computer.").

### Codex: what is and is not possible (per docs)
Possible: rewrite apply_patch/Bash/MCP tool input in PreToolUse via updatedInput; expose a decoder as an MCP tool; read the final message in Stop/notify for side effects or retry feedback. Not documented: any way to rewrite the assistant's text reply; any hook that changes the model's context at request time (PreModelRequest is diagnostic only). Codex was not installed and not benchmarked here.

## Practical reading for this project
- The only documented points where compact output can become the real file content are **tool-call boundaries**: PreToolUse `updatedInput` on Write/Edit (Claude Code) or apply_patch (Codex), or an MCP tool that takes the compact program. A compact *prose reply* can be decoded only for display (Claude Code MessageDisplay) or by a side-effect hook.
- Because hooks and MCP tools run after the model finishes writing, they cannot reduce what the model emits; savings come only from the model emitting fewer tokens in the compact form.
- Hooks in the benchmark lane are not needed: the benchmark harness can decode model text itself. This document only answers whether the same decoder could sit inside a real Claude Code / Codex workflow.
