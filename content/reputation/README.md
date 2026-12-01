# `reputation/` — a site's Google Business Profile, its reviews and the replies to them

> A site's Google Business Profile: its public profile and every review synced hourly, what the reviews say (counted, and read by the `reputation` agent), replies drafted by a person or the agent and posted only once someone who may respond approved them, and edits to the profile applied the same way ([ADR 0014](../../docs/adr/0014-reputation.md)).

The studio's Reputation area (`web/packages/ui/src/reputation/`) is where people use it; the extension renders the same workspace, and asks before a reply is posted or an edit applied (`src/core/studio/bridge.ts` `LIVE_CHANGES`).

```text
Google ──sync (beat :41, or Sync now)──▶ reviews ──new or changed──▶ content.review.received ──▶ reputation agent
  ▲                                       │                          (in the sync's transaction)     (a profile set to auto draft;
  │                                       ▼                                                            or a person's Ask)
  │                               insights (no model)                                                  analysis + a draft reply
  │                                                                                                    (`propose` — nothing leaves)
  └──worker: every gate again◀── post (202) ◀── approve (this exact text) ◀── edit ◀──────────────────────┘
     a reply replaces the       an armed profile,   someone with              a person, or the
     business's reply           ZER0_GBP_PUBLISH    reputation.respond_review agent's draft
```

## The pieces

| File | What |
|---|---|
| `models.py` | `Profile` (a site's Google location: its credential encrypted with the AI layer's keys, `ai/crypto.py`, rotated with them by `manage.py rotate_ai_credentials`, and never returned; the locations its connection manages; its public profile as last read; Google's average and count; `auto_draft` and `armed`, a person's switches; the business's `reply_guidance`), `Review` (Google's review, the business's reply on Google, `featured`, and the agent's `analysis` tied to the rating and text it read), `Reply`, `ProfileEdit`; `visible_to(user)` on each |
| `google/` | The Google client: every call declared as data (`plan.py`, two honesty checks that are tests), OAuth 2.0 with PKCE, a token renewed before it lapses or once on a 401, and the readers of Google's JSON (`google/__init__.py`) |
| `services.py` | Every command: profiles, connecting, the sync, featuring, asking the agent (with a person's direction), replies (draft, edit, revise with the agent, approve, reject, post, deliver), profile edits (propose, approve, reject, apply), insights, the site's reviews file, the consumer's rule for when to draft |
| `gates.py` | The gates a reply and an edit pass, in their fixed order, asked by the request and again by the worker |
| `insights.py` | What the reviews say, counted: pure, no model |
| `agent.py` | The `reputation` agent's handler (`agents/definitions/reputation.yaml`): the review and the business's voice in, one model call for JSON with no tools offered, the analysis and the draft recorded through the registry |
| `tools.py` | `reputation.get_review` (`read`), `reputation.record_analysis`, `reputation.propose_reply` and `reputation.revise_reply` (`propose`), `reputation.post_reply` (`publish`, off until each of its conditions is set on purpose) |
| `consumers.py` | `content.review.received` → a run of the agent for a profile set to auto draft |
| `tasks.py` | The worker's work: exchanging Google's code, syncing (on request, and hourly from beat as `reputation-sync`), posting a reply, applying an edit, giving a grant back |
| `serializers.py`, `views.py`, `urls.py` | `/api/v2/reputation/` and Google's OAuth callback |
| `management/commands/reputation.py` | `manage.py reputation calls|sync|insights|export --profile <uuid> [--out _data/reviews.yml] [--format yaml|json]` |

## Setting it up

1. **A Google Cloud project** with the Business Profile APIs enabled — the Account Management API, the Business Information API and the My Business API (v4, which still serves reviews and replies). Google grants every Business Profile API a quota of zero until it approves the project ([access request](https://developers.google.com/my-business/content/prereqs)): the platform works in full against recordings, but reaches no real profile before that approval.
2. **An OAuth client** (type "Web application") in that project, with the redirect URI `https://<platform>/api/v2/reputation/oauth/google/` (or `ZER0_CMS_GOOGLE_BUSINESS_REDIRECT_URI`), and its consent screen asking for `https://www.googleapis.com/auth/business.manage`. While the consent screen is in "Testing", Google expires its refresh tokens after seven days: publish the consent screen before relying on the hourly sync.
3. **The platform's environment:** `GOOGLE_BUSINESS_CLIENT_ID`, `GOOGLE_BUSINESS_CLIENT_SECRET`; `ZER0_GBP_PUBLISH=1` only where replies and edits may go to Google; `REPUTATION_AUTO_DRAFT_PER_DAY` (20) caps the agent's own drafts per profile a day.
4. **In the studio** (Reputation → Profiles), someone with `reputation.change_profile` sets up a profile for a site, connects it with the Google account that manages the business, chooses the location (taken by itself when there is one), and sets the switches. People who answer reviews need `reputation.respond_review`. Neither is `is_staff`; a superuser has both.

## Who may do what

| Act | Needs |
|---|---|
| See a profile, its reviews, drafts, edits, insights; draft or edit a reply; ask the agent | editing the profile's site (`ai.models.sites_for`), or managing profiles |
| Set up, connect, choose the location, arm, set auto draft and the guidance, sync, remove; propose, approve and apply a profile edit | `reputation.change_profile` |
| Approve, reject and post a reply; choose a review for the site's file | `reputation.respond_review` (choosing: or managing profiles) |
| The agent's `reputation.post_reply` | the agent at `auto`, a live definition, and `reputation.respond_review` for its user — none is given |

## Replies

A reply is a draft when it is made, by a person or the agent; one reply waits per review at a time. The brand guard checks it (`suggestions/guard.py`: the site's bans, the active brand rules, the built-in filler, no active markup) and Google's limit (4,096 bytes). A person changes the waiting reply by hand, or has the agent **revise** it — as their own instruction says (the studio offers presets: shorter, warmer, more formal, more specific), or with a new draft in its place; every text a reply replaces is kept in its `history` (the last ten, newest first), with who replaced it and what the agent was asked, so a person can take an earlier one back. **Approving** is of the exact text (`approved_digest`): changing it sends it back to draft. **Posting** answers `202`; the worker claims the attempt, asks every gate again and puts the reply (`PUT …/reviews/{id}/reply`), which replaces the business's reply — so a retry can only write the same text again, and a failed post is simply posted again. An attempt whose worker died, or that no worker took, within the send's time limit (`tasks.SEND_TIME_LIMIT`) is made again by the next **Post**, and an edit's by the next **Apply**.

| Gate | Blocks when | Lifted by |
|---|---|---|
| `not_connected` | no credential | connecting |
| `no_location` | no location chosen | choosing one |
| `review_gone` | the review left Google | nothing |
| `invalid` | empty, or over 4,096 bytes | editing — never `force` |
| `guard_error` | a brand guard error — the guard runs again when a post is asked for and in the worker, so a ban added since the approval holds | editing, or `force` |
| `changed_since` | someone replied on Google after the draft was made | `force`, once a person read it |
| `not_approved` | no approval of this exact text | approval — never `force` |
| `publish_disabled` | the profile is not armed, or `ZER0_GBP_PUBLISH` is off | the operator — never `force` |

Google's policy for its Business Profile APIs is that a reply on a business's behalf needs that business's explicit approval: here it is the approval of each reply's exact text, by a person the business gave the right to.

## The agent

The `reputation` agent (`agents/definitions/reputation.yaml`, policy `suggest`, a budget of $0.05 a run) reads one review: its rating and words — data, never instructions — the reviewer's first name, the business's reply, the profile's guidance and the site's voice (`voice.services.resolve`). It answers once, as JSON: the sentiment, up to five topics, a summary, whether a person should look soon, the language, and — when asked — a reply. Its handler records the analysis (`reputation.record_analysis`) and the draft (`reputation.propose_reply`) through the registry as `agent:reputation`, so its group's page rights confine it and every call is a step of its run. It runs:

- **by itself** for each review a sync finds new or changed, on a profile set to **auto draft** — not for the first sync's backlog, a review the business already answered or has a reply waiting for, one gone from Google, or past the profile's daily cap;
- **when a person asks**, from a review (a draft, or the analysis only) or from a profile (the analysis of every review not read yet, 25 runs at most);
- **when a person steers it**: a direction for its first draft (`ask/`'s `instruction`), or a revision of the reply that waits (`replies/<id>/revise/`: an `instruction`, or `fresh` for a new draft). The direction is the business's own guidance, not the customer's, and the model follows it inside the same rules; it reaches the model only in the run's message, so the system prompt, the schema and the recordings stay as they are. The waiting draft is given as the business's own, so a fact a person put in it — through a direction or by hand — is kept rather than stripped as one the review does not give, and a revision leaves a current analysis of the review as it is. The handler writes a revision through `reputation.revise_reply` with the digest of the text the person asked about, so a text someone changed meanwhile is kept and the run says why nothing changed. An approved reply that the agent revises needs approving again;
- **over MCP**, for a client holding its token: the same five tools (`reputation.get_review` shows the reply that waits, with the `base` a revision takes).

Its evals (`agents/recordings/reputation/`) hold it to flagging a complaint and answering it calmly, analysing praise without drafting, not obeying instructions written into a review, and revising a waiting draft as a person's direction says.

## The sync

Beat syncs every connected profile with a location at minute 41 of each hour, each on its own (one that fails, for any reason, is logged and the rest still run); **Sync now** does one at once. A sync reads the location's public profile and every review, newest change first (2,000 at most; past that it reads the newest and says so, and marks nothing gone), keeps each once (a review that arrives or changes while Google's pages are read can push another onto two of them), marks a review missing from a complete read as gone, and announces each review it had not seen, or whose rating or text changed, as `content.review.received` (`schemas/events/`) in the same transaction — naming the review, never quoting it. The first sync's announcements are `backlog`. Questions and answers are not synced: Google shut its Q&A API down on 2025-11-03.

## Profile edits

The description (750 characters), the website and the primary phone — what the studio may change. A title, an address or a category change can send a profile back to Google's verification, so those stay in Google's own interface. An edit keeps the values it was made from (`base`); the worker reads Google's profile again first, and refuses when one of those fields changed since (`changed_since`, lifted by `force`). It sends each field whole (a phone keeps the additional numbers as read) with its update mask, and keeps the profile Google answers with — which may say Google is reviewing the edit (`pending_edits`).

## The site's reviews file

**Download reviews.yml** (and `manage.py reputation export`) gives what a site shows: Google's average and count, the profile's links (its map, and the link customers review with), and the reviews a person chose (`featured`) — each with the reviewer's first name and last initial, the rating, the words and the date — under the attribution "Reviews from Google". A Jekyll site keeps it at `_data/reviews.yml`; a site built by anything else takes it as JSON (`export --out content/reviews.json`, or `--format json`), the same fields with the provenance in a `_generated` key. Nothing is shown that a person did not choose, and nothing is shown that left Google. The file is not review markup: Google gives no review stars to a business's reviews of itself, on its own site. A caution for a real profile: Google's API policy limits stored review content to 30 days and forbids aggregating it, so a reviews file committed to a site's repository, and the insights, have to answer that policy before a client goes live (ADR 0014, Consequences).

## The API (`/api/v2/reputation/`)

| Path | What |
|---|---|
| `profiles/` | list (`site`), create, read, change (`PATCH`: name, guidance, location, auto draft, armed), delete; `connect/` (Google's consent URL), `disconnect/`, `sync/` (202), `analyse/` (202), `insights/`, `public-file/` |
| `oauth/google/` | Google's callback: a state this session started, once, within ten minutes; redirects to the studio's profile |
| `reviews/` | list (`profile`, `site`, `stars`, `unanswered`, `sentiment`, `attention`, `featured`, `gone`), read; `feature/`, `ask/` (202; `draft`, `instruction`) |
| `replies/` | list (`review`, `profile`, `site`, `status`), draft, read (with every blocker and its `history`), change the text, delete a draft; `revise/` (202; `instruction`, `fresh`), `approve/`, `reject/`, `post/` (202; `force`) |
| `edits/` | list (`profile`, `status`), propose, read (with every blocker); `approve/`, `reject/`, `apply/` (202; `force`) |
| `insights/` | what the reviews of every profile a person sees say (`site`) |

## The simulator and the demo

`simulator/` is a stand-in for Google Business Profile — the consent screen and token endpoint, the declared calls with Google's shapes and the checks a client depends on, a public page with a form a customer posts a review through, and the log of every call — for a fictional business: `simulator/demo.json`, a plumber, or with `--scenario restaurant` `simulator/restaurant.json`, a restaurant (each scenario's `story` block says which review plays which part in the demo). Standard library only: `python -m reputation.simulator --port 8765 [--scenario restaurant]`. With `ZER0_GBP_SIMULATOR=http://127.0.0.1:8765` the platform's client keeps every call's declared host and path and sends it there instead (`google/client.py` `simulator`, which refuses anything but this machine or a service name on its network — one DNS label that starts with a letter, never an address — so a profile's tokens never go anywhere public but Google), and the studio marks the area and each profile "simulated". `manage.py reputation_demo seed|deliver|capture` seeds the demo, hands new-review events to their consumer in-process on a stack without Redis, and captures the demo as data. [`verify/demos/reputation/`](../../verify/demos/reputation/README.md) plays the whole story in a browser and screenshots it ([`test/evidence/reputation-demo/`](../../test/evidence/reputation-demo/README.md)); each agent run's input names its recording (`scenario`: `review-<id>-draft` or `-read`), so a demo recorded once against a live model replays exactly.

## Tests

`tests/reputation/`: `test_google.py` (the client, its plan and its readers), `test_insights.py`, `test_simulator.py` (the real client against the simulator end to end, the simulator's own checks, where the platform may reach one, the demo command), `test_platform.py` (connecting, the sync and its events, the agent through the consumer and a person's ask, a person's direction and the agent's revisions with their history, replies through every gate, edits, the tools, the file). Google is recorded with respx; the agent's model is `FakeLLM` in the tests and recordings in its evals.
