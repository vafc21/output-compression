# Compact output protocol: report

> **About this copy (repo note).** This is the research report for the prototype, copied unchanged except for removed machine/login notes and file references that do not exist in this repo. The benchmark measured the compact format with **text-only model calls** (tools off). The hooks, MCP tool and installer packaged in this repo were **not** benchmarked or tried against a live Claude Code or Codex session; they are unit-tested and installer-tested in a throwaway HOME only. Section 10's "B compact, expanded history" arm replaced old replies in the transcript with equivalent patches; a hook cannot rewrite what the model itself sent, so the packaged version instead appends the real diff after each edit (see HOOKS.md). Whether that recovers the accuracy of arm B is untested.

Benchmark measured 2026-11-27 06:56-07:07 UTC; report rewritten from the real data the same day. Every number below comes from the Claude Code CLI JSON of the benchmark runs (the 188 raw JSON files and the benchmark harness stay in the original research folder; this repo keeps the summary tables, CSVs and charts in `results/`). Model: `claude-sonnet-5-5` (from `modelUsage` in every result), through the Claude Code CLI v2.1.323 on a subscription. Nothing here is money spent; dollar figures are list-price ESTIMATES.

## Verdict (plain language)

**Yes, the idea works in this test, and the savings are large against whole-file output, but modest against a good native patch format, and it does not pay in every case.** n = 3 runs per task x method, 5 small Python tasks, one model: a measurement, not a proof.

- **Output tokens (real, from the CLI).** Pooled medians over 15 runs per method: compact **592** tokens, full_file 2,329, concise 2,274, native_patch 977. So compact is **-74.6% vs full_file, -74.0% vs concise prompting, -39.4% vs native_patch** (the native figure includes native's retry calls; counting only native's first attempts, median 909 tokens, compact is -34.9%).
  Per task, compact vs full_file / vs native_patch: t1 boilerplate -2.0% / -2.6%; t2 refactor -52.6% / -74.7%; t3 bug fix -98.5% / -50.6%; t4 algorithm -50.7% / -5.6%; t5 multi-turn -76.7% / -56.6%.
  **Pooled medians hide the spread**: on t1 compact saved almost nothing (the model wrote the boilerplate out nearly in full instead of using macros). The t2 "-74.7% vs native" is inflated because native_patch's t2 replies were rejected and retried (see "Native patch failures"); comparing only native's first attempt (2,085 tokens) compact is **-44.4%**.
- **Prompt overhead (real).** Compact's system prompt (grammar + macro dictionary) adds a constant **+1,489 total input tokens per call vs full_file, +1,449 vs concise, +1,283 vs native_patch** (identical in t1, t3, t4). Total input per run: pooled **+24.8% vs full_file, +23.9% vs concise, +20.6% vs native_patch**; on the small tasks t1 and t4 it is +35% to +47%. (My pre-run estimate of ~1,012 extra tokens assumed 3.5 characters per token; the grammar text really tokenises at about 2.4 characters per token.)
- **Latency (real wall time per run, includes CLI start-up).** Pooled medians: compact **5.9 s**, native_patch 6.4 s, concise 12.0 s, full_file 12.5 s: **-52.6% vs full_file, -50.9% vs concise, -7.9% vs native_patch**. Per task vs native_patch: t1 -2.5%, t2 -72.1%, t3 -11.2%, t4 -0.5%, t5 -34.3%. Latency follows output tokens; the extra input barely shows.
- **Cost (ESTIMATE at list price, subscription so nothing was spent).** Output tokens cost 5x input tokens (Sonnet 5.5: input $2, 5-minute cache write $2.50, 1-hour cache write $4, cache read $0.10, output $10 per million), so removing output tokens outweighs the larger prompt against full_file under every pricing assumption I tried: pooled median **-48.6% (cache split as observed), -47.8% (no caching), -39.2% (every call a cold 1-hour cache write)**. Against native_patch it depends on caching: pooled median **-14.1% observed, +13.5% with no caching, +18.4% cold**. Per task vs native_patch (observed / no-cache): t1 -1.1% / +13.5%; t2 -82.8% / -64.1%; t3 -9.9% / +16.4%; t4 -20.8% / +16.9%; t5 -30.0% / -17.4%. So compact beats native on cost where native's edit is large or fails (t2, t5) and loses or ties on the small edits (t1, t3, t4) unless the extra prompt comes from cache at the cheap read price.
- **Correctness (real).** compact: **15/15 runs passed the tests on the first try, 0 malformed replies**, including the line-number selectors and the 3-turn task. full_file and concise: 15/15, 0 malformed. native_patch: 15/15 passed **after a retry**, but only **10/15 (66.7%) with no retry**; 5 of its 21 first-attempt calls (23.8%) were rejected by my strict applier (all three t2 runs and the first turn of two t5 runs). See "Native patch failures": it is a model/reply problem (a SEARCH line cut off mid-line), not whitespace strictness.
- **Does native patch already capture most of the win?** On small edits, yes: t3 native is -97.0% vs full_file (compact adds -50.6% of the remainder, about 40 tokens) and t4 native is -47.8% (compact adds -5.6%, about 35 tokens). Those are exactly the tasks where compact loses on estimated cost without caching, because ~1,283 extra input tokens cost more than 35-40 output tokens saved. Compact's real extra gain is on multi-site changes (t2) and multi-turn (t5), and in this run its reliability. Pooled over the 5 tasks (one of each, sum of per-task medians): compact output 3,286 vs native 7,518 tokens (-56.3%), but that sum includes native's t2 retries.
- **Is the idea new?** The general idea (model writes less, local code rebuilds the rest) is mainstream: edit formats, fast-apply models, speculative edits. The exact mix here (macro dictionary + copy-by-reference + anchored edits, expanded by a plain local decoder, no model-side changes, measured on billed output tokens) is **not something I found published**; the search was shallow (see Limitations). Prior art and its URLs are below.
- **Biggest caveat for the dollars:** most calls hit Claude Code's prompt cache (details in Limitations), so the "observed" dollar columns are the optimistic end; the "no cache" and "cold 1h write" columns bracket it.

## 1. Key numbers

### 1a. Pooled medians per method
"Run" = one task x method x repetition; all its CLI calls summed (every multi-turn turn and every retry). "Pooled" = median over all 15 runs of a method (5 tasks x 3 reps), which **is dominated by the large tasks (t2, t5)**; per-task numbers are in section 2. Total input = fresh input + cache read + cache write.

| method (15 runs each) | median output tokens | median total input tokens | median wall s | est. $ (observed cache) | est. $ (no cache) | pass, no retry | pass, final | malformed first try | runs needing a retry |
|---|---|---|---|---|---|---|---|---|---|
| full_file | 2,329 | 6,015 | 12.5 | $0.0266 | $0.0372 | 100% | 100% | 0.0% | 0 |
| native_patch | 977 | 6,221 | 6.4 | $0.0159 | $0.0171 | 67% | 100% | 23.8% | 5 |
| concise | 2,274 | 6,055 | 12.0 | $0.0263 | $0.0371 | 100% | 100% | 0.0% | 0 |
| compact | 592 | 7,504 | 5.9 | $0.0137 | $0.0194 | 100% | 100% | 0.0% | 0 |

Compact change, pooled medians (negative = compact is lower):

| compact, change | output tokens | total input tokens | wall latency | API latency | est. $ observed cache | est. $ no cache | est. $ cold 1h cache write |
|---|---|---|---|---|---|---|---|
| vs full_file | -74.6% | +24.8% | -52.6% | -56.7% | -48.6% | -47.8% | -39.2% |
| vs concise | -74.0% | +23.9% | -50.9% | -55.1% | -48.1% | -47.7% | -38.6% |
| vs native_patch | -39.4% | +20.6% | -7.9% | -8.3% | -14.1% | +13.5% | +18.4% |

native_patch change, pooled medians, for reference:

| native_patch, change (pooled medians) | output tokens | total input tokens | wall latency | API latency | est. $ observed cache | est. $ no cache | est. $ cold 1h cache write |
|---|---|---|---|---|---|---|---|
| vs full_file | -58.1% | +3.4% | -48.5% | -52.8% | -40.2% | -54.1% | -48.6% |
| vs concise | -57.0% | +2.7% | -46.7% | -51.0% | -39.6% | -53.9% | -48.1% |

### 1b. One pass over all 5 tasks (sum of the per-task medians)
Less dominated by one big task than the pooled median, but it adds native_patch's t2 retries.

| method | output tokens | total input tokens | wall s | est. $ observed | est. $ no cache | est. $ cold 1h write |
|---|---|---|---|---|---|---|
| full_file | 9,574 | 33,167 | 54.4 | $0.1252 | $0.1621 | $0.2284 |
| native_patch | 7,518 | 46,023 | 53.1 | $0.1377 | $0.1672 | $0.2593 |
| concise | 9,192 | 33,330 | 52.5 | $0.1210 | $0.1586 | $0.2252 |
| compact | 3,286 | 42,014 | 29.2 | $0.0589 | $0.1169 | $0.2009 |

| compact, change | output tokens | total input tokens | wall latency | API latency | est. $ observed cache | est. $ no cache | est. $ cold 1h cache write |
|---|---|---|---|---|---|---|---|
| vs full_file | -65.7% | +26.7% | -46.2% | -53.0% | -52.9% | -27.9% | -12.0% |
| vs concise | -64.3% | +26.1% | -44.3% | -51.0% | -51.3% | -26.3% | -10.8% |
| vs native_patch | -56.3% | -8.7% | -44.9% | -49.6% | -57.2% | -30.1% | -22.5% |

### 1c. Dollar estimate: what is assumed
Prices (Claude Sonnet 5.5, per million tokens; page re-fetched 2026-11-27 07:14 UTC from https://platform.claude.com/docs/en/about-claude/pricing): input $2, 5-minute cache write $2.50, **1-hour cache write $4**, cache read $0.10 (0.05x base for this model), output $10. Stored in `results/pricing.json`. Every cache write in this benchmark was a **1-hour** write (`cache_creation.ephemeral_1h_input_tokens`; 0 tokens in the 5-minute bucket), so the CLI's own `total_cost_usd` uses the $4 rate. Scenarios: *observed* = each call's own fresh / cache-read / 1h-cache-write split (this equals the CLI `total_cost_usd` exactly, asserted for all 89 calls once the cumulative field is handled, see Limitations); *no cache* = every input token at $2; *cold 1h write* = every input token at $4 (a first call with nothing cached); a fully-warm floor (everything at $0.10) is also in `summary.json`.

## 2. Per task (medians of 3 runs; t5 = 3 turns summed)

| task | method | output tokens (all calls) | of which first attempt only (native) | total input tokens | wall s | est. $ observed | est. $ no cache |
|---|---|---|---|---|---|---|---|
| t1 boilerplate | full_file | 971 |  | 3,461 | 6.0 | $0.0119 | $0.0166 |
|  | native_patch | 977 | 977 | 3,667 | 6.1 | $0.0115 | $0.0171 |
|  | concise | 914 |  | 3,501 | 5.5 | $0.0109 | $0.0161 |
|  | compact | 952 |  | 4,950 | 5.9 | $0.0114 | $0.0194 |
| t2 refactor | full_file | 2,449 |  | 6,373 | 12.5 | $0.0266 | $0.0372 |
|  | native_patch | 4,585 | 2,085 | 15,099 | 26.6 | $0.0801 | $0.0760 |
|  | concise | 2,429 |  | 6,413 | 12.2 | $0.0263 | $0.0371 |
|  | compact | 1,160 |  | 7,862 | 7.4 | $0.0138 | $0.0273 |
| t3 bug fix | full_file | 2,624 |  | 6,015 | 12.7 | $0.0282 | $0.0383 |
|  | native_patch | 79 | 79 | 6,221 | 2.5 | $0.0028 | $0.0132 |
|  | concise | 2,527 |  | 6,055 | 12.1 | $0.0273 | $0.0374 |
|  | compact | 39 |  | 7,504 | 2.2 | $0.0025 | $0.0154 |
| t4 algorithm | full_file | 1,201 |  | 3,197 | 7.8 | $0.0137 | $0.0184 |
|  | native_patch | 627 | 627 | 3,403 | 5.6 | $0.0106 | $0.0131 |
|  | concise | 1,048 |  | 3,237 | 7.5 | $0.0126 | $0.0170 |
|  | compact | 592 |  | 4,686 | 5.6 | $0.0084 | $0.0153 |
| t5 multi-turn (3 turns) | full_file | 2,329 |  | 14,121 | 15.4 | $0.0448 | $0.0515 |
|  | native_patch | 1,250 | 909 | 17,633 | 12.3 | $0.0326 | $0.0478 |
|  | concise | 2,274 |  | 14,124 | 15.0 | $0.0439 | $0.0510 |
|  | compact | 543 |  | 17,012 | 8.1 | $0.0228 | $0.0395 |

Compact change by task:

| task | compact change | output tokens | total input | wall latency | est. $ observed | est. $ no cache |
|---|---|---|---|---|---|---|
| t1 boilerplate | vs full_file | -2.0% | +43.0% | -1.5% | -4.1% | +16.8% |
|  | vs native_patch | -2.6% | +35.0% | -2.5% | -1.1% | +13.5% |
| t2 refactor | vs full_file | -52.6% | +23.4% | -40.8% | -48.2% | -26.6% |
|  | vs native_patch | -74.7% | -47.9% | -72.1% | -82.8% | -64.1% |
| t3 bug fix | vs full_file | -98.5% | +24.8% | -82.2% | -91.0% | -59.8% |
|  | vs native_patch | -50.6% | +20.6% | -11.2% | -9.9% | +16.4% |
| t4 algorithm | vs full_file | -50.7% | +46.6% | -28.4% | -38.9% | -16.9% |
|  | vs native_patch | -5.6% | +37.7% | -0.5% | -20.8% | +16.9% |
| t5 multi-turn (3 turns) | vs full_file | -76.7% | +20.5% | -47.6% | -49.0% | -23.4% |
|  | vs native_patch | -56.6% | -3.5% | -34.3% | -30.0% | -17.4% |

native_patch vs full_file by task (shows how much of the win native alone already takes):

| task | native_patch vs full_file: output tokens | total input | wall latency | est. $ observed | est. $ no cache |
|---|---|---|---|---|---|
| t1 boilerplate | +0.6% | +6.0% | +1.0% | -3.0% | +2.8% |
| t2 refactor | +87.2% | +136.9% | +112.5% | +201.0% | +104.2% |
| t3 bug fix | -97.0% | +3.4% | -80.0% | -90.0% | -65.4% |
| t4 algorithm | -47.8% | +6.4% | -28.0% | -22.8% | -29.0% |
| t5 multi-turn (3 turns) | -46.3% | +24.9% | -20.3% | -27.1% | -7.3% |

## 3. Correctness and reliability

All 60 runs ended with passing tests after at most one retry per turn (a retry was only given for a reply that could not be parsed/applied; test failures were never retried). "Pass, no retry" = final tests pass and no retry call in the run. "Malformed" = the reply did not parse/apply.

| task | method | pass, no retry | pass, final | malformed first try | retry calls |
|---|---|---|---|---|---|
| t1 boilerplate | full_file | 100% | 100% | 0.0% | 0 |
|  | native_patch | 100% | 100% | 0.0% | 0 |
|  | concise | 100% | 100% | 0.0% | 0 |
|  | compact | 100% | 100% | 0.0% | 0 |
| t2 refactor | full_file | 100% | 100% | 0.0% | 0 |
|  | native_patch | 0% | 100% | 100.0% | 3 |
|  | concise | 100% | 100% | 0.0% | 0 |
|  | compact | 100% | 100% | 0.0% | 0 |
| t3 bug fix | full_file | 100% | 100% | 0.0% | 0 |
|  | native_patch | 100% | 100% | 0.0% | 0 |
|  | concise | 100% | 100% | 0.0% | 0 |
|  | compact | 100% | 100% | 0.0% | 0 |
| t4 algorithm | full_file | 100% | 100% | 0.0% | 0 |
|  | native_patch | 100% | 100% | 0.0% | 0 |
|  | concise | 100% | 100% | 0.0% | 0 |
|  | compact | 100% | 100% | 0.0% | 0 |
| t5 multi-turn (3 turns) | full_file | 100% | 100% | 0.0% | 0 |
|  | native_patch | 33% | 100% | 22.2% | 2 |
|  | concise | 100% | 100% | 0.0% | 0 |
|  | compact | 100% | 100% | 0.0% | 0 |

compact: 0 malformed replies and 100% first-try passes in 21 calls (15 runs, t5 has 3 turns each): the model used the grammar, including `%rep` line ranges, without a single counting error in these 5 small tasks. That is a good sign for the line-number worry in the research notes (Aider/Cursor reported line-number errors for older models), but n is tiny and the files are 150-300 lines.

## 4. Native patch failures (all 5 first-try rejections investigated)

The strict applier (`bench/formats.py` `apply_search_replace`: SEARCH must match the file text exactly once; one second chance ignoring trailing spaces) rejected the first reply in t2 reps 1, 2, 3 and in t5 reps 1 and 3 (turn 1). I read the raw replies (`results/raw/t2_refactor_native_patch_{1,2,3}.json`, `t5_multiturn_native_patch_{1,3}_t1.json`) and diffed the failing SEARCH blocks against the file.

- **Cause in all 5: the last line of one SEARCH block (and of its REPLACE) is cut off mid-line.** t2 reps 1 and 2: the SEARCH block ends with the text `months[</parameter>` (a stray tool-call-style tag) instead of `months[day...`; those replies also stop there and never include the edits to the call sites, so even a repaired block leaves 3 of 26 tests failing (`NameError: proc_region`). t2 rep 3: the SEARCH ends with `months[`; the real line is `months[f"{day.year:04d}-{day.month:02d}"] += amount * qty`. t5 reps 1 and 3: the SEARCH ends with `class` where the file has `class TaskStore:`. Only t2 reps 1 and 2 are also incomplete replies; in t2 rep 3 the call-site blocks follow, and in both t5 replies (identical 870-character, 345-token replies, thinking 0) both blocks are complete and `class` stands alone in SEARCH and in REPLACE, so those are shortened lines, not cut-off replies. The text the CLI returned is what it is; the JSON says `stop_reason: end_turn`, and I cannot tell from it whether the cut is the model's or the CLI's.
- **It is not whitespace strictness and not a near-miss of indentation.** The block really is wrong/incomplete, and the retry (told the error) produced a correct reply every time (5/5 retries applied and passed). The strict applier was right to reject.
- **Lenient-applier WHAT-IF (offline, not what the benchmark ran; `bench/whatif_lenient.py`, results in `results/whatif_lenient.json`, graded with the real tests):**

| first-try reply | matcher | applied | tests pass | note |
|---|---|---|---|---|
| t2_refactor_native_patch_1 | strict (as run) | no | no | block 3: SEARCH text not found in salesreport/core.py (starts with 'def proc_month(lines:  |
| t2_refactor_native_patch_1 | L1 whitespace-insensitive | no | no | block 3: 0 matches at level 1 |
| t2_refactor_native_patch_1 | L2 +fuzzy>=0.9 | no | no | block 3: 0 matches at level 2 |
| t2_refactor_native_patch_1 | L3 +partial-last-line repair | yes | no | 3 failed, 23 passed in 0.04s |
| t2_refactor_native_patch_2 | strict (as run) | no | no | block 3: SEARCH text not found in salesreport/core.py (starts with 'def proc_month(lines:  |
| t2_refactor_native_patch_2 | L1 whitespace-insensitive | no | no | block 3: 0 matches at level 1 |
| t2_refactor_native_patch_2 | L2 +fuzzy>=0.9 | no | no | block 3: 0 matches at level 2 |
| t2_refactor_native_patch_2 | L3 +partial-last-line repair | yes | no | 3 failed, 23 passed in 0.04s |
| t2_refactor_native_patch_3 | strict (as run) | no | no | block 4: SEARCH text not found in salesreport/core.py (starts with 'def proc_month(lines:  |
| t2_refactor_native_patch_3 | L1 whitespace-insensitive | no | no | block 4: 0 matches at level 1 |
| t2_refactor_native_patch_3 | L2 +fuzzy>=0.9 | no | no | block 4: 0 matches at level 2 |
| t2_refactor_native_patch_3 | L3 +partial-last-line repair | yes | yes |  |
| t5_multiturn_native_patch_1_t1 | strict (as run) | no | no | block 1: SEARCH text not found in todo/store.py (starts with '    tags: list[str] = field( |
| t5_multiturn_native_patch_1_t1 | L1 whitespace-insensitive | no | no | block 1: 0 matches at level 1 |
| t5_multiturn_native_patch_1_t1 | L2 +fuzzy>=0.9 | yes | no | 1 error in 0.11s |
| t5_multiturn_native_patch_1_t1 | L3 +partial-last-line repair | yes | yes |  |
| t5_multiturn_native_patch_3_t1 | strict (as run) | no | no | block 1: SEARCH text not found in todo/store.py (starts with '    tags: list[str] = field( |
| t5_multiturn_native_patch_3_t1 | L1 whitespace-insensitive | no | no | block 1: 0 matches at level 1 |
| t5_multiturn_native_patch_3_t1 | L2 +fuzzy>=0.9 | yes | no | 1 error in 0.11s |
| t5_multiturn_native_patch_3_t1 | L3 +partial-last-line repair | yes | yes |  |

  L1 (whitespace-insensitive line match): rescues 0 of 5. L2 (L1 plus fuzzy window match, ratio >= 0.9): rescues 0 correct ones (the two t5 replies "apply" but leave a broken `class` line and fail to import). L3 (my own targeted repair: extend a SEARCH whose last line is a prefix of the file line, delete the stray tag): t2 rep 3 and both t5 replies then **pass**, t2 reps 1 and 2 apply but still fail because the reply is incomplete. So a lenient applier of the whitespace/fuzzy kind would not have changed the result; a purpose-built partial-line repair would have saved 3 of 5 retries (native first-try pass 10/15 -> 13/15, native t2 would still have 2 retries). I did not benchmark Aider's own matcher; L1-L3 are my implementations. The what-if is a repair of one specific artefact and may not generalise.
- **Honest summary:** native_patch's reliability and its t2 cost/latency numbers in this report include these retries (each retry re-sends the whole prompt plus the failed reply). That is a genuine cost of the method as run here (strict applier + one retry), but the cause was a bad reply, not a harsh applier, and with n=3 I cannot say how often it happens in general. compact never failed.

## 5. Ideal vs actual compression (secondary: upper bound)
"Ideal" = what a perfect writer would emit (hand-written reference solutions through the encoder), **in characters**, from `results/ideal_compression.json`. "Actual" = the model's accepted replies (median of the final reply per turn, summed over a task's turns) in characters, and the CLI's output tokens for the same runs (which include thinking tokens and retries). Chart: `results/chart-ideal-compression.png`.

| task | ideal chars: full / native / compact | actual median reply chars: full / native / compact | compact vs full: ideal chars / actual chars / actual tokens | compact vs native: ideal chars / actual chars / actual tokens |
|---|---|---|---|---|
| t1 boilerplate | 2,553 / 2,583 / 1,921 | 2,542 / 2,426 / 2,445 | -24.8% / -3.8% / -2.0% | -25.6% / +0.8% / -2.6% |
| t2 refactor | 6,142 / 4,390 / 1,078 | 6,134 / 5,020 / 2,637 | -82.4% / -57.0% / -52.6% | -75.4% / -47.5% / -74.7% |
| t3 bug fix | 6,188 / 159 / 83 | 6,457 / 158 / 82 | -98.7% / -98.7% / -98.5% | -47.8% / -48.1% / -50.6% |
| t4 algorithm | 2,001 / 704 / 648 | 2,324 / 870 / 743 | -67.6% / -68.0% / -50.7% | -8.0% / -14.6% / -5.6% |
| t5 multi-turn (3 turns) | 5,897 / 1,860 / 1,279 | 6,262 / 2,253 / 1,467 | -78.3% / -76.6% / -76.7% | -31.2% / -34.9% / -56.6% |

- The model got most of the ideal on t3 (ideal -98.7%, actual -98.7% chars) and t5 (-78.3% ideal, -76.6% actual), a good part on t2 (-82.4% ideal, -57.0% actual: it rewrote the whole helper region with `%rep` rather than using `%cp` copies), and almost none on t1 (-24.8% ideal, -3.8% actual: it wrote the two files out in full instead of using macros; ideal needs exact macro use). The ideal pooled total was -78.0% vs full_file and -48.3% vs native; measured pooled output tokens were -74.6% and -39.4%.
- Ideal share of the win that native patch already captures (characters, pooled 73.6%; t1 -4.7%, t2 34.6%, t3 98.8%, t4 95.9%, t5 87.4%) predicted correctly that native would take most of the win on t3/t4/t5 and little on t1/t2.
- Thinking tokens are inside `output_tokens` and were not controlled (CLI default): in compact runs 1,282 of 9,800 output tokens (13%) were thinking, in full_file 1,136 of 28,683 (4%), so compact's visible reply is shorter than its token count suggests on t2 and t4.
- Pre-run break-even arithmetic (assumed 3.5 chars/token; `summary.json` `break_even_estimate_prerun_assumption_3p5_chars_per_token`): the measured extra input (1,283-1,489 tokens) was larger than assumed (875-1,012). At the measured size the plain-input bar vs native is about 1,283 x 0.2 = 257 output tokens per call; measured savings vs native per call were about 25 (t1), 35 (t4), 40 (t3): below the bar, which matches the +13% to +17% no-cache cost on those tasks. With cache reads the bar drops to about 13 tokens, so they clear it. Where the prompt comes from cache is therefore the deciding factor for small edits.

## Prior art (from docs/PRIOR-ART.md; every URL below was opened by the research lane)

- **Native edit formats already do the "emit only the change" part.** Aider says "whole" is "slow and costly" and the diff format is "efficient" because the model returns only changed parts: https://aider.chat/docs/more/edit-formats.html . OpenAI apply_patch (V4A): https://developers.openai.com/api/docs/guides/tools-apply-patch . Anthropic str_replace tool: https://docs.anthropic.com/en/docs/agents-and-tools/tool-use/text-editor-tool
- **Abbreviated snippet, expanded by a second model:** Cursor https://cursor.com/blog/instant-apply , Morph https://docs.morphllm.com/ , Relace https://www.relace.ai/blog/instant-apply . Relace says deterministic merging of free-form "existing code" markers is ambiguous; an explicit anchor grammar is the proposal's answer, at the price of a stricter format.
- **Closest match: Copy-as-Decode** (copy-line-range + generate grammar with a deterministic resolver): https://arxiv.org/abs/2604.18170 . It differs: it works at the model-serving layer on open models. The arXiv page (https://arxiv.org/abs/2604.18170, fetched 2026-11-27) states the paper was withdrawn by its author (page header: "This paper has been withdrawn by Ziyang Liu"; comment: "The authors have decided to withdraw this version following internal review regarding authorship and contribution agreements"; v2 listed as "(withdrawn)"). Treat its numbers as unreviewed, including the pooled exact match falling from 100% to 15.48% under off-by-one line-span noise.
- **Trained compact edit formats:** AdaEdit/BlockDiff/FuncDiff https://arxiv.org/abs/2604.27296 (reports over 30% lower latency and cost on long-code edits; needs training). Edit-operation prediction https://arxiv.org/abs/2305.11862 .
- **Different thing (speed only, same output text):** speculative decoding https://arxiv.org/abs/2211.17192 , Medusa https://arxiv.org/abs/2401.10774 , EAGLE https://arxiv.org/abs/2401.15077 , OpenAI Predicted Outputs https://developers.openai.com/api/docs/guides/predicted-outputs (rejected tokens still billed). **Grammar decoding** makes output valid, not shorter: Outlines https://arxiv.org/abs/2307.09702 , XGrammar https://arxiv.org/abs/2411.15100 , llguidance https://github.com/guidance-ai/llguidance . **Prompt compression** shrinks input only: LLMLingua https://arxiv.org/abs/2310.05736 .

### Risk evidence: compact formats can lose accuracy
- **Aider** (old models): "GPT is terrible at working with source code line numbers"; dropping the high-level diff prompting gave "a 30-50% increase in editing errors": https://aider.chat/2023/12/21/unified-diffs.html . Plain text formats beat JSON function-call formats: https://aider.chat/docs/benchmarks.html . Our grammar uses line numbers.
- **Cursor:** "Diffs force the model to think in fewer tokens", "Diffs are Out of Distribution", and line numbers are error-prone: https://cursor.com/blog/instant-apply
- **TOON/TRON** (model emits a compact notation, harness parses): "TRON reduces tokens by up to 27% with accuracy within 14pp of the JSON baseline. TOON achieves up to 18% reduction at a similar 9pp accuracy cost, but additionally cascades on multi-turn parsing failures ...": https://arxiv.org/abs/2605.29676 (five open-weight models).
These are older or different models and not our setup. They are reasons to measure, not proof.

## Hooks (from docs/HOOKS-RESEARCH.md; official docs only; docs were read, nothing was run)
- **Claude Code can expand compact tool input before it is applied.** A PreToolUse hook's `updatedInput` "replaces a tool's arguments before it runs", e.g. a Write whose `content` is compact text can be swapped for the expanded content: https://code.claude.com/docs/en/hooks . Billed output tokens stay compact. Caveat from the docs: a hook that times out does not block the call unless `onFailure: "block"` is set, so a broken decoder could let raw compact text through.
- **An MCP tool is the cleanest route:** the model sends the compact program as a tool argument and the server applies it: https://code.claude.com/docs/en/mcp , https://code.claude.com/docs/en/agent-sdk/custom-tools . The tool schema adds input tokens every request (not quantified in the docs).
- **Plain-text replies cannot be truly decoded.** MessageDisplay can change only what is shown; "the transcript and what Claude sees keep the original text". Stop hooks can read the final message (`last_assistant_message`) and run a decoder as a side effect or send the model an error to retry. Output styles and the status line decode nothing: https://code.claude.com/docs/en/output-styles , https://code.claude.com/docs/en/statusline
- **Codex CLI (docs only; not installed here):** PreToolUse can rewrite apply_patch, shell and MCP calls via `updatedInput`; Stop and `notify` see the last message; MCP servers work; PreModelRequest is diagnostic only; no reply-rewrite event found: https://developers.openai.com/codex/hooks (redirects to https://learn.chatgpt.com/docs/hooks) , https://developers.openai.com/codex/mcp (redirects to https://learn.chatgpt.com/docs/extend/mcp), https://developers.openai.com/codex/config-advanced
- No hook can reduce what the model writes. Savings can only come from the model emitting fewer tokens.


## 6. Method and limitations
- **What ran.** 96 CLI calls are in `bench/calls.log`: 2 failed pilot calls (usage 0, before the run), 1 tool-list check (`pilot-tools`), 4 pilot calls (t3 x 4 methods, rep p0, same flags; not in any statistic; their output tokens 39 / 79 / 2,527 / 2,595 for compact / native / concise / full_file are close to the main-run t3 medians 39 / 79 / 2,527 / 2,624), **84 benchmark calls** (4 single-call tasks x 4 methods x 3 reps = 48, plus the multi-turn task 4 methods x 3 reps x 3 turns = 36) and **5 retry calls** (all native_patch). That is 89 calls in the statistics, 60 runs. Counts reconcile exactly with `calls.log` (`results/validation.json`). The 93 result JSONs all have `is_error=false`, `terminal_reason=completed`, `stop_reason=end_turn`, `num_turns=1`, empty `permission_denials`, model `claude-sonnet-5-5` in `modelUsage`. Five random rows were re-read from their raw JSON and matched.
- **Tools were off.** The tool-list check's init event reports `tools: []`, `mcp_servers: []`; every result has `num_turns: 1` and no permission denials, so the model only wrote text. Claude Code still adds its own overhead: that probe, with a one-sentence system prompt and a one-word message, was billed 583 input tokens. All calls used the same flags: `claude -p --model sonnet --output-format json --tools "" --strict-mcp-config --setting-sources "" --system-prompt <method prompt>` (+ `--no-session-persistence` for single-turn, `--resume` for turns 2-3 and the t5 retries). Thinking is the CLI default for all methods.
- **CLI stats are not raw API stats.** Claude Code adds its own system prompt content, formatting and caching around the model call. `total_cost_usd` is a notional list-price figure (the JSON says `costBasis: "list"`); on a subscription it is not money spent.
- **Caching (important for the dollars).** In every one of the 89 calls the CLI reported both cache creation and cache read; fresh (uncached) input was 2-4 tokens per call. Totals over the 89 calls: 317,154 cache-read tokens, 142,278 cache-write tokens, 230 fresh tokens; all writes were 1-hour writes. Every call wrote at least 356 tokens to the cache (median over all 89 calls 801; median 358 for the repeat calls, reps 2-3, of the single-turn tasks, 2,654 for their rep 1), so no call had its whole input served from cache. For the single-turn tasks, calls of repetition 1 had 42% of their input read from cache and 58% newly written; repetitions 2-3, which resend an identical prompt minutes later, had 85% read and 15% written (the system prompt and, on repeats, the whole user prompt, were cache hits). Single-turn calls ran with `--no-session-persistence`, so nothing carries over except the CLI's prefix cache; the 3-turn task resumes its session. List pricing treats these differently: a cache **write** is billed above the base input price (1-hour write $4 vs $2 base; 5-minute write $2.50, which the CLI did not use) and a cache **read** far below it ($0.10). So the more of a method's longer prompt is a cache read, the cheaper its overhead; a cold first call is the worst case. The median of 3 reps leans warm, hence "observed" understates cold cost, and `no cache`/`cold 1h write` bracket it. Rep-1-only sums of the observed estimate over the 5 tasks (the coldest repetition): compact $0.102 vs full_file $0.169, native_patch $0.178 (inflated by t2 retries), concise $0.165; reps 2-3 average: compact $0.058 vs full_file $0.124.
- **Two CLI fields are cumulative in resumed sessions.** For the multi-turn runs (`--resume`, same session id) the CLI JSON's `total_cost_usd` and `duration_api_ms` are running totals for the session (e.g. one t5 run, concise rep 1: 0.0137, 0.0308, 0.0495 USD for turns 1-3, whose own token counts price to 0.0137, 0.0171, 0.0188; in the same session duration_api_ms reads 3,739, 7,567, 12,196 ms while duration_ms is 3,946, 3,992, 4,813 ms per call). The first analysis of these runs (07:07, `analyze.py` as first written) summed those fields per run, which over-counted t5 cost and API latency. Corrected here: `results/runs.csv` keeps the raw fields and adds `api_ms_call` and `cost_usd_call` (the per-call differences, 26 rows), and `analyze.py` uses those; the per-call cost then equals the list-price estimate from the call's own token counts for all 89 calls. Token counts and `duration_ms` are per call and were not affected. Wall time is the harness's own timing of the whole `claude` process.
- **Thinking tokens are inside the output count and not controlled.** `output_tokens` includes thinking tokens (the CLI default was left on for every method). They occurred only on t2 and t4 (compact 1,282 of 9,800 output tokens in total, full_file 1,136 of 28,683, native_patch 2,651 of 22,367, concise 897 of 27,536), so some of the t2/t4 comparisons move with how much the model happened to think; the visible reply is shorter than the token count suggests.
- **Small n, one model, small tasks.** n = 3 per task x method; medians of 3 are fragile; 5 synthetic small Python tasks with fake data (150-300 line files); one model (Sonnet 5.5, the Claude Code alias `sonnet`). The prompts for the compact method were not tuned on real model output before the run and were not changed during it. Reference solutions and the grammar were written by the same lane as the benchmark. Results may not transfer to other models, languages or file sizes. Reps are interleaved with a fixed shuffle of method order; calls ran one at a time.
- **Codex was not benchmarked:** the Codex CLI was not installed on the benchmark machine; nothing was installed or signed in to.
- **Research was shallower than normal:** the web search tool was unavailable, so the research lane used web_fetch on arXiv, Hugging Face and GitHub search pages only. "Not found" means "not found by that method". Some sources were only read in abstract; those are flagged in PRIOR-ART.md.
- **What is not shown:** quality beyond the grading tests (style, extra edits), long files, parallel/streaming behaviour, real hook integration: the hooks, MCP tool and installer in this repo were NOT part of the benchmark (the Hooks section is documentation only; the benchmark made text-only calls with tools off), and whether decoding happens before or after the model's reply is displayed.

## 7. Offline checks (re-run 2026-11-27, ROOT/.venv python)
| check | result |
|---|---|
| `pytest prototype/tests` | 103 passed |
| `pytest bench/test_harness.py` | 7 passed |
| `run.py check-refs` | ALL OK: for all 5 tasks (7 steps) the tests fail on the start repo and pass on the reference |
| `run.py dry` | 28 call-rows, every reference output parsed, applied and passed (tokens 0: checks plumbing, not a model) |
| `build_runs.py` | 96 rows = 96 `calls.log` lines; all raw JSON validated; harness `runs.csv` (89 rows) cross-checked field by field: 0 problems |

## 8. Reproduce
The benchmark harness (`bench/`: run.py, formats.py, analyze.py, task repos, prompts) is not part of this repo; it lives in the original research folder. In short: five small synthetic Python tasks x four output methods x 3 reps, every call through `claude -p --output-format json --tools "" --strict-mcp-config --setting-sources "" --system-prompt <method prompt>` on an existing Claude Code subscription (no API key), then tables from the JSON. `results/runs.csv` and `results/summary.json` in this repo hold the per-call rows and the computed summaries, so the numbers can be re-checked without any model call.

## 9. Files
In this repo: `docs/REPORT.md` (this), `docs/GRAMMAR.md`, `docs/HOOKS.md` (how the shipped hooks work), `docs/HOOKS-RESEARCH.md` (what the vendor docs say), `docs/PRIOR-ART.md`, `results/summary.json`, `results/runs.csv`, `results/pricing.json`, `results/comprehension/{summary.json,runs.csv,probes.csv}`, `results/chart.png`, `results/chart-comprehension.png`. Not included (kept in the research folder): raw per-call JSON, call logs, the benchmark harness, review notes.

## 10. Job 2 (2026-11-27): does compact output hurt the model's knowledge of the code?

**Short answer:** compact output did **not** hurt the model's ability to *answer questions* about the code, but it **did** hurt its ability to *keep editing correctly* over a 5-turn session where it only sees the code once. Re-expanding the history to normal patches fixed that, at no extra output-token cost compared with plain patches but with about +12% input tokens and +15% latency. In this setting compact output saved **no** output tokens compared with plain patches.

**Setup.** Model `claude-sonnet-5-5` via the Claude Code CLI (`claude -p`, no tools, same flags as job 1, subscription, $0 spent). 6 tasks (feature growth, refactor chain, bug-fix chain, data-model change, CLI/config, algorithm), 5 dependent edit turns each. The repo is shown **once**, in turn 1; later turns see only the conversation history (rendered transcript, stateless calls), so the model must track the current code from its own earlier replies. Comprehension probes: 9-10 factual questions (signatures, constants, return values, file locations, renames, existence) after turns 3 and 5, as a separate branch call, strict JSON answers, scored automatically against ground truth computed from the actual working tree. 3 arms x 6 tasks x 3 reps = 54 runs, 407 calls (+22 pilot calls not used in the statistics). Harness: `bench/comprehension/` (SPEC.md, RUN-ME.md). Data: `results/comprehension/` (runs.csv, probes.csv, summary.json, raw/). Chart: `results/chart-comprehension.png`.
- **A compact:** replies in the compact grammar; history keeps them verbatim.
- **B compact, expanded history:** replies in the compact grammar; before the next turn, each earlier reply in history is replaced by the equivalent SEARCH/REPLACE patch generated from what was actually applied (0 full-file fallbacks needed).
- **C native patch:** SEARCH/REPLACE replies; history keeps them verbatim (baseline).

### 10a. Results (18 runs per arm; medians with IQR from summary.json)

| | A compact | B compact + expanded history | C native patch |
|---|---|---|---|
| Probe accuracy, turn 3 (median, min) | 100% (min 90%) | 100% (min 90%) | 100% (min 90%) |
| Probe accuracy, turn 5 (median, min) | 100% (min 90%) | 100% (min 100%) | 100% (min 100%) |
| Probe accuracy, mean of all probe calls | 99.2% | 99.7% | 99.7% |
| Probe answers that could not be scored (code too broken/different to compute truth), of 348 | 29 | 5 | 0 |
| **Edit turns whose tests passed** (of 90) | **77 (85.6%)** | 87 (96.7%) | 88 (97.8%) |
| Final pass (turn-5 tests, of 18 runs) | 15 (83.3%) | 18 (100%) | 17 (94.4%) |
| Malformed first try (of 90 turns) | 8.9% | 12.2% | 11.1% |
| Turns still failing after one retry | 0 | 1 | 0 |
| Output tokens per run (median [IQR]) | 4,881 [4,231-5,353] | 3,972 [3,406-5,223] | 4,154 [2,747-4,383] |
| Output tokens, edit calls only (median) | 3,582 | 3,043 | 3,050 |
| Thinking tokens, all runs summed | 49,386 | 44,394 | 15,029 |
| Total input tokens per run (median) | 47,382 | 47,312 | 42,403 |
| Wall latency per run (median) | 42.6 s | 37.6 s | 32.7 s |
| List-price cost ESTIMATE per run (median) | $0.158 | $0.152 | $0.172 |

Changes vs C (native patch), medians: A output +17.5%, input +11.7%, latency +30.3%, cost estimate -8.5%; B output -4.4%, input +11.6%, latency +15.1%, cost estimate -11.6%. The cost estimate going down while tokens go up comes from the observed cache-read/cache-write split in the CLI JSON (larger, more cacheable prompts); treat it as an estimate, not a saving you can count on.

Paired comparisons of probe accuracy (unit = task x rep, 18 pairs): A vs C mean difference -0.6 points (95% bootstrap CI -1.9 to +0.6; 1 win, 2 losses, 15 ties); B vs C 0.0 (1 win, 1 loss, 16 ties). With so many ties the sign test cannot show anything (p = 1.0). **No measurable comprehension loss on the probes.**

### 10b. What it means
- **Knowledge in the sense of "can it answer questions about the code": not affected.** All three arms answered 99-100% of the questions correctly. Probes were near ceiling for this model and these small repos, so this test cannot see a loss smaller than about 2 points.
- **Knowledge in the sense of "can it keep editing correctly from history": affected.** With compact history, 13 of 90 edit turns failed their tests vs 2 of 90 for plain patches. All 13 failures applied cleanly (not format errors); they were concentrated in 2 of 6 tasks (c1_feature 6, c4_datamodel 7), so the edits were wrong for the actual code state. The model also spent about 3x the thinking tokens (49k vs 15k), consistent with working harder to reconstruct the code from compact history. A likely cause: the compact format uses line numbers of the file *as it was before that reply*, which the model must recompute in its head every turn when it never sees the current file. Compact's 29 unscorable probe answers point the same way (its working trees drifted more often).
- **Expanding the history fixes it.** Arm B passed 87/90 turns and 18/18 final runs, the same as or better than plain patches. Its cost: about +12% input tokens and +15% latency vs plain patches (the grammar stays in the system prompt), with output tokens about equal.
- **The output savings from job 1 do not carry over to this setting.** In job 1 (current files re-sent every turn) compact saved 39% output vs patches. Here, with history-only sessions and small 1-3 line edits, compact produced 17.5% *more* output (more thinking) and B was about equal to patches. So output compression only pays off when the current code is visible, or when the edits are large multi-place changes.

### 10c. Limits
n = 3 reps x 6 tasks per arm, one model, small repos (under ~300 lines), probes near ceiling. CLI usage stats are not raw API stats; thinking was left at the CLI default for all arms; `total_cost_usd` and the dollar column are list-price estimates (subscription, nothing spent). History was rendered as a transcript inside one prompt (stream-json history could not be verified offline), the same for all arms. The pairing of arms is per task x rep; runs of one task are not independent samples of "tasks in general".

### 10d. Reproduce
See `bench/comprehension/RUN-ME.md` (set `OCC_ROOT` to a fresh scratch folder; pilot, then `run_c.py bench --reps 3 --jobs 2`, `run_c.py collect`, `analyze_c.py`). Total calls this run: 429 incl. 22 pilot (cap 500).
