# Business packages: zer0-CMS for a business's whole online presence

> How the platform is packaged for a business: modules in business terms, mapped to `capabilities.yml` rows with their readiness; the foundations every paying client needs; four packages and three service levels; what each module costs to run; and the order to close the gaps. The prices are BASH Consulting's and live in its private pricing model, not here.

A business's online presence is more than its reviews:
- its website and the pages on it;
- the articles that show what it knows;
- the posts and newsletters that carry them to people;
- its Google Business Profile, reviews and business details;
- whether AI engines cite it when someone asks;
- the research and ideas behind all of it.

zer0-CMS already does most of that in one platform, under one rule: AI drafts, a person approves, and the platform keeps the record ([TARGET.md](TARGET.md) § What it is for). This plan packages it for a business, any small or medium one, with restaurants and professional services as the worked examples, as BASH Consulting would sell and run it.

Readiness below is read from [`capabilities.yml`](capabilities.yml) on `main` (2026-11-26): 33 rows done, 48 partial and 19 missing. The four `reputation.*` rows arrive with the `feature/google-business-profile` branch ([ADR 0014](../adr/0014-reputation.md)).

## The modules

Each module is something a business recognizes and would pay for. A module is **ready** when what its users touch is done, **operable** when BASH can run it for a client today but a client can't use it alone, and **to build** when a missing row stands in the way.

| Module | What the business gets | Ledger rows | Readiness |
|---|---|---|---|
| **Website** | A fast site on their own domain, pages edited in the studio with SEO fields, preview, revisions and scheduled publishing, checked by the doctor | `sites.registry`, `sites.sync`, `sites.jobs`, `sites.doctor` done; `content.edit`, `content.seo`, `content.preview` partial; `sites.render-jekyll`, `sites.deploy` partial; `content.forms`, `content.redirects`, `content.navigation`, `sites.render` missing | Operable: BASH builds the site on the Jekyll-theme option and deploys it. Contact and booking forms, redirects and menus need building before a client edits alone. |
| **Articles in your voice** | AI drafts from a brief, assistants and pipelines, conversations, output schemas; every change a suggestion a person accepts | `ai.providers`, `ai.models`, `ai.schemas`, `ai.conversations`, `ai.streaming` done; `ai.assistants`, `ai.pipelines`, `ai.briefs`, `ai.suggestions`, `content.create`, `content.workflow` partial; `content.repurpose` missing | Operable. The editorial workflow has no studio or API surface yet, and turning one piece into others is missing. |
| **Brand voice and approvals** | Who the site writes for and what it never says, applied to every draft; the brand guard; approval of the exact text | `sites.voice` partial (V0 landed, [ADR 0010](../adr/0010-voice.md)); the guard in `suggestions/guard.py`; `platform.audit` missing | Operable. Voice V1 and the audit log make it a client-facing promise. |
| **Social and email** | LinkedIn, X, WordPress and newsletters, composed, guarded, approved, released on a cadence, with statistics back | `distribution.channels`, `distribution.stats`, `news.newsletters` done; `distribution.queue`, `distribution.schedule` partial | Ready for LinkedIn, X, WordPress and newsletters. Facebook, Instagram and Google Business Profile posts aren't channels yet; Google's API still creates profile posts. |
| **Reviews and business info** | Every Google review read, a reply drafted in the business's voice and approved by a person; description, website and phone kept current; chosen reviews on the website | `reputation.profile`, `.reviews`, `.replies`, `.site_file` (branch) | To build: demonstrated against a simulator. Waits on Google's API approval and on the 30-day storage decision in ADR 0014. |
| **AI search visibility** | Scores for how likely AI engines are to cite each page, audits of the whole site with a report, tracking whether the engines cite the business for the questions customers ask, rewrites that raise the score, GA4 and Search Console data, priorities | every `aieo.*` row done | **Ready.** The most complete module, and the one with the least competition from free tools. |
| **Research and ideas** | A sources library, questions answered with citations, fact-checks of a draft, idea boards and AI brainstorming | `ideas.brainstorm` done; `ideas.board`, `research.sources`, `research.capture`, `research.synthesize` partial (the studio and API are done; MCP is missing) | Ready as part of Articles; rarely sold alone. |
| **Newsroom** | Desks, the story budget, the newsroom workflow with embargoes and breaking news, fronts, corrections, bylines, newsletters | `news.workflow`, `news.newsletters` done; `news.desk`, `news.fronts`, `news.corrections`, `news.bylines` partial | Ready for publishers, associations and chambers; fronts and bylines on the public site are partial. |
| **Books and guides** | A book or a long guide outlined, drafted and checked for continuity with AI, exported as a manuscript | `books.create` done; `books.manage`, `books.write` partial; `books.abc` missing | Operable, for the occasional client who wants a book. |
| **Automations and integrations** | Trigger, condition, action, with every run logged; REST, GraphQL and MCP over one tool registry; webhooks and events | `workflows.automations` done; `platform.api`, `platform.events`, `ai.agents` partial | Ready for the Platform package. |
| **Insights** | Uptime, broken links, Core Web Vitals, accessibility and SEO checks, analytics, and the improvement loop that turns them into proposals | `sites.monitor`, `sites.analytics`, `sites.evolve` missing; `aieo.connectors` done | To build. Until then AI search visibility's GA4 and Search Console data stands in. |
| **Media** | An image library with focal points and AI alt text; generated preview and social images | `media.library`, `media.describe` partial; `media.generate`, `media.forge`, `media.svg-studio`, `media.sourcing` missing | Not sold alone. Image generation is a later add-on. |

## The foundations every paid client needs

These aren't modules a client buys. They are what has to hold before a business pays to log in.

| Foundation | Ledger | Today | Why it stands in the way |
|---|---|---|---|
| Sign-in | `platform.accounts` partial | Email codes, passkeys, MFA, OIDC SSO and GitHub sign-in work in the studio | Nothing for a studio client; the extension's sign-in is open |
| One client sees only their own sites | `platform.permissions` partial | Queries are scoped by site (`visible_to`); roles and per-site grants have no studio screen | BASH grants access by hand until there's a studio screen. A mistake shows one client another's reviews. |
| A record of who did what | `platform.audit` missing | Each model keeps its own trail (approved digests, ledgers, runs) | The packages promise "a record of every reply and post". It has to be one log a client can read. |
| Telling people what needs them | `platform.notifications` missing | None | "A review needs you today" is the reviews module's whole point. Without email, the queue goes unread. |
| Production deploy and backups | `platform.deploy` missing | Compose for development; release images and a Helm chart planned (ADR 0004) | No client data on a server without restore-tested backups |
| AI on an API key, with budgets | `ai.providers` done, `ai.usage` partial | Providers configured per deployment; usage recorded per run | Client traffic must run on an API key, not a Claude subscription login (the Agent SDK's terms), with a budget per client |
| Billing | not in the ledger | Planned in DjangoERP ([`docs/plan/billing-platform.md`](https://github.com/bamr87/djangoerp/blob/main/docs/plan/billing-platform.md), proposed ADR 0005): DjangoERP keeps the customers, subscriptions and invoices, and a processor only moves money | The platform's `billing` app turns features on and off from DjangoERP's signed `subscription.*` and `invoice.paid` events, and sends it the usage it bills |
| Errors reach someone | `platform.observability` partial | Sentry and GitHub issues partly wired | A failed post or sync has to page BASH, not wait for the client to notice |

## Operator first, then the portal

Two ways to deliver, in this order.

1. **Operator mode, now.** BASH's people are the only users. The client gets the outcomes:
   - audits and citation reports;
   - articles, posts and newsletters drafted, edited and published under the client's approval by email;
   - a website kept current.

   None of the foundations above blocks this, because no client logs in. AI search visibility, Articles, Social and email, Website and Newsroom can all be sold this way today.
2. **The portal, next.** Clients sign in and do some of the work themselves: approving replies, editing pages, accepting suggestions. This is what Reviews needs, because the owner approves in the studio. It waits on the foundations: per-site permissions, notifications, the audit log, deploy and backups, an API key with budgets, and billing.

## Packages

Every package is per site (per location for Reviews) and includes BASH's setup and a monthly review. The client always keeps:
- their domain;
- their Google Business Profile;
- the generated file tree of their site;
- their content, exportable;
- the platform, which is open source.

| Package | For | Modules | Delivery |
|---|---|---|---|
| **Local** | A single-location business: a restaurant, a trade, a clinic, a shop | Website (care of a BASH-built site), Reviews and business info, AI search visibility (quarterly audit, a few tracked questions), Social and email (one channel or a newsletter) | Operator mode now, without Reviews; Reviews joins when the portal is ready |
| **Growth** | A business that wins on expertise: professional services, B2B, clinics that publish | Local, plus Articles in your voice, Brand voice and approvals, Research and ideas, Social and email on every channel, and monthly AI search visibility with rewrites | Operator mode now; portal for clients who want to write |
| **Publisher** | Publications, associations, chambers, newsletters | Growth, plus Newsroom, more seats and desks, and newsletters at volume; Books as an add-on | Portal |
| **Platform** | Multi-location groups and agencies | Any modules, many sites, SSO, the API and MCP, Automations and integrations, a dedicated instance in the client's own cloud if they want one | Quoted |

Every module is also sold on its own, so a client can start with one, most often AI search visibility or Reviews, and move to a package later.

### Service levels

The module decides what the platform does; the service level decides who does the work.

| Level | Who does the work | Fits |
|---|---|---|
| **Self-serve** | The client, in the portal; BASH answers questions | Clients with someone who writes |
| **Guided** (the default in every package) | The client approves; BASH sets up the voice and guidance, reviews the month with them, and tunes it | Most small businesses |
| **Managed** | BASH produces the work for the client's approval, priced per unit: an article, a set of posts, a newsletter issue, review replies, website hours | Owners with no time |

## What each module costs to run

The platform's costs per unit of work. BASH's time per unit is in the pricing model; it, not tokens, sets every price.

| Module | Unit | Model work per unit | Other cost per unit or month |
|---|---|---|---|
| Reviews | A review | One call, about $0.007 on Claude Sonnet 5.5 (measured); $0.02 on Opus 5.5 for flagged ones | Google's Business Profile APIs: no fee |
| Articles | An article | A brief, a draft, two revisions and the brand, accessibility and citability reviews: about a dozen calls, under $1 on Sonnet 5.5 with an Opus 5.5 polish (estimate) | None |
| Social and email | A post, an issue | A draft per channel, cents | LinkedIn, Facebook and Instagram charge nothing to post but vet the app (LinkedIn's Community Management API for company pages; Meta's business verification and app review). X charges per post: $0.015, or $0.20 with a link ([pricing](https://docs.x.com/x-api/getting-started/pricing)). Newsletter sending: Amazon SES $0.10–$0.16 per 1,000, or inside Postmark's monthly plan. |
| AI search visibility | A tracked question checked on one engine; a site audit | A model call per check, about a cent on Sonnet 5.5; an audit's one evaluation, about ten cents | Anthropic's web search, $10 per 1,000 searches; DataForSEO's LLM Mentions, $0.10 a task, and search results from $0.60 per 1,000, after a $50 deposit. Ten questions on three engines weekly comes to about $3 a site a month. |
| Research | A source, a question | Extraction and a cited answer, cents | Web search at $10 per 1,000 searches |
| Website | A site a month | Doctor and suggestions, cents | Static hosting: a free tier on GitHub Pages or Azure Static Web Apps; the domain is the client's |
| The platform | A month | — | One DigitalOcean server with backups, email and error tracking: about $73 for every client together; managed Azure about $117 |

### What it adds up to

- **Model work is not where the money goes.** At list prices, a Growth client's month of model work and API calls costs about $7:
  - two articles;
  - the posts and a newsletter;
  - a month of citation checks and an audit;
  - their reviews.
- **The real costs are elsewhere:**
  - card fees, about three times as much on any package;
  - the shared server;
  - above all, the hours BASH spends.
- **Capacity binds early.** At ten hours a week, one person can serve about two dozen Local clients or about a dozen Growth clients before the platform's own upkeep. Growth beyond that needs either less time per client or more people, not more servers.

## The market each module answers to

Published prices for a business's smallest plan, per month, read 2026-11-26.

| Module | Alternatives a business already has | Price |
|---|---|---|
| Website | Squarespace, Wix, WordPress.com | $17–$159 ([Squarespace](https://www.squarespace.com/pricing), [Wix](https://www.wix.com/plans)) |
| Website (restaurants) | Owner.com: website, ordering and marketing | $249 plus 5% per order, or $499 flat ([Owner.com](https://www.owner.com/pricing)) |
| Reviews and business info | Reputation, BrightLocal, GatherUp, Birdeye and Podium; Google's Gemini drafts replies free for one profile | $65–$99 for the self-serve tools; $299–$599 estimated for the larger platforms (bash-365.com's campaign research) |
| AI search visibility | Otterly | €29 for 16 prompts, €189 ([Otterly](https://otterly.ai/pricing)) |
| AI search visibility | Semrush's AI Visibility Toolkit | $99 for 25 prompts ([Semrush](https://www.semrush.com/kb/1493-ai-visibility-toolkit)) |
| AI search visibility | Peec AI | $95–$495 ([Peec](https://peec.ai/pricing)) |
| AI search visibility | Ahrefs Brand Radar | from $199 ([Ahrefs](https://ahrefs.com/pricing)) |
| Social | Buffer | $6 a channel ([Buffer](https://buffer.com/pricing)) |
| Social | Hootsuite | $99–$149 a user ([Hootsuite](https://www.hootsuite.com/plans)) |
| Email | Mailchimp | $13 for 500 contacts ([Mailchimp](https://mailchimp.com/pricing/marketing/)) |
| Email | Kit | $33–$39 for 1,000 subscribers ([Kit](https://kit.com/pricing)) |
| Email | beehiiv | $49–$59 for 1,000 subscribers ([beehiiv](https://www.beehiiv.com/pricing)) |
| Articles | Jasper | $59–$69 a seat ([Jasper](https://www.jasper.ai/pricing)) |
| Managed work | Agency content retainers | $1,000–$5,000 a month for small businesses ([Swydo](https://www.swydo.com/blog/agency-pricing/), a reporting-software vendor) |
| Managed work | WebFX | $150–$600 a blog post ([WebFX](https://www.webfx.com/content-marketing/pricing/)) |

No single product covers more than two or three of these rows, and none of them keeps a person approving every reply, post and rewrite. That combination is the case for a package: one place, one voice, one record, at less than a small business already spends across separate tools and an agency.

## Closing the gaps, in order

| Phase | What it unlocks | Rows and work |
|---|---|---|
| 1. Operator mode | AI search visibility, Articles, Social and email, Website and Newsroom, sold as services BASH runs | `platform.deploy` (a production server with tested backups, even for BASH alone); the `anthropic` provider on an API key with `ai.usage` budgets per site; a client-ready AIEO report (`aieo.audits` reports carry the business's name) |
| 2. The portal | Clients sign in; Reviews goes on sale | `platform.permissions` (a studio screen for per-site roles), `platform.notifications` (email first), `platform.audit`, `platform.observability`, billing (a `billing` app, after its ADR); the `feature/google-business-profile` merge, Google's API approval and ADR 0014's storage decision |
| 3. The whole local business | Local becomes complete | Google Business Profile posts as a distribution channel (`reputation.profile` names it as not built), Facebook and Instagram channels, `content.forms` (contact and booking), `content.redirects`, `content.navigation`, `sites.monitor` and `sites.analytics` (Insights), `content.localization` for a second language, `media.generate` |
| 4. Publisher and Platform | Publishers and groups | `news.fronts` and `news.bylines` on the public site, `content.search` on the site, `sites.render` (the React renderer), `content.repurpose`, `sites.evolve`, the API and MCP made complete (`platform.api`) |

## Decisions for the owner

1. **Operator mode first.** Sell AI search visibility, Articles and Social as services now, and hold Reviews and client logins for phase 2.
2. **One instance or many.** One shared instance for every client, with per-site permissions, or a dedicated instance for each client who asks (the Platform package).
3. **Which channels a local business needs most.** Google Business Profile posts and Facebook and Instagram are not built. LinkedIn and X matter less to a restaurant than to a professional firm.
4. **X.** Keep it. It now charges per post rather than a monthly tier: $0.20 for a post with a link, under $2 a month for a client posting twice a week.
5. **Where this plan lives.** Here, as the platform's packaging, while BASH's prices stay in its private model.
