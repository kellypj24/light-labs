# Guts Man's rebuild loop

```bash
lab guts-man rebuild                 # a night's work: 10 tasks, at most 5 of them to Claude
lab guts-man rebuild --list          # the tasks, done or todo for his current model
lab guts-man rebuild --only <model>  # these models again, recorded or not
lab guts-man rebuild --oracle        # answer with each committed SQL: proves the tasks
lab guts-man scorecard               # what he wrote alone, what each Claude rung settled
just guts-man-install                # the nightly job (02:30)
```

Guts Man (DLN-101) writes dbt models. This loop puts him to work on models the lab
already has, to learn which kinds he writes alone and how far up the others go. It
gathers data only: nothing he writes here is used, and no rule yet lets him work without
review (PJ 2026-12-13). Roll's Dependabot chores are the pattern (docs/roll-chores.md);
the difference is who judges.

## The task

A committed model in `analytics/models/intermediate` or `marts`, with its SQL hidden.

| He reads | From |
|---|---|
| The model's description | its `.yml` |
| Every column it must return, by name | the built model in the lab's database, with the `.yml`'s note on a column where there is one |
| Each upstream model's columns and types | the database and the `.yml` files (`dbt_model.upstream_context`) |

The task text is written by code (`rebuild.tasks`). A model is a task when it reads other
models only (no `source()`), its `.yml` describes it, and it is built with rows in the
database: two empty results are equal whatever the SQL. The category is read from the
committed SQL, the hardest thing it does: json, window, join, aggregate, select (the
`dbt-model` stage's names).

## The judge is code

dbt builds the committed SQL as `ref__<model>` and his candidate as `rebuild__<model>` in
a throwaway copy of the project, on a copy of the lab's database taken at the start of
the run. Both read the same upstream rows. A candidate passes when every flag is true:

| Flag | Means |
|---|---|
| `sql` | the output had SQL in it |
| `refs` | it reads only the task's upstream models: not the model it rebuilds, nothing by schema name |
| `builds` | dbt built it |
| `columns` | same column names as the committed model |
| `rows` | same rows, any order, floats to 6 places |

The committed SQL is built twice before anyone is asked. A model whose two builds differ
(a `ROW_NUMBER` or `ARG_MAX` over ties returns rows in no fixed order) cannot grade a
candidate: it is skipped that night with the reason printed, nothing is recorded, and it
becomes a task once its SQL breaks the tie. Two builds can agree by chance, so a
tie-prone model may still slip through on a given night.

Every build is stored as a table and DuckDB is held to 4 GB (`rebuild.MEMORY`): the run
shares a 16 GB laptop with his loaded model. A committed model that cannot be built in
that is skipped the same way. `int_claude_tool_calls` and `mart_claude_sessions` are:
parsing every transcript takes more than 4 GB. The models that read
`int_claude_tool_calls` are tasks only because it is stored as a table.

A pass needs no Claude call. DuckDB may not read files outside the copy (the sandboxed
profile the `dbt-model` stage uses).

## The ladder

When his candidate fails, the task climbs `haiku > sonnet > opus`. Each rung gets the same
task, the last attempt's SQL and why it failed, and writes the model again; code judges
it the same way. The climb stops at the first pass. A rung Claude could not be reached
for is recorded with its error and the next rung is asked.

What goes to Claude: the task text, the upstream columns, the failed SQL and the dbt
error with single-quoted literals removed (a DuckDB error can quote a value from a row,
and the database is the lab's real one). No rows. Gate source `guts-man/rebuild`.

His model is unloaded after each answer and loads again for the next task: 9 GB of it
beside a 4 GB build put the laptop under memory pressure and the guard stopped the first
run at 6 of 10 tasks.

A night is 10 tasks, at most 5 of them escalated; a task that fails after the fifth is
recorded `capped` with his attempt only, and comes back on a later night, after the
tasks never tried, until it has climbed. The job is a heavy job (`guts-rebuild`): it
refuses a busy machine and stops on heat or memory, and what it did not reach waits for
the next night.

## The record

`var/guts_man/rebuilds.jsonl`, one line per task attempted:

| Field | |
|---|---|
| `target`, `layer`, `category`, `upstream`, `task` | the task as he read it |
| `task_hash`, `reference_hash` | the task text and the committed SQL |
| `spec` | the hash of the spec in the task text, or null |
| `local`, `prompt`, `prompt_hash`, `harness`, `commit` | his model, the versions below, the lab commit |
| `rungs` | per rung: `brain`, `sql`, `raw`, `flags`, `note`, tokens, latency, cost; or `error` |
| `settled` | the brain whose candidate passed, or null |
| `capped` | true when he failed and the night's escalations were spent |

A task is not attempted again until his model, `PROMPT`, `HARNESS`, the task text or the
committed SQL changes: the local models answer the same way every time, so a repeat
measures nothing. With 27 tasks in light-labs the first pass takes three nights; after
that the job finds nothing to do until one of those changes or another repo is added.

`lab guts-man scorecard` reads the latest record per task, per model and `PROMPT`, then
per category: `alone`, settled by each Claude rung, `unsolved` and `capped`. `unsolved`
(opus failed too) points at the task text before it points at him: a description too
thin to write the model from.

## Specs

A task whose record shows sonnet's SQL failing gets a spec, whether or not opus then
settled it: sonnet is the rung meant to settle things, so the text was too thin. At the
end of a run sonnet reads the committed SQL and writes, in words, how the model is built:
grain, joins, filters, each column's rule. At most 3 a night. Gate source
`guts-man/spec`; the SQL is repo code, no rows are sent.

The spec is appended to the task text under "How it is built:", which makes it a new
task: it is attempted on the next run and recorded with the spec's hash in `spec`. The
scorecard counts tasks that carried one, so what he writes from a description and what
he writes from a spec stay apart.

A spec may not carry the answer (`rebuild.leaks`): no code block or Jinja, no
`SELECT ... FROM`, no line of the committed SQL of 30 characters or more. A draft that
does is asked for once more with the reason; a second one is recorded as refused and the
task keeps its plain text. One spec per model and committed SQL: a task that fails with
its spec stays unsolved. Specs are in `var/guts_man/specs.jsonl`.

## Versions

| Number | Covers | Bump when |
|---|---|---|
| `rebuild.PROMPT` | his persona and skills, `builder.model_prompt`, the retry text a Claude rung also reads | any of that text changes |
| `rebuild.HARNESS` | `extract_sql` and the `refs` check | either changes |
| `rebuild.SPEC` | the spec writer's prompt | it changes; every spec is then written again |

Each record carries both and a hash of the prompt text; `tests/test_guts_man_rebuild.py`
pins `PROMPT` and `SPEC` to their hashes. The `dbt-model` stage's 33 fixtures are hand-written models
that are not in `analytics/`, so tuning his prompt on this record does not touch what a
fight measures. Do not tune it on the stage's fixtures.

## Not built

- data-engineering's models (393): next, once this loop has run. ledger is out until PJ
  says otherwise: its schema describes his finances and the ladder would send it up.
- Change tasks ("add a column to this model"): no reference rows to grade against.
- Any rule for work without review. It is set from per-category numbers, as Roll's
  patch tier was.
