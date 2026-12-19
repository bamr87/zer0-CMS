# ADR 0015 — Content pipelines: every site's generate, review and lineage lanes are declared in its `zer0.json` and run by zer0-CMS's reusable workflows

> A content repository declares its content lanes in a `pipelines` block of its `zer0.json`, keeps a thin caller per lane and its own voice files, and zer0-CMS owns the lane logic as reusable GitHub Actions workflows — the pattern `zer0-doctor`, `zer0-linkedin` and `zer0-x` already run — while the bamr87/bamr87 hub keeps the generic AI primitives those workflows call.

- **Status:** proposed 2026-12-18.
- **Inputs:** the maintainer's direction of 2026-12-17 ("organize, harmonize, and consolidate all of the repo's content generation, review, and publication to be managed and configured through zer0-CMS and pushed to github actions for the automated workflows"); an inventory of the five content repositories on 2026-12-17 (bash-365.com, lifehacker.dev, ai-world-view.github.io, year-of-ai.github.io, zer0-mistakes), summarized below; ADR 0013 (content switches); the reusable workflows in `docs/CICD.md`.
- **Where:** `schemas/zer0.schema.json` (`pipelines`, and the definitions `generateLane`, `switchName`, `cron`), [`docs/PIPELINES.md`](../PIPELINES.md), `content/tests/sites/test_doctor.py`.

## Context

Each content repository grew its own lanes. On 2026-12-17 five repositories ran four content systems on two Claude harnesses (claude-code-action with the hub's `claude-auth`, and the hub's `claude-run`), with three switch conventions (arming variables, off switches, an in-tree kill switch). The pull-request content reviewer — `ai-content-review.yml`, `scripts/content-review.rb`, `.claude/agents/content-reviewer.md` and `.github/config/content_review.yml` — existed three times, already drifted; the lineage engine (orchestrate, grow, plant) existed twice, with about 446 differing lines between the two org hubs. Most generation lanes had not run in the two weeks before.

zer0-CMS already runs the other half of the answer: three reusable workflows (`zer0-doctor`, `zer0-linkedin`, `zer0-x`) that a site calls with a short caller, which check out zer0-CMS beside the site and run a platform command that opens no database. The platform itself is not deployed (PLAN H1), so GitHub Actions has to keep running the lanes for now.

## Decision

1. **The site declares, zer0-CMS runs.** A site's content lanes are a `pipelines` block in its `zer0.json`: `generate` (lanes that write and open one pull request), `review` (the pull-request content review) and `lineage` (an org hub's growth engine). The lane logic lives in zer0-CMS as reusable workflows; the site keeps one thin caller per lane, about fifteen lines, and its own voice (`.claude/agents`, skills, brand data).
2. **The hub keeps the primitives.** zer0-CMS's lane workflows call the bamr87/bamr87 hub's `claude-run` (and its auth order) for every model call; they do not add a second runner, model client or credential order. The hub's switch map stays the record of switches (ADR 0013).
3. **The guardrails are in the schema.** A generating lane must name a switch matching `*_ENABLED` (off unless `'true'`; the bot token cannot set variables), a cron minute from 1 to 59, a dollar cap of at most 25 and a pull request as its only output. No key merges, arms a lane or pushes to `main`; the lineage block, whose documented tick writes members' `main` directly under `repo-write-<repo>`, must name its arming switch. A review's model tier has an off switch and its deterministic tier always runs.
4. **Order of work:** the schema and this record; year-of-ai's `zer0.json`; `zer0-review` (the reviewer ported to Python, since this repository takes no new Ruby); `zer0-lineage` (the two engines merged, with a `postContent` hook after Illustrate, first used by year-of-ai's `scripts/build-graph.rb` link graph); `zer0-generate`; callers rendered from `pipelines` with a drift check in the doctor; the studio's Sites area editing the block. A site's old workflow leaves only after its new caller has run green twice. Each step is its own change, in [`docs/PIPELINES.md`](../PIPELINES.md).

## Consequences

- A lane's logic changes in one place and reaches every site on its next run (the callers float on `@main`, as the doctor's do). An upstream bug reaches every site at once too; the review workflow's deterministic tier and each site's own build gate are the net.
- Merge authority stays where it is: lifehacker.dev's `auto-merge` and `auto-fix` are not content lanes and are not moved.
- The `pipelines` block is advisory until the callers exist: the doctor reports a block that breaks the schema as a `zer0-json-schema` warning, not an error. Step 6 makes a caller that disagrees with its block an error.
- Reversing this means deleting the `pipelines` keys from the schema and the callers from the sites; no data lives in the block.

## Enforced by

`schemas/zer0.schema.json` through the doctor (`content/sites/doctor.py` `schema_problems`), and `content/tests/sites/test_doctor.py` `test_the_pipelines_block_holds_the_fleet_guardrails`: a valid block is clean, and a lane without a switch, with a top-of-hour cron, a switch not named `*_ENABLED`, a direct-push output, an `autoMerge` key or a budget over 25, and a lineage block without a switch, each draw a finding.
