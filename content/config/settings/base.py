"""Settings shared by every environment of the content plane.

The layout follows parodynews's (base / development / production / testing),
and every value that differs between machines comes from the environment
through django-environ, so the same image runs in compose, CI and production.
Nothing here names a model provider or holds a key: the LLM and embedding
backends are chosen by `LLM_BACKEND` / `EMBEDDING_BACKEND`, and tests pin them
to offline backends (`config.settings.testing`).
"""

import tomllib
from pathlib import Path

import environ
from celery.schedules import crontab
from corsheaders.defaults import default_headers as cors_default_headers

from accounts.providers import group_map, socialaccount_providers

BASE_DIR = Path(__file__).resolve().parent.parent.parent  # content/
REPO_ROOT = BASE_DIR.parent  # the zer0-CMS checkout

env = environ.Env(
    DEBUG=(bool, False),
    # `.localhost`: each imported site is a Wagtail Site at <site>.localhost.
    ALLOWED_HOSTS=(list, ["localhost", "127.0.0.1", ".localhost"]),
    CSRF_TRUSTED_ORIGINS=(list, []),
)
if (BASE_DIR / ".env").exists():
    environ.Env.read_env(BASE_DIR / ".env", overwrite=False)

SECRET_KEY = env("SECRET_KEY", default="insecure-development-key-change-me")
DEBUG = env("DEBUG")
ALLOWED_HOSTS = env("ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env("CSRF_TRUSTED_ORIGINS")

# ── Identity (ops/README.md): what /version reports and every log line and
# response header carries. The version is the one release-please maintains in
# pyproject.toml; the commit and build time come from the image build.
APP_NAME = "zer0-content"
with (BASE_DIR / "pyproject.toml").open("rb") as _pyproject:
    APP_VERSION = tomllib.load(_pyproject)["project"]["version"]
GIT_SHA = env("GIT_SHA", default="unknown")
BUILT_AT = env("BUILT_AT", default="unknown")

INSTALLED_APPS = [
    # The content plane's own apps. `cms` first: it owns the image model the
    # rest of Wagtail is configured to use.
    "cms",
    "agents",
    "ai",
    "research",
    "ideas",
    "newsroom",
    "books",
    "sites",
    "voice",
    "jobs",
    "distribution",
    "automations",
    "aieo",
    "reputation",
    "switches",
    "suggestions",
    "graph",
    "workflow",
    "outbox",
    "outboxdesk",
    "api",
    "mcp_server",
    "importers",
    "exporters",
    "ops",
    "accounts",
    # Wagtail.
    "wagtail.contrib.forms",
    "wagtail.contrib.redirects",
    "wagtail.contrib.settings",
    "wagtail.contrib.table_block",
    "wagtail.contrib.typed_table_block",
    "wagtail.embeds",
    "wagtail.sites",
    "wagtail.users",
    "wagtail.snippets",
    "wagtail.documents",
    "wagtail.images",
    "wagtail.search",
    "wagtail.admin",
    "wagtail.api.v2",
    "wagtail",
    "modelcluster",
    "taggit",
    # Headless APIs.
    "rest_framework",
    "django_filters",
    "drf_spectacular",
    "corsheaders",
    "graphene_django",
    "grapple",
    # Email through an ESP (newsroom/README.md).
    "anymail",
    # Accounts (accounts/README.md): django-allauth, served headless to the studio — local accounts, OpenID
    # Connect IdPs and GitHub from the environment, TOTP, recovery codes and passkeys, the session list.
    "allauth",
    "allauth.account",
    "allauth.socialaccount",
    "allauth.socialaccount.providers.openid_connect",
    "allauth.socialaccount.providers.github",
    "allauth.mfa",
    "allauth.usersessions",
    "allauth.headless",
    # Django.
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

# Outermost first. The request id is bound before anything else runs, so a
# static file, a security redirect or a crash deep inside all carry it; the
# access line is measured just inside it; CORS sits above WhiteNoise and
# CommonMiddleware because both can answer a request before it gets further.
MIDDLEWARE = [
    "ops.middleware.RequestIdMiddleware",
    "ops.middleware.AccessLogMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "ops.middleware.SecurityHeadersMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # allauth's request context, and the session list's row for a session that started before it existed.
    "allauth.account.middleware.AccountMiddleware",
    "allauth.usersessions.middleware.UserSessionsMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "wagtail.contrib.redirects.middleware.RedirectMiddleware",
    "agents.tracing.TraceMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# SQLite by default (development, the fast test tier); compose and the CI
# Postgres job set DATABASE_URL to pgvector/pgvector:pg16.
DATABASES = {"default": env.db("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}")}
# Every request is one transaction, so an admin publish and the outbox row its
# signal writes commit together or not at all (outbox/README.md).
DATABASES["default"]["ATOMIC_REQUESTS"] = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ── Accounts: sign-in, MFA, sessions, password policy (accounts/README.md) ──
# django-allauth, configured rather than hand-rolled, and served only headless
# (`/_allauth/browser/v1/…`) to the studio's sign-in and account menu: every
# screen is React in web/, never a template here. Signing in to the Wagtail
# admin or the Django admin goes there too (accounts/views.py), so a password
# never skips a second factor through another form.
AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]
LOGIN_URL = "/studio/"
WAGTAILADMIN_LOGIN_URL = LOGIN_URL
# The studio's account menu changes and resets passwords (allauth), not the admin's own forms.
WAGTAIL_PASSWORD_MANAGEMENT_ENABLED = False
WAGTAIL_PASSWORD_RESET_ENABLED = False
HEADLESS_ONLY = True
HEADLESS_CLIENTS = ("browser", "app")
# Where allauth's email and provider redirects send a person: the studio's account screens.
HEADLESS_FRONTEND_URLS = {
    "account_confirm_email": "/studio/account/verify-email/{key}",
    "account_reset_password": "/studio/account/password/reset",
    "account_reset_password_from_key": "/studio/account/password/reset/{key}",
    "account_signup": "/studio/account/signup",
    "socialaccount_login_error": "/studio/account/provider/callback",
}
ACCOUNT_ADAPTER = "accounts.adapter.AccountAdapter"
SOCIALACCOUNT_ADAPTER = "accounts.adapter.SocialAccountAdapter"
ACCOUNT_LOGIN_METHODS = {"username", "email"}
ACCOUNT_SIGNUP_FIELDS = ["email*", "username*", "password1*", "password2*"]
# Sign-up is closed unless a deployment opens it; an operator (or an OpenID Connect IdP) makes accounts otherwise.
SIGNUP_OPEN = env.bool("SIGNUP_OPEN", default=False)
# mandatory: no sign-in until the address is verified — by a code sent to it, as are sign-in codes and password
# resets, so every flow finishes in the screen that started it. An account an operator made verifies its address
# at its first sign-in (seed_demo's person is verified already). `optional` or `none` send a link instead, which
# opens the studio's account screen (allauth verifies by code only when verification is mandatory).
ACCOUNT_EMAIL_VERIFICATION = env("ACCOUNT_EMAIL_VERIFICATION", default="mandatory")
ACCOUNT_EMAIL_VERIFICATION_BY_CODE_ENABLED = ACCOUNT_EMAIL_VERIFICATION == "mandatory"
ACCOUNT_LOGIN_BY_CODE_ENABLED = env.bool("ACCOUNT_LOGIN_BY_CODE_ENABLED", default=True)
ACCOUNT_PASSWORD_RESET_BY_CODE_ENABLED = True
ACCOUNT_UNIQUE_EMAIL = True
ACCOUNT_EMAIL_SUBJECT_PREFIX = "[zer0-CMS] "
# Changing the password, the second factor or the email asks for the password (or a factor) again after this long.
ACCOUNT_REAUTHENTICATION_TIMEOUT = env.int("ACCOUNT_REAUTHENTICATION_TIMEOUT", default=300)
# The password policy: these validators, at sign-up, change and reset.
PASSWORD_MIN_LENGTH = env.int("PASSWORD_MIN_LENGTH", default=12)
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": PASSWORD_MIN_LENGTH},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
# The session policy: how long a sign-in lasts, whether closing the browser ends it, and cookies a page's
# script cannot read or another site send.
SESSION_COOKIE_AGE = env.int("SESSION_COOKIE_AGE", default=60 * 60 * 24 * 14)
SESSION_EXPIRE_AT_BROWSER_CLOSE = env.bool("SESSION_EXPIRE_AT_BROWSER_CLOSE", default=False)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
# The session list records each sign-in; it does not write on every request (USERSESSIONS_TRACK_ACTIVITY), for the
# reason authenticating writes nothing in a request (content/AGENTS.md).
USERSESSIONS_TRACK_ACTIVITY = False
# Second factors: TOTP, recovery codes, passkeys (WebAuthn) — which also sign in on their own.
MFA_SUPPORTED_TYPES = ["totp", "recovery_codes", "webauthn"]
MFA_PASSKEY_LOGIN_ENABLED = True
# Signing up with a passkey instead of a password, where sign-up is open: allauth needs the address verified by code.
MFA_PASSKEY_SIGNUP_ENABLED = ACCOUNT_EMAIL_VERIFICATION == "mandatory"
MFA_TOTP_ISSUER = "zer0-CMS"
MFA_WEBAUTHN_ALLOW_INSECURE_ORIGIN = env.bool("MFA_WEBAUTHN_ALLOW_INSECURE_ORIGIN", default=False)
# Third-party sign-in, each from the environment (accounts/providers.py): one OpenID Connect app per IdP named in
# OIDC_PROVIDERS, and GitHub when GITHUB_LOGIN_CLIENT_ID is set. None set: local accounts only.
SOCIALACCOUNT_PROVIDERS = socialaccount_providers(env.ENVIRON)
SOCIALACCOUNT_STORE_TOKENS = False
# An IdP's groups claim → Wagtail groups, synced at each sign-in through that IdP (accounts/groups.py).
OIDC_GROUP_MAP = group_map(env("OIDC_GROUP_MAP", default=""))
OIDC_GROUPS_CLAIM = env("OIDC_GROUPS_CLAIM", default="groups")

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = env("STATIC_ROOT", default=str(BASE_DIR / "static"))
MEDIA_URL = "/media/"
MEDIA_ROOT = env("MEDIA_ROOT", default=str(BASE_DIR / "media"))
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

# ── The studio (web/studio, api/studio.py) ──────────────────────────────────
# `npm run build` in web/ writes the studio here; its assets are static files
# under /static/studio/ and /studio/ answers with its index.html. The image
# builds it in a Node stage and points STUDIO_DIST at the copy.
STUDIO_DIST = Path(env("STUDIO_DIST", default=str(REPO_ROOT / "web" / "studio" / "dist")))
STATICFILES_DIRS = [("studio", str(STUDIO_DIST))] if STUDIO_DIST.is_dir() else []

CACHES = {"default": env.cache("CACHE_URL", default="locmemcache://")}

# ── Wagtail ─────────────────────────────────────────────────────────────────
WAGTAIL_SITE_NAME = "zer0-CMS"
WAGTAILADMIN_BASE_URL = env("WAGTAILADMIN_BASE_URL", default="http://localhost:8000")
WAGTAILIMAGES_IMAGE_MODEL = "cms.ContentImage"
WAGTAILSEARCH_BACKENDS = {"default": {"BACKEND": "wagtail.search.backends.database"}}
WAGTAILDOCS_EXTENSIONS = ["csv", "docx", "key", "odt", "pdf", "pptx", "rtf", "txt", "xlsx", "zip"]
WAGTAIL_I18N_ENABLED = False
# Approving a workflow's last task publishes the page, except in the newsroom's
# workflow, where the newsroom publishes or schedules it (newsroom/workflow.py).
WAGTAIL_FINISH_WORKFLOW_ACTION = "newsroom.workflow.finish_workflow"
# Wagtail mails a workflow's submissions to every superuser unless told not to;
# people follow review in the studio, and the newsroom's stages send none of
# Wagtail's workflow email at all (newsroom/workflow.py).
WAGTAILADMIN_NOTIFICATION_INCLUDE_SUPERUSERS = False

# ── Email (newsroom/README.md) ──────────────────────────────────────────────
# Django's mail API to EMAIL_BACKEND: a django-anymail ESP backend in production
# (e.g. anymail.backends.amazon_ses.EmailBackend), configured by ANYMAIL_*
# variables (ANYMAIL_MAILGUN_API_KEY → ANYMAIL["MAILGUN_API_KEY"]). Unset, it is
# Django's own SMTP backend, which fails loudly when there is no server — never
# the console, which would print every address and signed link into the logs
# and mark an issue sent that nobody received. Development sets the console
# (development.py); tests use Django's locmem backend.
EMAIL_BACKEND = env("EMAIL_BACKEND", default="django.core.mail.backends.smtp.EmailBackend")
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="zer0-CMS <noreply@localhost>")
ANYMAIL = {key.removeprefix("ANYMAIL_"): value for key, value in env.ENVIRON.items() if key.startswith("ANYMAIL_")}

# ── GraphQL (Grapple) ───────────────────────────────────────────────────────
GRAPHENE = {"SCHEMA": "grapple.schema.schema"}
GRAPPLE = {
    "APPS": ["cms"],
    "ADD_SEARCH_HIT": False,
    "EXPOSE_GRAPHIQL": True,
    "PAGE_SIZE": 20,
    "MAX_PAGE_SIZE": 100,
}

# ── REST ────────────────────────────────────────────────────────────────────
# Every non-2xx is the envelope in ops/errors.py; rates are per anonymous
# address, per person and per agent token (ops/throttling.py), and an empty
# rate turns a scope off.
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        # A person's token first: it answers only for `zer0u_`, so an agent's still reaches its own.
        "accounts.auth.UserTokenAuthentication",
        "agents.auth.AgentTokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "EXCEPTION_HANDLER": "ops.errors.drf_exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_CLASSES": ["ops.throttling.AnonThrottle", "ops.throttling.PrincipalThrottle"],
    "DEFAULT_THROTTLE_RATES": {
        "anon": env("THROTTLE_ANON_RATE", default="120/min") or None,
        "principal": env("THROTTLE_PRINCIPAL_RATE", default="600/min") or None,
        # Per person, what makes the research library reach the web: a page captured or fetched again, a search,
        # a feed subscribed to or read now (research/views.py).
        "research_fetch": env("THROTTLE_RESEARCH_FETCH_RATE", default="30/min") or None,
    },
    # How many proxies sit in front, so the anonymous bucket keys on the client
    # address rather than the load balancer's.
    "NUM_PROXIES": env.int("NUM_PROXIES", default=None),
}

# ── OpenAPI (ops/openapi.py) ────────────────────────────────────────────────
# The document covers the platform's own REST endpoints (SERVE_URLCONF); the
# surface version is "2" as in the path, so a release bump never makes the
# committed schemas/openapi/openapi.json stale.
SPECTACULAR_SETTINGS = {
    "TITLE": "zer0-CMS platform API",
    "DESCRIPTION": "Agent runs, the content graph, suggestions and the tool registry; and for the studio and the "
    "extension, who is signed in and their API tokens, sites, pages, revisions, publishing and the review inbox. "
    "Signing in is django-allauth's headless API at /_allauth/, which documents itself. "
    "Wagtail's pages, images and documents endpoints live beside these at /api/v2/ and are documented by Wagtail.",
    "VERSION": "2",
    "OAS_VERSION": "3.1.0",
    "SCHEMA_PATH_PREFIX": r"/api/v2",
    "SERVE_URLCONF": "ops.openapi",
    "SERVE_INCLUDE_SCHEMA": False,
    # A request body is its own component (`…Request`), without the read-only
    # fields a response carries, so the generated client (openapi-typescript)
    # asks only for what a caller sends — never an id or a timestamp the
    # platform assigns (G8's and G14's create forms on owned rows).
    "COMPONENT_SPLIT_REQUEST": True,
    # Named enums, so the generated client's types read well (api/serializers.py).
    "ENUM_NAME_OVERRIDES": {
        "PageStatusEnum": "api.serializers.PAGE_STATUSES",
        "FieldKindEnum": "api.serializers.KINDS",
        "FieldGroupEnum": "api.serializers.GROUPS",
        "ChangeKindEnum": "api.serializers.CHANGE_KINDS",
        "TargetTypeEnum": "api.serializers.TARGET_TYPES",
        "IdeaStatusEnum": "ideas.models.Idea.STATUSES",
        "OriginEnum": "ideas.models.Idea.ORIGINS",
        "BrainstormKindEnum": "ideas.services.KINDS",
        "PromotionEnum": "ideas.serializers.PROMOTIONS",
        "SourceKindEnum": "research.models.Source.KINDS",
        "SourceStatusEnum": "research.models.Source.STATUSES",
        "CapturedKindEnum": "research.serializers.CAPTURED",
        "OutcomeEnum": "research.serializers.OUTCOMES",
        "VerdictEnum": "research.serializers.VERDICTS",
        "StoryStatusEnum": "newsroom.models.Story.Status",
        "StoryPriorityEnum": "newsroom.models.Story.Priority",
        "StoryAiKindEnum": "newsroom.services.AI_KINDS",
        "CorrectionKindEnum": "newsroom.models.Correction.Kind",
        "FrontRuleEnum": "newsroom.models.FrontSlot.Rule",
        "IssueStatusEnum": "newsroom.models.Issue.Status",
        "SubscriptionStatusEnum": "newsroom.models.Subscriber.Status",
        "IssueLevelEnum": "books.serializers.ISSUE_LEVELS",
        "BookTaskEnum": "books.serializers.TASK_CHOICES",
        "HandoffKindEnum": "outboxdesk.serializers.KINDS",
        "SendableKindEnum": "outboxdesk.services.SENDABLE",
        "VoiceReaderEnum": "voice.serializers.READER_KEYS",
        "VoiceScopeEnum": "voice.serializers.SCOPES",
        "ClaimVerdictEnum": "outboxdesk.serializers.VERDICTS",
        "OutboxRunStatusEnum": "outboxdesk.models.Status",
        "JobStatusEnum": "jobs.models.Job.Status",
        "ContentSourceEnum": "sites.models.ManagedSite.ContentSource",
        "SiteRenderEnum": "sites.models.ManagedSite.Render",
        "JekyllServerEnum": "sites.models.ManagedSite.Server",
        "DistributionKindEnum": "distribution.models.Kind",
        "DistributionPostKindEnum": "distribution.models.POST_KINDS",
        "DistributionPostStatusEnum": "distribution.models.DistributionPost.Status",
        "DistributionOriginEnum": "distribution.models.DistributionPost.Origin",
        "DistributionLedgerStateEnum": "distribution.models.LEDGER_STATES",
        "DistributionGuardLevelEnum": "distribution.serializers.LEVELS",
        "ReputationReplyStatusEnum": "reputation.models.Reply.Status",
        "ReputationReplyOriginEnum": "reputation.models.Reply.Origin",
        "ReputationEditStatusEnum": "reputation.models.ProfileEdit.Status",
        "ReputationSentimentEnum": "reputation.serializers.SENTIMENT_CHOICES",
        "AutomationOnErrorEnum": "automations.models.Automation.ON_ERROR",
        "AutomationRunStatusEnum": "automations.models.AutomationRun.STATUSES",
        "AutomationRunTriggerEnum": "automations.models.AutomationRun.TRIGGERS",
        "AuditKindEnum": "aieo.models.Audit.KINDS",
        "AuditMethodEnum": "aieo.models.Audit.METHODS",
        "AuditStatusEnum": "aieo.models.Audit.STATUSES",
        "CitationCheckStatusEnum": "aieo.models.CitationCheck.STATUSES",
        "ConnectorKindEnum": "aieo.models.Connector.KINDS",
        "ConnectorStatusEnum": "aieo.models.Connector.STATUSES",
        "RewriteModeEnum": "aieo.serializers.MODES",
        "RewriteStyleEnum": "aieo.serializers.STYLES",
        "AieoAgentGroupEnum": "aieo.serializers.GROUPS",
        "TokenScopeEnum": "accounts.models.SCOPES",
        "TokenStateEnum": "accounts.serializers.TOKEN_STATES",
        "SwitchSemanticsEnum": "switches.serializers.SEMANTICS",
        "SwitchOnOffEnum": "switches.serializers.ON_OFF",
        "SwitchEffectiveEnum": "switches.serializers.EFFECTIVE",
        "SwitchLiveStateEnum": "switches.serializers.LIVE_STATES",
        "SwitchMapStateEnum": "switches.serializers.MAP_STATES",
        "SwitchActionEnum": "switches.serializers.ACTIONS",
        "SwitchScopeEnum": "switches.serializers.SCOPES",
        "SwitchHubSourceEnum": "switches.serializers.HUB_SOURCES",
    },
    "SWAGGER_UI_DIST": "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5",
}
API_DOCS_ENABLED = env.bool("API_DOCS_ENABLED", default=True)

# ── Browser origins (UPS-BE-06) ─────────────────────────────────────────────
# An allowlist, never `*` with credentials (the `ops.E001` check refuses it).
# Only the API paths answer cross-origin; the admin stays same-origin.
CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])
CORS_ALLOW_CREDENTIALS = env.bool("CORS_ALLOW_CREDENTIALS", default=False)
CORS_URLS_REGEX = r"^/(api|graphql|mcp)/.*$"
CORS_ALLOW_HEADERS = [*cors_default_headers, "traceparent", "x-request-id", "mcp-protocol-version"]
CORS_EXPOSE_HEADERS = ["X-Request-Id", "X-App-Version", "traceparent", "Retry-After"]

# ── Security headers (UPS-OPS-23) ───────────────────────────────────────────
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
PERMISSIONS_POLICY = env("PERMISSIONS_POLICY", default="camera=(), microphone=(), geolocation=(), payment=(), usb=()")
# Report-only to start: the Wagtail admin inlines scripts and styles, so an
# enforced policy is a later step, taken once the reports have been read.
CSP_REPORT_ONLY = env(
    "CSP_REPORT_ONLY",
    default="default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; base-uri 'self'; form-action 'self'",
)
CSP_REPORT_URI = env("CSP_REPORT_URI", default="")
CSRF_FAILURE_VIEW = "ops.errors.csrf_failure"

# ── Error reporting (UPS-OPS-13): on only when a DSN is set ─────────────────
SENTRY_DSN = env("SENTRY_DSN", default="")
SENTRY_ENVIRONMENT = env("SENTRY_ENVIRONMENT", default="development")
SENTRY_TRACES_SAMPLE_RATE = env.float("SENTRY_TRACES_SAMPLE_RATE", default=0.0)

# ── Celery: the agent runner and the outbox relay ───────────────────────────
REDIS_URL = env("REDIS_URL", default="redis://localhost:6379/0")
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default=REDIS_URL)
CELERY_RESULT_BACKEND = None
CELERY_TASK_ALWAYS_EAGER = env.bool("CELERY_TASK_ALWAYS_EAGER", default=False)
CELERY_TASK_ACKS_LATE = True
# The worker, beat and relay log through LOGGING below, not Celery's own setup.
CELERY_WORKER_HIJACK_ROOT_LOGGER = False
# The outbox relay runs as its own process (`manage.py relay_outbox`, the
# compose `relay` service); beat schedules the nightly graph job and, every
# minute, the scheduled publishes that have come due (cms/tasks.py).
CELERY_BEAT_SCHEDULE = {
    "viewed-together-nightly": {"task": "graph.tasks.build_viewed_together", "schedule": crontab(hour=3, minute=17)},
    "publish-scheduled": {"task": "cms.tasks.publish_scheduled", "schedule": 60.0},
    # The research library's feed subscriptions that are due (research/tasks.py).
    "research-feeds": {"task": "research.tasks.refresh_feeds", "schedule": 300.0},
    # The outbox harness's belt: one relay pass a minute delivers what stations sent (outboxdesk/tasks.py).
    "outbox-belt": {"task": "outboxdesk.tasks.deliver_belt", "schedule": 60.0},
    # Aggregate statistics for every LinkedIn channel's published posts, once a day (distribution/tasks.py).
    "distribution-statistics": {"task": "distribution.tasks.ingest_statistics", "schedule": crontab(hour=4, minute=23)},
    # Distribution's attempts that are over without their worker saying so: a send whose worker died, a post no
    # worker took, an email post whose newsletter issue the newsroom sent or failed (distribution/tasks.py).
    "distribution-settle": {"task": "distribution.tasks.settle_posts", "schedule": 60.0},
    # Distribution's release queue: the approved posts whose slot or chosen time has come, through every gate, as
    # their scheduler's publish (distribution/services.py `release_due`, issue #89).
    "distribution-release": {"task": "distribution.tasks.release_posts", "schedule": 60.0},
    # The automations whose schedule came due: one dispatcher reads every cron line (automations/tasks.py).
    "automations-schedule": {"task": "automations.tasks.tick", "schedule": 60.0},
    # AIEO's tracked citation questions that are due, asked of every engine again (aieo/tasks.py).
    "aieo-citations": {"task": "aieo.tasks.check_citations", "schedule": 3600.0},
    # Every connected Google Business Profile's public profile and reviews, read again (reputation/tasks.py).
    "reputation-sync": {"task": "reputation.tasks.sync_all", "schedule": crontab(minute=41)},
}
# A research fetch waits on someone else's server, so it runs on a queue of its own, which only the
# `research-worker` service consumes (docker-compose.yml): a slow site never holds the worker that runs agents and
# publishes pages. An automation's run joins it, since its webhooks and email wait on someone else's server too, and
# so does an AIEO audit of a URL or a site (queued there by aieo/services.py `limits`).
CELERY_TASK_ROUTES = {
    **{f"research.tasks.{task}": {"queue": "research"} for task in ("fetch_source", "refresh_feed")},
    "automations.tasks.execute_run": {"queue": "research"},
}
# Every agent run executes once and ends (#62, W1-9). `run_agent` stops at AGENT_RUN_SOFT_SECONDS
# (SoftTimeLimitExceeded fails the run; the hard limit is 30 seconds later), unless the caller passes its own (AIEO
# does). A run no worker will finish — its worker died, or the broker lost its message — is failed by beat once it has
# been queued or running for AGENT_RUN_STALE_SECONDS, so the brief or reply it was filling settles. That line must
# outlast every run's hard limit, AIEO_RUN_TIME_LIMIT's too: a duplicate delivery also treats a run running past it as
# lost, and one inside it as another worker's (agents/runner.py).
AGENT_RUN_SOFT_SECONDS = env.int("AGENT_RUN_SOFT_SECONDS", default=900)
AGENT_RUN_STALE_SECONDS = env.int("AGENT_RUN_STALE_SECONDS", default=3600)
CELERY_BEAT_SCHEDULE["agent-runs-settle"] = {"task": "agents.tasks.settle_stale_runs", "schedule": 300.0}

# ── The agent harness (agents/README.md) ────────────────────────────────────
# LLM_BACKEND: recorded (fixtures; the test default) | fake | litellm
LLM_BACKEND = env("LLM_BACKEND", default="recorded")
LLM_RECORDINGS_DIR = env("LLM_RECORDINGS_DIR", default=str(BASE_DIR / "agents" / "recordings"))
# With LLM_BACKEND=litellm, also write every completion as a recording.
LLM_RECORD = env.bool("ZER0_LLM_RECORD", default=False)
# Promotion from `suggest` to `draft`/`auto` needs this accept rate over at
# least this many decided suggestions, plus a passing eval suite.
AGENT_PROMOTION_ACCEPT_RATE = env.float("AGENT_PROMOTION_ACCEPT_RATE", default=0.8)
AGENT_PROMOTION_MIN_DECISIONS = env.int("AGENT_PROMOTION_MIN_DECISIONS", default=10)
AGENT_DEFINITIONS_DIR = BASE_DIR / "agents" / "definitions"

# ── The AI content layer (ai/README.md) ─────────────────────────────────────
# AI_PROVIDERS: slug → dotted path of a provider adapter, merged over the six
# built in (ai/providers/__init__.py); "" disables one.
AI_PROVIDERS: dict[str, str] = {}
# The provider a request uses when no ProviderConfig row is flagged default.
AI_DEFAULT_PROVIDER = env("AI_DEFAULT_PROVIDER", default="claude_code")
# Fernet keys for provider credentials, distribution's channel credentials,
# automations' webhook secrets and AIEO's connector credentials, the newest
# first; none derives one from SECRET_KEY (ai/crypto.py). Rotate with
# `manage.py rotate_ai_credentials`, which re-encrypts them all.
AI_CREDENTIAL_KEYS = env.list("AI_CREDENTIAL_KEYS", default=[])

# ── Books (books/README.md) ─────────────────────────────────────────────────
# The library the books' generated `library/<slug>/` files live in (import_books
# reads it, export_books writes it) — packages/books/library/ until PLAN G11
# decides its permanent home — and the site key of the site root they live under.
BOOKS_LIBRARY_DIR = Path(env("BOOKS_LIBRARY_DIR", default=str(REPO_ROOT / "packages" / "books" / "library")))
BOOKS_SITE_KEY = env("BOOKS_SITE_KEY", default="library")

# ── Sites (sites/README.md) ─────────────────────────────────────────────────
# Where checkouts outside this repository may be registered from (one or two
# levels down, as the Rails fleet CMS discovered them); unset, only the
# repository's own sites can be.
SITES_DIR = env("SITES_DIR", default="")
# ── Distribution (distribution/README.md) ───────────────────────────────────
# A publish needs a person's approval, an armed channel (its own setting) and the deployment's switch for the
# channel's kind — the environment of the process doing it, never a file or a row: ZER0_LINKEDIN_PUBLISH (as the
# LinkedIn lane always had), ZER0_X_PUBLISH, ZER0_WORDPRESS_PUBLISH, ZER0_GITHUB_PR_PUBLISH, ZER0_EMAIL_PUBLISH.
DISTRIBUTION_ARMED = {
    kind
    for kind, variable in (
        ("linkedin", "ZER0_LINKEDIN_PUBLISH"),
        ("x", "ZER0_X_PUBLISH"),
        ("wordpress", "ZER0_WORDPRESS_PUBLISH"),
        ("github_pr", "ZER0_GITHUB_PR_PUBLISH"),
        ("email", "ZER0_EMAIL_PUBLISH"),
    )
    if env.bool(variable, default=False)
}
# Substack (distribution/substack/, docs/SUBSTACK.md). Substack has no public write API: the sanctioned routes
# (`manage.py substack feed|copy`) need only the publication's address and the base of chapters' canonical URLs. The
# unofficial adapter (`substack sync`) is off unless ZER0_SUBSTACK_UNOFFICIAL is on, authenticates with a session
# cookie from the environment only (never a file or a row), and publishes only when ZER0_SUBSTACK_PUBLISH is on too.
SUBSTACK_PUBLICATION_URL = env("SUBSTACK_PUBLICATION_URL", default="")
SUBSTACK_CANONICAL_BASE = env("SUBSTACK_CANONICAL_BASE", default="")
SUBSTACK_SESSION_COOKIE = env("SUBSTACK_SESSION_COOKIE", default="")
ZER0_SUBSTACK_UNOFFICIAL = env.bool("ZER0_SUBSTACK_UNOFFICIAL", default=False)
ZER0_SUBSTACK_PUBLISH = env.bool("ZER0_SUBSTACK_PUBLISH", default=False)
# The platform's LinkedIn app (connecting an account, refreshing and introspecting its token), and the address
# LinkedIn returns the account's owner to when it is not this request's origin + /api/v2/distribution/oauth/linkedin/.
LINKEDIN_CLIENT_ID = env("LINKEDIN_CLIENT_ID", default="")
LINKEDIN_CLIENT_SECRET = env("LINKEDIN_CLIENT_SECRET", default="")
LINKEDIN_REDIRECT_URI = env("ZER0_CMS_LINKEDIN_REDIRECT_URI", default="")
# The platform's X app (OAuth 2.0: connecting an account through X's consent screen and renewing its two-hour token),
# and the address X returns the account's owner to when it is not this request's origin + /api/v2/distribution/oauth/x/.
# The site lane's X_API_KEY and X_API_SECRET are another app's, OAuth 1.0a's, and the platform never reads them.
X_CLIENT_ID = env("X_CLIENT_ID", default="")
X_CLIENT_SECRET = env("X_CLIENT_SECRET", default="")
X_REDIRECT_URI = env("ZER0_CMS_X_REDIRECT_URI", default="")

# ── Reputation (reputation/README.md) ───────────────────────────────────────
# The platform's Google OAuth client (a Cloud project with the Business Profile APIs enabled — Google approves the
# project before any quota is granted), and the address Google returns the business's owner to when it is not this
# request's origin + /api/v2/reputation/oauth/google/. A reply or a profile edit goes to Google only when a person
# approved it, the profile is armed (its own setting) and the deployment arms Google: ZER0_GBP_PUBLISH.
GOOGLE_BUSINESS_CLIENT_ID = env("GOOGLE_BUSINESS_CLIENT_ID", default="")
GOOGLE_BUSINESS_CLIENT_SECRET = env("GOOGLE_BUSINESS_CLIENT_SECRET", default="")
GOOGLE_BUSINESS_REDIRECT_URI = env("ZER0_CMS_GOOGLE_BUSINESS_REDIRECT_URI", default="")
REPUTATION_ARMED = env.bool("ZER0_GBP_PUBLISH", default=False)
# How many reviews of one profile the reputation agent drafts for by itself in a day (the new-review consumer); a
# person asks for the rest. Each run keeps its own budget (agents/definitions/reputation.yaml).
REPUTATION_AUTO_DRAFT_PER_DAY = env.int("REPUTATION_AUTO_DRAFT_PER_DAY", default=20)
# A simulated Business Profile in place of Google (reputation/simulator/, `python -m reputation.simulator`), for
# demos and tests: the same declared calls go to it. Only this machine or a service on its network is accepted
# (google/client.py `simulator`), and the studio marks every profile "simulated" while it is set.
GOOGLE_BUSINESS_SIMULATOR = env("ZER0_GBP_SIMULATOR", default="")

# ── The graph (graph/README.md) ─────────────────────────────────────────────
# EMBEDDING_BACKEND: hashing (offline, deterministic) | litellm (or any provider that embeds)
EMBEDDING_BACKEND = env("EMBEDDING_BACKEND", default="hashing")
EMBEDDING_MODEL = env("EMBEDDING_MODEL", default="hashing-256")
EMBEDDING_DIMENSIONS = env.int("EMBEDDING_DIMENSIONS", default=256)
# An agent-proposed edge at or above this confidence is written; below, it
# becomes a Suggestion for an editor.
GRAPH_EDGE_AUTO_THRESHOLD = env.float("GRAPH_EDGE_AUTO_THRESHOLD", default=0.85)

# ── Ideas and research (ideas/README.md, research/README.md) ────────────────
# How alike two ideas' vectors must be to share a cluster, and to be offered as
# duplicates to merge (cosine; tune them to the embedding model).
IDEAS_CLUSTER_THRESHOLD = env.float("IDEAS_CLUSTER_THRESHOLD", default=0.5)
IDEAS_DUPLICATE_THRESHOLD = env.float("IDEAS_DUPLICATE_THRESHOLD", default=0.85)
# What the research fetcher sends and how much it takes (research/fetch.py).
RESEARCH_USER_AGENT = env("RESEARCH_USER_AGENT", default="zer0-cms-research/1.0 (+https://github.com/bamr87/zer0-CMS)")
RESEARCH_MAX_BYTES = env.int("RESEARCH_MAX_BYTES", default=5 * 1024 * 1024)
RESEARCH_FETCH_TIMEOUT = env.float("RESEARCH_FETCH_TIMEOUT", default=20.0)
RESEARCH_UPLOAD_MAX_BYTES = env.int("RESEARCH_UPLOAD_MAX_BYTES", default=10 * 1024 * 1024)
# How long one fetch task may run in all — robots.txt and the page, each within RESEARCH_FETCH_TIMEOUT, and the
# extraction — before Celery stops it (soft; the hard limit is 30 seconds later).
RESEARCH_TASK_TIME_LIMIT = env.int("RESEARCH_TASK_TIME_LIMIT", default=120)

# ── Automations (automations/README.md) ─────────────────────────────────────
# How many emails one person's automations may send in an hour, all of them together (recipients counted).
AUTOMATIONS_EMAILS_PER_HOUR = env.int("AUTOMATIONS_EMAILS_PER_HOUR", default=100)

# ── AIEO (aieo/README.md) ───────────────────────────────────────────────────
# The visual audit: a screenshot in a headless browser (Playwright 1.48 or later, an optional install) whose every
# request goes through the research fetcher's guard, with no network of its own; off unless set.
AIEO_VISUAL_AUDIT = env.bool("AIEO_VISUAL_AUDIT", default=False)
# Seconds an audit's or a rewrite's run may take before Celery stops it (soft; the hard limit is 30 seconds later):
# scoring a long text is slow, and a site's crawl waits on someone else's server — for half of it at most, on the
# research queue (aieo/services.py `limits`).
AIEO_RUN_TIME_LIMIT = env.int("AIEO_RUN_TIME_LIMIT", default=900)
# Seconds a GA4, Search Console or DataForSEO request may take (aieo/connectors.py).
AIEO_CONNECTOR_TIMEOUT = env.float("AIEO_CONNECTOR_TIMEOUT", default=30.0)
# The citability review (the `aieo` agent as a workflow task) passes a page that scores at least this.
AIEO_REVIEW_MIN_SCORE = env.float("AIEO_REVIEW_MIN_SCORE", default=40.0)

# ── Content switches (switches/README.md) ───────────────────────────────────
# Where the hub's switch map (bamr87/bamr87 `_data/fleet.yml`) is read: a local checkout of the hub when this is set,
# else GitHub. The API's address and how long one of its calls may take; the credential is a person's, set in the
# studio and kept encrypted (never the environment's).
SWITCHES_HUB_CHECKOUT = env("ZER0_HUB_CHECKOUT", default="")
SWITCHES_GITHUB_API = env("ZER0_GITHUB_API", default="https://api.github.com")
SWITCHES_GITHUB_TIMEOUT = env.float("ZER0_GITHUB_TIMEOUT", default=10.0)

# ── Events (outbox/README.md, schemas/events/) ──────────────────────────────
EVENTS_SCHEMA_DIR = REPO_ROOT / "schemas" / "events"
EVENTS_SCHEMA_BASE_URI = "https://github.com/bamr87/zer0-CMS/blob/main/schemas/events/"
EVENTS_SOURCE = "zer0-cms/content"
EVENTS_STREAM = env("EVENTS_STREAM", default="zer0:content")
# OUTBOX_RELAY: redis (Redis Streams, PLAN-D6) | memory (tests)
OUTBOX_RELAY = env("OUTBOX_RELAY", default="redis")

# ── The outbox desk (outboxdesk/README.md, ADR 0007) ─────────────────────────
# The outbox harness (bamr87/outbox) run from the platform. Its belt lives in files that are the record — each
# station's outbox and inbox, the relay's ledger.jsonl and dead_letter.jsonl — under OUTBOX_BELT_ROOT; trials and
# claim checks write their arenas under OUTBOX_OUT_DIR (`runs/<run-id>/`, as the harness's `--out`). Compose keeps
# both on the `outbox-data` volume. The stations are the belt's (the e2e's by default); a person sends as the
# editor station, and a page going live is announced by the publisher station to OUTBOX_BELT_PUBLISHED_TO.
OUTBOX_OUT_DIR = Path(env("OUTBOX_OUT_DIR", default=str(BASE_DIR / "var" / "outbox")))
OUTBOX_BELT_ROOT = Path(env("OUTBOX_BELT_ROOT", default=str(OUTBOX_OUT_DIR / "belt")))
OUTBOX_BELT_STATIONS = env.list(
    "OUTBOX_BELT_STATIONS",
    default=["scout-a", "scout-b", "wire-scout", "planner", "drafter", "verifier", "editor", "publisher", "learner"],
)
OUTBOX_BELT_EDITOR = env("OUTBOX_BELT_EDITOR", default="editor")
OUTBOX_BELT_PUBLISHER = env("OUTBOX_BELT_PUBLISHER", default="publisher")
OUTBOX_BELT_PUBLISHED_TO = env.list("OUTBOX_BELT_PUBLISHED_TO", default=["learner", "ledger"])

# ── MCP (mcp_server/README.md) ──────────────────────────────────────────────
# Origins a browser-based MCP client may call from; a request with any other
# Origin header is refused (MCP's DNS-rebinding rule). No Origin header —
# a CLI, an IDE, the Rails app — is allowed.
MCP_ALLOWED_ORIGINS = env.list("MCP_ALLOWED_ORIGINS", default=["http://localhost:8000", "http://127.0.0.1:8000"])

# ── Logging (UPS-OPS-10..12; ops/logging.py) ────────────────────────────────
# LOG_FORMAT=json writes one object per line with ts/level/msg/logger/
# request_id/trace_id/app/version; text is the human format. Both redact
# tokens and Authorization values, and every record carries the request id.
LOG_LEVEL = env("LOG_LEVEL", default="INFO")
LOG_FORMAT = env("LOG_FORMAT", default="text")
if LOG_FORMAT not in ("json", "text"):
    LOG_FORMAT = "text"
# Django's error reports (the technical 500 page, the mails to admins) redact
# token shapes in frame variables and hide `sensitive_variables` in development too.
DEFAULT_EXCEPTION_REPORTER_FILTER = "ops.logging.ExceptionReporterFilter"
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "context": {"()": "ops.logging.ContextFilter"},
        "redact": {"()": "ops.logging.RedactionFilter"},
    },
    "formatters": {
        "text": {
            "()": "ops.logging.TextFormatter",
            "fmt": "%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s",
        },
        "json": {"()": "ops.logging.JsonFormatter", "app": APP_NAME, "version": APP_VERSION},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "filters": ["context", "redact"], "formatter": LOG_FORMAT}
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        # Wagtail logs every page action and every background task at INFO; the
        # audit trail is in the database (log entries, agent runs), not stdout.
        **{
            name: {"level": env("WAGTAIL_LOG_LEVEL", default="WARNING")}
            for name in ("wagtail", "django_tasks", "modelsearch")
        },
        # One line per request (ops.middleware.AccessLogMiddleware).
        "ops.access": {"level": "INFO"},
    },
}
