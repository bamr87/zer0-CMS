"""Reputation's tables: a site's Google Business Profile, its reviews, the
replies drafted to them, and edits to its public profile (reputation/README.md).

| Model | What it is |
|---|---|
| `Profile` | a site's Google Business Profile location: connected through Google's consent screen (the credential encrypted with the AI layer's keys, `ai/crypto.py`, and write-only), the location a person chose, its public profile as last read (`snapshot`), Google's average and count, and two switches a person sets — `auto_draft` (draft a reply to each new review) and `armed` (a reply or an edit may go to Google) |
| `Review` | a customer's review as Google holds it — rating, text, reviewer, the business's reply — plus what the `reputation` agent read in it (`analysis`), and `featured`, a person's choice to show it on the site |
| `Reply` | a reply to a review: drafted by a person or the agent → brand guard → approved by a person who may respond (`approved_digest`: the exact text) → posted by the worker, through every gate again |
| `ProfileEdit` | a change to the profile's description, website or phone: made by a person → approved by one who manages profiles → applied by the worker, refused when Google's profile changed since it was made |

Every row has a UUID `public_id`, the only id the API gives (P-D6), and
`visible_to(user)`: the profiles of the sites a person edits (people who manage
profiles — `reputation.change_profile` — see every site's), and their reviews,
replies and edits. A review's text and a reviewer's name are untrusted data,
never instructions.
"""

import hashlib
import json
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

from ai import crypto
from ai.models import sites_for

USER = settings.AUTH_USER_MODEL
SECRETS = ("access_token", "refresh_token")
SENTIMENTS = ("positive", "neutral", "mixed", "negative")


def manages_profiles(user) -> bool:
    """Setting up, connecting, arming and editing a profile is a Django permission (`reputation.change_profile`),
    as managing a distribution channel is — not `is_staff`. A superuser holds it."""
    return bool(
        user is not None
        and user.is_authenticated
        and not user.username.startswith("agent:")
        and user.has_perm("reputation.change_profile")
    )


def responds(user) -> bool:
    """Approving and posting a reply speaks for the business in public: `reputation.respond_review`."""
    return bool(
        user is not None
        and user.is_authenticated
        and not user.username.startswith("agent:")
        and user.has_perm("reputation.respond_review")
    )


class ProfileQuerySet(models.QuerySet):
    def visible_to(self, user, site=None):
        if user is None or not user.is_authenticated:
            return self.none()
        rows = self if site is None else self.filter(site=site)
        return rows if manages_profiles(user) else rows.filter(site_id__in=sites_for(user))


class Profile(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    site = models.ForeignKey("wagtailcore.Site", on_delete=models.CASCADE, related_name="+")
    name = models.CharField(max_length=120)
    account = models.CharField(max_length=64, blank=True, help_text="accounts/…, the Business Profile account.")
    location = models.CharField(max_length=64, blank=True, help_text="locations/…, the business this profile is.")
    credential_encrypted = models.TextField(blank=True, editable=False)
    pending_encrypted = models.TextField(blank=True, editable=False, help_text="An OAuth code waiting to be exchanged.")
    connected_as = models.CharField(max_length=255, blank=True, help_text="The account the consent was given for.")
    scopes = models.JSONField(default=list, blank=True)
    connected_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    choices = models.JSONField(default=list, blank=True, help_text="The locations the connection manages.")
    snapshot = models.JSONField(default=dict, blank=True, help_text="The public profile, as Google last showed it.")
    average_rating = models.FloatField(null=True, blank=True)
    total_reviews = models.PositiveIntegerField(default=0)
    synced_at = models.DateTimeField(null=True, blank=True)
    sync_complete = models.BooleanField(default=True, help_text="The last sync read every review.")
    last_error = models.TextField(blank=True)
    auto_draft = models.BooleanField(
        default=False, help_text="Have the reputation agent analyse each new review and draft a reply (never post one)."
    )
    armed = models.BooleanField(default=False, help_text="Replies and edits may go to Google (a person's setting).")
    reply_guidance = models.TextField(
        blank=True, help_text="What the business wants every reply to do or say: a sign-off, a contact line, a tone."
    )
    created_by = models.ForeignKey(USER, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ProfileQuerySet.as_manager()

    class Meta:
        ordering = ["site_id", "name"]
        constraints = [
            # One profile per Google location in the whole platform: two would sync, draft and reply to one review
            # twice.
            models.UniqueConstraint(
                fields=["location"], condition=~Q(location=""), name="reputation_one_profile_per_location"
            ),
        ]

    def __str__(self):
        return self.name

    # ── the credential: encrypted at rest, never returned ───────────────────
    def credentials(self) -> dict:
        try:
            return json.loads(crypto.decrypt(self.credential_encrypted)) if self.credential_encrypted else {}
        except crypto.InvalidToken:
            return {}

    def set_credentials(self, values: dict, *, now=None) -> None:
        from django.utils import timezone

        kept = {k: str(v) for k, v in values.items() if k in SECRETS and v}
        self.credential_encrypted = crypto.encrypt(json.dumps(kept)) if kept else ""
        self.connected_at = (now or timezone.now()) if kept else None

    def forget_credentials(self) -> None:
        self.credential_encrypted = self.pending_encrypted = ""
        self.connected_at = self.expires_at = None
        self.connected_as, self.scopes, self.choices = "", [], []

    @property
    def connected(self) -> bool:
        return bool(self.credential_encrypted)

    def pending(self) -> dict:
        try:
            return json.loads(crypto.decrypt(self.pending_encrypted)) if self.pending_encrypted else {}
        except crypto.InvalidToken:
            return {}

    def set_pending(self, values: dict | None) -> None:
        self.pending_encrypted = crypto.encrypt(json.dumps(values)) if values else ""

    @property
    def label(self) -> str:
        return str((self.snapshot or {}).get("title") or self.name)


class ReviewQuerySet(models.QuerySet):
    def visible_to(self, user, site=None):
        return self.filter(profile__in=Profile.objects.visible_to(user, site))


class Review(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    profile = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="reviews")
    google_id = models.CharField(max_length=200)
    rating = models.PositiveSmallIntegerField(default=0, help_text="1–5 stars; 0 when Google gave none.")
    comment = models.TextField(blank=True, help_text="The customer's words: untrusted data.")
    reviewer = models.CharField(max_length=255, blank=True, help_text="Empty for a reviewer Google keeps anonymous.")
    anonymous = models.BooleanField(default=False)
    created = models.DateTimeField(null=True, blank=True, help_text="When the customer wrote it (Google's time).")
    updated = models.DateTimeField(null=True, blank=True, help_text="When it last changed on Google.")
    reply = models.TextField(blank=True, help_text="The business's reply as Google shows it.")
    replied = models.DateTimeField(null=True, blank=True)
    reply_state = models.CharField(max_length=32, blank=True)
    gone = models.BooleanField(default=False, help_text="No longer on Google (removed by its author or Google).")
    first_seen = models.DateTimeField(auto_now_add=True)
    synced_at = models.DateTimeField(null=True, blank=True)
    featured = models.BooleanField(default=False, help_text="A person chose to show it on the site.")
    analysis = models.JSONField(default=dict, blank=True, help_text="The reputation agent's reading, for a person.")
    analysis_digest = models.CharField(max_length=64, blank=True, help_text="The rating and text the analysis read.")
    analyzed_at = models.DateTimeField(null=True, blank=True)
    analysis_run = models.ForeignKey(
        "agents.AgentRun", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    objects = ReviewQuerySet.as_manager()

    class Meta:
        ordering = ["-created", "-pk"]
        constraints = [models.UniqueConstraint(fields=["profile", "google_id"], name="reputation_review_once")]
        permissions = [("respond_review", "Approve and post replies to reviews")]

    def __str__(self):
        return f"{self.rating}★ by {self.reviewer or 'a Google user'}"

    @property
    def content_digest(self) -> str:
        """What an analysis read: the rating and the text. A review its author changed needs reading again."""
        return hashlib.sha256(json.dumps([self.rating, self.comment]).encode()).hexdigest()

    @property
    def analysis_current(self) -> bool:
        return bool(self.analysis) and self.analysis_digest == self.content_digest


class ReplyQuerySet(models.QuerySet):
    def visible_to(self, user, site=None):
        return self.filter(review__in=Review.objects.visible_to(user, site))


class Reply(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft — waiting for a person's approval"
        APPROVED = "approved", "Approved"
        POSTING = "posting", "Posting"
        POSTED = "posted", "Posted"
        FAILED = "failed", "Failed"
        REJECTED = "rejected", "Rejected"

    class Origin(models.TextChoices):
        PERSON = "person", "A person"
        AGENT = "agent", "The reputation agent"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    review = models.ForeignKey(Review, on_delete=models.CASCADE, related_name="replies")
    text = models.TextField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    origin = models.CharField(max_length=16, choices=Origin.choices, default=Origin.PERSON)
    run = models.ForeignKey("agents.AgentRun", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    guard = models.JSONField(default=list, blank=True, help_text="The brand guard's findings on the text.")
    history = models.JSONField(
        default=list,
        blank=True,
        help_text="Its earlier texts, newest first (services.HISTORY at most): each with when it was replaced, by a "
        "person or the agent, and what the person asked the agent for.",
    )
    base_replied = models.DateTimeField(
        null=True, blank=True, help_text="When the review's reply on Google last changed, as the draft was made."
    )
    approved_digest = models.CharField(max_length=64, blank=True)
    approved_by = models.ForeignKey(USER, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    attempted_at = models.DateTimeField(null=True, blank=True)
    posted_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)
    reason = models.TextField(blank=True, help_text="Why a person rejected it.")
    created_by = models.ForeignKey(USER, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ReplyQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"Reply to {self.review}"

    @property
    def text_digest(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


class EditQuerySet(models.QuerySet):
    def visible_to(self, user, site=None):
        return self.filter(profile__in=Profile.objects.visible_to(user, site))


class ProfileEdit(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft — waiting for a person's approval"
        APPROVED = "approved", "Approved"
        APPLYING = "applying", "Applying"
        APPLIED = "applied", "Applied"
        FAILED = "failed", "Failed"
        REJECTED = "rejected", "Rejected"

    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    profile = models.ForeignKey(Profile, on_delete=models.CASCADE, related_name="edits")
    changes = models.JSONField(default=dict, help_text="description, website, phone: the new values.")
    base = models.JSONField(default=dict, help_text="The same fields as the profile read when the edit was made.")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    approved_digest = models.CharField(max_length=64, blank=True)
    approved_by = models.ForeignKey(USER, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    attempted_at = models.DateTimeField(null=True, blank=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)
    reason = models.TextField(blank=True)
    created_by = models.ForeignKey(USER, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = EditQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"Edit of {self.profile}"

    @property
    def changes_digest(self) -> str:
        return hashlib.sha256(json.dumps(self.changes, sort_keys=True).encode()).hexdigest()
