# The reputation demo — a Google Business Profile, simulated, end to end

> One command that runs the reputation app (ADR 0014) the way a business would use it — connect, read the reviews, let the agent draft, edit, approve, post, measure, edit the profile — against a simulated Business Profile, and screenshots every step.

```bash
cd web && npm run build && cd ..                                   # the studio the platform serves
node verify/demos/reputation/run.mjs                              # recorded: no model, the same every run
node verify/demos/reputation/run.mjs --model live                 # live: the platform's claude_code provider, recorded as it goes
node verify/demos/reputation/run.mjs --python content/.venv/bin/python --headed --keep
node verify/demos/reputation/run.mjs --scenario restaurant         # the same story for a fictional restaurant
```

It writes `test/evidence/reputation-demo/` (or `test/evidence/reputation-demo-<scenario>/`): twenty screenshots, `report.json` (each step and how long it took, console errors) and `capture.json` (`manage.py reputation_demo capture`: each review, the agent's reading, its draft beside the text a person posted, the insights, how each draft was generated).

## What runs

| Piece | Where | What it is |
|---|---|---|
| The simulated Business Profile | `python -m reputation.simulator` on `127.0.0.1:8765` (`content/reputation/simulator/`) | The OAuth consent screen and token endpoint and the declared Business Profile calls, answered as Google answers them, for a fictional business (`demo.json`); a public page with a form a customer posts a review through; `/calls`, every API call the platform made |
| The platform | `manage.py runserver 127.0.0.1:8077` on a fresh SQLite database in a temporary folder | This branch's code with `ZER0_GBP_SIMULATOR` (its Google client goes to the simulator, which must be this machine), `ZER0_GBP_PUBLISH=1`, tasks run in the request that queued them (`CELERY_TASK_ALWAYS_EAGER`, as the verify kit runs it) |
| The events service | `manage.py reputation_demo deliver` | Hands the new-review events to their consumer in-process, as `consume_events` would from Redis: the agent drafts for each new review |
| The model | `--model recorded` (default): `verify/recordings/reputation/`; `--model live`: `LLM_BACKEND=claude_code` with `ZER0_LLM_RECORD=1` | One recording per review and kind of run (`review-<id>-draft`, `review-<id>-read`), so a live run once makes a demo anyone replays exactly |
| The person | Playwright (the hub's `@playwright/test` and its Chromium) | Signs in as the demo's `editor`, who holds `reputation.change_profile` and `reputation.respond_review` |

## The scenarios

| `--scenario` | The business (`content/reputation/simulator/<name>.json`) | What its reviews exercise |
|---|---|---|
| `demo` (default) | Quillfeather Plumbing & Heating, a fictional plumber | a missed appointment, a surprise diagnostic fee, a customer's address and phone, a review in Spanish |
| `restaurant` | Larkhollow Kitchen, a fictional neighborhood restaurant | a late, cold delivery, a guest's peanut-allergy question with their phone and address, an undisclosed service charge, noise, a party, catering, a review in Spanish |

Each file's `story` block names the review that plays each part below (the service failure, the injection, the private details, the praise, the old complaint, the two for the website) and the profile description the person proposes, so the harness plays any scenario the same way. Screenshots 11 to 15 are named from the story (`11-review-<shot>-drafted.png`).

## The story it plays

1. The business as customers see it: six older reviews, one answered.
2. Connect the profile through the simulated consent screen; the code is exchanged and the first sync imports the six as backlog (nothing is drafted for a backlog).
3. The agent reads the backlog — sentiment, topics, whether a person should look, the language (one review is in Spanish).
4. Switch on **Auto draft**, arm the profile.
5. Customers post four reviews (through the control API) and a fifth through the public page's form.
6. **Sync now**; the new-review events reach the agent, which drafts a reply for each of the five.
7. A person reads and posts: the service failure — a no-show, or a late delivery — (adding a line only the business knows), an instruction injected into a review (flagged, not obeyed), a review carrying the customer's address and phone (not repeated), praise, the walk-in — and asks the agent for a reply to an old fee complaint.
8. Two reviews are chosen for the site's reviews file; the public page now shows every reply.
9. The insights; a profile edit proposed, approved and applied; every API call the platform made; the public page on a phone.

## Making new recordings

Change the agent's prompt, the dataset or the story, then run `--model live` once (it needs `pip install -r content/requirements-providers.txt` and a signed-in `claude` CLI, or `CLAUDE_CODE_OAUTH_TOKEN`; about a cent a review), check the screenshots and `capture.json`, and commit the evidence and `verify/recordings/reputation/` together. A replay that finds a recording made against another prompt fails loudly (`RecordingStale`): re-record, never edit one by hand. `--model recorded` against the committed recordings reproduces every reply byte for byte.

## Limits

- The simulator is a test double, not Google: it answers the calls the platform declares, with Google's shapes and the checks a client depends on (`tests/reputation/test_simulator.py`). Google's own moderation of replies, quotas and approval of the Cloud project are not simulated.
- The demo runs the platform's processes in one place: tasks inside requests, events delivered by a command. The production topology (worker, beat, relay, the events service on Redis) runs the same code.
- The business and every review are fictional; every screen says so. Never make a scenario of a real business: a real profile is connected, not simulated.
