# Design: full Applied Steps for Power Query scripts (Option B)

Date: 2026-12-03. Status: draft, under review. No code written yet.

## Intent
A real query pasted from Power BI Desktop must run, and its Applied Steps list must show and edit each step as
Power BI does. The user chose this over showing the whole script as one step, and asked for no shortcuts.

## How it works today (read in the code)
- A query is a list of step dictionaries. `apply_transformations` runs each one with a hand-written Python version.
- `power_query_m.parse_m_query_script` translates M into those steps. If the translator does not know a library
  call, the whole script becomes one `m_script` step that runs on the M engine (`m_script_step.run_m_script`).
- Many translator refusals never reach that fallback.
- On 56 typical step queries written from memory (not captured from Power BI): the app runs 35, the engine 53.

## Approaches considered
- A. One "Custom M Script" step. Smallest. No per-step view or edit. Not chosen.
- B1. One stored step per binding, each run on its own. Rejected: the value between two steps would pass through
  the app's table storage, which loses M types and cannot hold nested tables, lists or scalar steps.
- B2. Chosen. The script text stays the single source of truth, as in Power BI. The Applied Steps list is a view of
  its `let` bindings. All bindings are evaluated in one M environment; only the shown or loaded result is converted.

## Design
- Stored form is unchanged: `{"op": "m_script", "script", "source_binding"}`. No project format change.
- The list shows one row per binding, named exactly as the binding.
- Selecting a row previews `let <bindings up to that row> in <that row>`. A list, record or single value is shown
  as a simple table. A nested cell is shown as [Table], [List] or [Record] in the preview only.
- A failing step shows its error on that row. Earlier rows still preview.
- Step operations rewrite the script text and keep comments and layout:
  delete, rename, insert, move, formula bar edit. References are rewritten by scope, not by text replace.
- Ribbon actions on a script query append or insert a binding made by the existing M generator (`_step_to_m_call`).
- The settings gear opens the existing dialog when the translator recognises that binding.
- The rules for delete, move and rename are taken from Power BI (REA on its step editing code, then a check in
  Power BI where possible). A rule that cannot be established is refused, not guessed.

## Safety rules (from the earlier review, task 119)
- Refuse a script that uses a name it does not bind.
- Refuse when the real run's column names or types differ from the zero-row types.
- Never replace an existing multi-step query without telling the user.
- A broken script keeps its line and column error.
- Tests that lock the old refusals are changed one by one, with the reason.

## Phases (each passes the full gate before the next)
1. Any translator refusal of a later binding goes to the engine; list rows; per-row preview and error.
2. Delete, rename, formula bar edit, Advanced Editor round trip.
3. Ribbon actions and insert. Each action is tested: the engine result equals the old result, or the difference is
   checked in Power BI.
4. Settings gear and move up/down.

## Non-goals for this design
- No new connectors. `File.Contents`, `Excel.Workbook` and database sources stay refused (separate stage).
- No queries that read other queries or parameters (separate stage).
- Queries the translator already handles keep their current path, results and store-backed speed. Moving every
  query to the engine is a later, separate decision, because it changes results and speed for existing projects.

## Known costs and limits
- Two execution paths remain until the later decision above.

## Review result (task 121): go with changes
These changes replace the matching parts above.

- **Preview** evaluates the whole `let` with `in <row>`, not a prefix. Power BI allows a binding to use a later one.
- **Rows and steps are different things.** The dialog assumes row number equals step number in about 57 places. A
  row model is needed (row to step and binding), and every step action is disabled on binding rows until it is built.
- **Fallback scope** includes the refusals raised after the binding loop (the custom-column type checks), not only
  binding refusals. Corpus: 35 today, 46 with binding refusals, 53 with both.
- **Fallback conditions:** keep line and column errors for broken scripts; confirm before replacing existing steps;
  refuse `any` columns until Power BI's load type is measured. No fallback exists today for projects with parameters
  or query functions, or for append queries.
- **Query rename** must rewrite `Source = #"Old"` inside the stored script.
- **Speed** is not a problem: 4,000 rows took at most 0.13 s per row preview.
- **Source line.** Queries made by Power BI start with `Csv.Document(File.Contents(..))`, `Excel.Workbook(..)`,
  Enter Data or another query. All four starts tried are refused today, before any of this design applies.

### Slices
0. Refuse a script step whose column names or types depend on the data (a live wrong-value bug on `main`).
1. Read-only step list and per-row preview for existing script steps.
2. Wider fallback with the conditions above.
3. Self-contained source (`#table`, Enter Data).
4. Query-rename rewrite; then delete and rename; then ribbon actions and insert; then gear and move.

Static reading of Power BI's editor code (a hint, not a measurement): delete asks for confirmation unless the step
is last; deleting the first step is refused; rename refuses a blank or existing name; delete, insert and move rename
references. Which later references are rewritten is not established.
