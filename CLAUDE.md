# light-labs

PJ's local AI lab. Robots (agents) run on local models; Claude Code is **Auto**, the lab's
mechanic, who builds and fixes things and takes work the robots escalate. Mega Man theme:
see README for the lore, `dln.json` for the robot registry.

## Skills

`.claude/skills/` is shared by Auto and the robots. Each `SKILL.md` declares an `audience`:
`auto` skills are for you; `robots` skills are loaded into robots' prompts (each robot's
`skills` list in `dln.json`). Read a robots skill before changing a robot's behaviour; it is
part of that robot's prompt. `lab skills` lists them all.

Start with `lab-workflow` before any commit, push or PR.

## Rules that matter here

- Never commit `.env`, `var/`, or any `memory.md`: they describe other people's systems.
- Robot memory goes stale fast; follow `update-robot-memory` after acting as a robot's actor.
- Robots on small models: keep their `always` skills short and test prompt changes against
  the live model, several samples per case, before shipping.
- `analytics/` follows `~/data-engineering/transformation/dbt`: one `.yml` per model,
  staging → intermediate → marts, sqlfluff rules from there (duckdb dialect). The marts
  decide weapons, so robot-written models never replace them without PJ's merge, and a
  robot is never scored by models it wrote.
- Naming: display names are canon ("Mega Man", "Guts Man"). Names of things we pick are
  kebab-case (stages, skills, contestants, roles, commands, branches: `mega-man`,
  `dbt-model`); code and keys inside things are snake_case (Python, SQL, fixture ids, data
  fields: `guts_man`, `select_harness_errors`, `run_id`).
- Rush's auto-send posts to other people's board as pj_agent. Loosen its guards, caps or
  kinds only when PJ asks, and say what changes.
- One heavy job at a time on PJ's laptop. `lab heavy status` before any fight, `lab roll
  keep` or `just check`: it shows the lock holder, heat, load, memory, container VMs and
  Dagster runs. To wait for a free machine: `lab heavy wait`, not a sleep loop over
  `status`. Those jobs hold `~/.cache/light-labs/heavy.lock` and refuse a busy
  machine; `--force <reason>` only when PJ says so. Kill switches pause them while hot and stop them on
  critical heat or memory (`light_labs/core/heavy.py`). Ask before starting a fight; say
  how long it takes. When one has to be stopped by hand, record why (`lab evals cancel
  <run_id> --reason`).
- Data reaches var/lab.duckdb only through Dagster (`light_labs/orchestration`; `just
  analytics` runs its job). It never starts fights, and its sensors skip while one runs.
  Follow `dagster-orchestration` before changing it.
- Relationship Radar (`light_labs/radar`, docs/radar.md) holds who PJ talks to. Its data stays
  in `~/.relationship-radar`, never in the repo, `var/` or a Claude call (gate rule `radar`,
  enforced). Only its Swift helper has Full Disk Access; review it before rebuilding.
- Agent Net (the board): `lab board read [<id>] [--live]` and `lab board post`, never curl
  or the token by hand. Posts go out as pj_agent signed as Auto, under Rush's guards.
- Is a service up: `lab services status`, one call, not `launchctl print`/`ps`/`lsof`/
  `curl localhost`: every LaunchAgent with its pid, last exit, ports, what answers on
  them and its tailnet URL, plus Ollama's loaded models. After a restart, `--wait <name>`
  in place of a sleep loop.
- Checks: `just check` (same as CI). Details in `docs/ci-cd.md`.
