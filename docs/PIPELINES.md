# Content pipelines

> How a content site declares its generate, review and lineage lanes in `zer0.json`, which zer0-CMS reusable workflow runs each, the guardrails the schema holds, and the order in which the fleet's existing lanes move here (ADR 0015).

A content site says *what* it runs in the `pipelines` block of its `zer0.json`; zer0-CMS says *how*, in reusable GitHub Actions workflows the site calls. The decision is [ADR 0015](adr/0015-content-pipelines.md).

```text
zer0.json pipelines ──▶ thin caller (.github/workflows/zer0-<lane>.yml) ──▶ zer0-CMS reusable workflow ──▶ hub claude-run
   what, when, switch       about fifteen lines, paused until armed           the lane's logic              the model call
```

## The block

```json
"pipelines": {
  "generate": [
    { "id": "content-loop", "agent": "loop-writer", "cron": "11 14 * * *",
      "switch": "CONTENT_LOOP_ENABLED", "budgetUsd": 15 }
  ],
  "review": {
    "pullRequest": { "agent": "content-reviewer", "offSwitch": "AI_CONTENT_REVIEW_ENABLED" }
  },
  "lineage": {
    "switch": "ORCHESTRATE_ENABLED", "cron": "30 5 * * *",
    "postContent": ["scripts/build-graph.rb"]
  }
}
```

| Key | What it declares | Runs in |
|---|---|---|
| `generate[]` | A lane that writes content as `agent` (`.claude/agents/<agent>.md` in the site) and opens one pull request per run: `id`, `agent`, `switch` (required), `prompt`, `cron`, `model`, `budgetUsd`, `maxTurns`, `timeoutMinutes`, `description` | `zer0-generate.yml` (planned) |
| `review.pullRequest` | The content review on pull requests: a deterministic tier that always runs and a model tier as `agent`, stopped only when `offSwitch` is `'false'`; `paths`, `budgetUsd` | `zer0-review.yml` |
| `lineage` | An org hub's growth engine: `policy`, `seeds`, `switch` (required), `cron`, and `postContent` commands the hub runs on each member's checkout after Illustrate and before publish | `zer0-lineage.yml` (planned) |

## The review workflow

`zer0-review.yml` replaces each site's `ai-content-review.yml` and `scripts/content-review.rb`. Its deterministic tier is `python -m sites.review SITE --changed` (`content/sites/review.py`), the Ruby script ported check for check and held to its recorded output (`content/tests/sites/test_review.py`); it reads the site's own `.github/config/content_review.yml` and `frontmatter_schema.yml`, so a site keeps its thresholds. Its model tier runs the site's own reviewing agent through the hub's `claude-run`, read-only, as a delta review. Both sticky comments keep their old headers, so open pull requests carry on. A caller:

```yaml
on:
  pull_request:
    paths: ["pages/**/*.md", ".github/config/content_review.yml", ".claude/agents/content-reviewer.md"]
permissions:
  contents: read
  pull-requests: write
  issues: write
jobs:
  review:
    uses: bamr87/zer0-CMS/.github/workflows/zer0-review.yml@main
    with:
      ai-enabled: ${{ vars.AI_CONTENT_REVIEW_ENABLED != 'false' }}
    secrets:
      CLAUDE_CODE_OAUTH_TOKEN: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
```

The off switch stays the caller's repository variable, read in the caller and passed as `ai-enabled`, so `review.pullRequest.offSwitch` names a variable in the site's own repository. Other inputs: `site-path`, `base`, `agent`, `model`, `max-turns`, `budget-usd` and `auth-order` (default `oauth`, as the copies it replaces). A fork's pull request gets the job summary and the `content-review-results` artifact, never a comment.

Distribution is not here: LinkedIn and X keep their `distribution` block and their own reusable workflows ([DISTRIBUTION.md](DISTRIBUTION.md)).

## Guardrails the schema holds

The doctor (`zer0-doctor.yml`, `bin/zer0 doctor`) checks `zer0.json` against `schemas/zer0.schema.json` and reports each break as a `zer0-json-schema` finding.

- A generating lane names a `switch` matching `*_ENABLED`. Its scheduled run does nothing unless the variable is `'true'`; a manual dispatch always runs. The bot token cannot set variables, so no lane arms itself.
- A cron minute is 1 to 59: the top of the hour is when GitHub's scheduler is busiest and drops runs.
- `output` is `pull-request` and nothing else. No key merges, approves or pushes to `main`; an unknown key such as `autoMerge` is refused.
- A run's dollar cap (`budgetUsd`) is at most 25, matching the fleet harness standard's largest cap.
- The review's deterministic tier carries no switch at all, so a paused fleet still checks a person's pull request.
- The lineage block must name its arming switch. Its tick is the one lane that writes members' `main` directly, as the org hubs document, under the `repo-write-<repo>` concurrency group.

## Rollout

Each step is its own change; a site's old workflow is deleted only after its new caller has run green twice.

1. The `pipelines` schema, ADR 0015 and this document.
2. year-of-ai.github.io gets the `zer0.json` and `fleet.manifest.yml` the other sites have.
3. `zer0-review.yml`: the content reviewer copied in zer0-mistakes, ai-world-view and year-of-ai, with its Ruby tier ported to Python (this repository takes no new Ruby) and its model tier on the hub's `claude-run`. Pilot on year-of-ai, then ai-world-view, then zer0-mistakes.
4. `zer0-lineage.yml`: the two org hubs' forked engines merged into one, read from the caller's policy, with the `postContent` hook. Pilot on ai-world-view.
5. `zer0-generate.yml`: one agent-lane runner. bash-365.com's content loop and gardener first, then lifehacker.dev's factory and scouts.
6. Callers rendered from `pipelines` by the extension's lane renderer (`src/core/harness/render.ts`), and a doctor check that fails a caller which no longer matches its block.
7. The studio's Sites area edits the block and opens the configuration pull request; ADR 0013's switch panel flips the variables.

## What stays where it is

- lifehacker.dev's `auto-merge` and `auto-fix`, which hold merge authority, and every repository's CI, release and conformance callers, which the hub's kits own.
- A site's voice: its agents, skills, brand files and seeds.
