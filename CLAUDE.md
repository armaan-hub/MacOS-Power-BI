# Analytics Studio project rules

**Current plan:** docs/plans/2026-12-12-audit-issues-and-plan.md (the audit plan is the authority, user 2026-12-12); work log of record: docs/plans/2026-11-29-pq-store-wiring-plan.md section 13.
Coder routing from Sat 2026-11-21 13:00 +04 (user decision, overrides TEAM_PLAN section 10): Opus plans; Antigravity (wide tasks) or OpenCode (narrow tasks) code while they have tokens, else Haiku; Sonnet heads review and testing with read-only Haiku testers.

## Two-agent workflow (set by the user 2026-10-26)
Antigravity writes the new feature code (until its quota returns on Nov 2, Haiku 5.5 does, as a subagent; see `AGENTS.md`). Claude plans, tests and fixes errors in Antigravity's code. Claude does NOT write
new feature code until the user explicitly says so (and then only for that task). Full rules: `AGENTS.md`. Message board:
`HANDOFF.md`. Read both before starting, check the "Active agent" line, update status and entries when stopping.

## Team structure (set by the user 2026-11-15, all projects)
Opus plans, verifies and merges (never writes code). Haiku writes all code, one coding agent at a time. Sonnet is the head of
review and testing: it writes the test plan and the verdict, and a team of Haiku testers (read-only on code, may run in
parallel) does the testing. Subagents cannot nest, so the main session dispatches the Haiku testers on Sonnet's plan and
passes their reports back to Sonnet. The team runs as a cycle until the task ends: Haiku codes, Sonnet and its testers test and
review, failures go back to Haiku, repeat until Sonnet's verdict is PASS and the gate passes (a second failure on the same item
goes to Sonnet to fix). Full text: ~/.claude/CLAUDE.md.

## Team-Strategist (set by the user 2026-12-12, narrowed the same day, all projects)
Fable is the Team-Strategist. It works only when the user asks for the strategist (or for Fable); it is never used by default.
Fable writes the strategy and the plan for Opus (Team-Planner) and steps away. Opus runs the cycle behind the screen: coder
(Antigravity, then OpenCode, then Haiku) writes the code, Sonnet (Team-Thinker) reviews when the coding is done and reports to
Opus, Opus checks for errors, and this repeats until everything is fixed and the gate passes. Only then, and only when the user
asks, does the finished work go to Fable for the final check. Fable does not watch every step and writes no feature code.
Current plan from the strategist: `docs/plans/2026-12-12-audit-issues-and-plan.md`. Full text: ~/.claude/CLAUDE.md.
Auto-switch tool: `team-run <role> <brief-file> [folder]` (in `~/.local/bin`) starts a headless Claude on the role's model:
planner = Opus, thinker and fixer = Sonnet, coder and tester = Haiku; strategist = Fable is refused unless the user asked.
Opus starts Sonnet reviews with it, so no step needs the main session.

## Parity rule (standing, set by the user 2026-10-21)
Every function or feature we build is compared with Power BI Desktop (Windows VM oracle, `tools/*_oracle_diff.py`, REA)
when it is completed, and from then on it is re-tested on every change so it never has to be worked on again.

- A slice is finished only when: (1) its Power BI answers are saved (`PYTHONPATH=. python tools/parity_check.py --freeze`
  for DAX batteries, `tools/table_oracle_diff.py` for workbooks), (2) the gate passes, (3) it is locked with `--accept`.
- CHAPTER RULE (user decision 2026-12-22, replaces the per-task full gate): a chapter is one stage. The FULL gate
  `PYTHONPATH=. python tools/parity_check.py --tests` (replays every saved Power BI answer, the pytest suite and the real-app
  run) runs ONCE, at the chapter close-out, on fix37, and again only when the user asks for a full check; it must say PARITY
  GATE PASSED. A task does not run it. A task merges on: final Thinker PASS plus the FAST check green (guard tests, the coder
  brief's test command, every tests/ file that imports a changed module, the sweep slice, the named journeys). Only when the
  branch changes engine files (analytics_studio paths with dax, m_, store, import or model in the name) add
  `PYTHONPATH=. python tools/parity_check.py --sample 20` (must say PARITY GATE (SAMPLE) PASSED). Closed chapters are
  re-checked only when a task touches their code. Records say "task check: fast + sample" or "task check: fast", never "gate pass".
- A locked item that stops matching is a regression: fix the code, never edit the saved Power BI answers.
- `PARITY_LEDGER.md` is the status board (locked / pending / differs). Pending items are the work list.
- Test data: `tests/Data/Vat File -Aug 2026.xlsx`, sheet `VAT 5%`, header row 12.
- Use only the iPad (Parallels guest) screen for Power BI; never the main Mac screen; never save the Power BI project.
- Every review of Antigravity's work must also test the new functions in the actual app (real Analytics Studio, via the measure path, offscreen) and
  check the same expressions against Power BI Desktop on the iPad (Parallels guest) screen, and say so in the review summary (set by the user 2026-10-27).
- After each iteration remind the user to run `/compact`.
