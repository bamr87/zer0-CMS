"""Reputation's API shapes (`/api/v2/reputation/`).

Rows travel by their UUID public id (`id`), a site by Wagtail's site id, a run
by its public id. A profile's credential never travels at all: Google's
consent screen sets it, and only `connected` comes back. Every serializer's
name starts with `Reputation`, so its OpenAPI component is unique across the
platform.
"""

from django.conf import settings
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from wagtail.models import Site

from . import services
from .models import SENTIMENTS, Profile, ProfileEdit, Reply, Review, manages_profiles, responds

LEVELS = [("error", "error"), ("warning", "warning"), ("info", "info")]
SENTIMENT_CHOICES = [(x, x) for x in SENTIMENTS]


class ReputationFindingSerializer(serializers.Serializer):
    level = serializers.ChoiceField(choices=LEVELS)
    message = serializers.CharField()


class ReputationBlockerSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    forceable = serializers.BooleanField()


class ReputationLocationSerializer(serializers.Serializer):
    """A location as the platform read it; a field Google did not give is empty."""

    location = serializers.CharField(help_text="locations/…")
    account = serializers.CharField(default="", help_text="accounts/…")
    title = serializers.CharField(default="")
    address = serializers.CharField(default="")
    website = serializers.CharField(default="")
    phone = serializers.CharField(default="")
    description = serializers.CharField(default="")
    category = serializers.CharField(default="")
    categories = serializers.ListField(child=serializers.CharField(), default=list)
    hours = serializers.ListField(child=serializers.CharField(), default=list)
    maps_uri = serializers.CharField(default="")
    review_uri = serializers.CharField(default="")
    place_id = serializers.CharField(default="")
    pending_edits = serializers.BooleanField(default=False)


class ReputationProfileSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="public_id", read_only=True)
    site = serializers.PrimaryKeyRelatedField(queryset=Site.objects.all())
    site_name = serializers.CharField(source="site.site_name", read_only=True)
    location = serializers.CharField(required=False, allow_blank=True, help_text="One of `choices`' locations.")
    choices = ReputationLocationSerializer(many=True, read_only=True)
    snapshot = serializers.SerializerMethodField(help_text="The public profile as Google last showed it.")
    connected = serializers.BooleanField(read_only=True)
    connecting = serializers.SerializerMethodField(help_text="Google came back; the worker is exchanging the code.")
    deployment_armed = serializers.SerializerMethodField(help_text="The deployment posts to Google (ZER0_GBP_PUBLISH).")
    simulated = serializers.SerializerMethodField(
        help_text="The deployment talks to a simulated Business Profile (ZER0_GBP_SIMULATOR), not Google."
    )
    can_manage = serializers.SerializerMethodField()
    can_respond = serializers.SerializerMethodField()
    unanswered = serializers.SerializerMethodField()

    class Meta:
        model = Profile
        fields = [
            "id",
            "site",
            "site_name",
            "name",
            "account",
            "location",
            "choices",
            "snapshot",
            "connected",
            "connecting",
            "connected_as",
            "connected_at",
            "average_rating",
            "total_reviews",
            "unanswered",
            "synced_at",
            "sync_complete",
            "last_error",
            "auto_draft",
            "armed",
            "reply_guidance",
            "deployment_armed",
            "simulated",
            "can_manage",
            "can_respond",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "account",
            "connected_as",
            "connected_at",
            "average_rating",
            "total_reviews",
            "synced_at",
            "sync_complete",
            "last_error",
            "created_at",
            "updated_at",
        ]

    @extend_schema_field(ReputationLocationSerializer(allow_null=True))
    def get_snapshot(self, row):
        return row.snapshot or None

    def get_connecting(self, row) -> bool:
        return bool(row.pending_encrypted)

    def get_deployment_armed(self, row) -> bool:
        return services.armed_for_google()

    def get_simulated(self, row) -> bool:
        return bool(settings.GOOGLE_BUSINESS_SIMULATOR)

    def get_can_manage(self, row) -> bool:
        return manages_profiles(self.context["request"].user)

    def get_can_respond(self, row) -> bool:
        return responds(self.context["request"].user)

    def get_unanswered(self, row) -> int:
        return row.reviews.filter(gone=False, reply="").count()

    def create(self, validated):
        return services.save_profile(self.context["request"].user, **validated)

    def update(self, row, validated):
        return services.save_profile(self.context["request"].user, profile=row, **validated)


class ReputationConnectSerializer(serializers.Serializer):
    url = serializers.URLField(read_only=True, help_text="Google's consent screen, for the business's owner.")


class ReputationAnalysisSerializer(serializers.Serializer):
    sentiment = serializers.ChoiceField(choices=SENTIMENT_CHOICES)
    topics = serializers.ListField(child=serializers.CharField())
    summary = serializers.CharField(allow_blank=True)
    needs_attention = serializers.BooleanField()
    language = serializers.CharField(allow_blank=True)


class ReputationWaitingSerializer(serializers.Serializer):
    id = serializers.UUIDField(source="public_id")
    status = serializers.ChoiceField(choices=Reply.Status.choices)


class ReputationReviewSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="public_id", read_only=True)
    profile = serializers.UUIDField(source="profile.public_id", read_only=True)
    profile_name = serializers.CharField(source="profile.label", read_only=True)
    analysis = serializers.SerializerMethodField(help_text="The reputation agent's reading of its current text.")
    analysis_run = serializers.UUIDField(source="analysis_run.public_id", read_only=True, default=None)
    waiting = serializers.SerializerMethodField(help_text="The reply waiting to be approved or posted, if one is.")

    class Meta:
        model = Review
        fields = [
            "id",
            "profile",
            "profile_name",
            "rating",
            "comment",
            "reviewer",
            "anonymous",
            "created",
            "updated",
            "reply",
            "replied",
            "reply_state",
            "gone",
            "featured",
            "analysis",
            "analyzed_at",
            "analysis_run",
            "waiting",
        ]
        read_only_fields = fields

    @extend_schema_field(ReputationAnalysisSerializer(allow_null=True))
    def get_analysis(self, row):
        return row.analysis if row.analysis_current else None

    @extend_schema_field(ReputationWaitingSerializer(allow_null=True))
    def get_waiting(self, row):
        waiting = services.open_reply(row)
        return ReputationWaitingSerializer(waiting).data if waiting else None


class ReputationFeatureSerializer(serializers.Serializer):
    featured = serializers.BooleanField(help_text="Show this review on the site (the public reviews file).")


class ReputationAskSerializer(serializers.Serializer):
    draft = serializers.BooleanField(default=True, help_text="Also draft a reply (else the analysis only).")
    instruction = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=services.INSTRUCTION_MAX,
        help_text="What the person wants from the draft, for the agent (with draft).",
    )


class ReputationReviseSerializer(serializers.Serializer):
    instruction = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=services.INSTRUCTION_MAX,
        help_text="What to change, for the agent. Needed unless fresh.",
    )
    fresh = serializers.BooleanField(
        default=False, help_text="Draft a new reply in its place instead of revising this one."
    )


class ReputationVersionSerializer(serializers.Serializer):
    text = serializers.CharField(help_text="The reply's text before it was replaced.")
    at = serializers.DateTimeField(help_text="When it was replaced.")
    by = serializers.CharField(help_text="Who replaced it: person or agent.")
    instruction = serializers.CharField(allow_blank=True, help_text="What the person asked the agent for, if anything.")


class ReputationRunSerializer(serializers.Serializer):
    runs = serializers.ListField(child=serializers.UUIDField(), help_text="The agent runs started.")


class ReputationReplySerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="public_id", read_only=True)
    review = serializers.SlugRelatedField(slug_field="public_id", queryset=Review.objects.all())
    run = serializers.UUIDField(source="run.public_id", read_only=True, default=None)
    guard = ReputationFindingSerializer(many=True, read_only=True)
    approved_by = serializers.CharField(source="approved_by.username", read_only=True, default=None)
    created_by = serializers.CharField(source="created_by.username", read_only=True, default=None)
    blockers = serializers.SerializerMethodField(help_text="What holds it back from Google now (gates.py).")
    history = ReputationVersionSerializer(many=True, read_only=True, help_text="Its earlier texts, newest first.")

    class Meta:
        model = Reply
        fields = [
            "id",
            "review",
            "text",
            "status",
            "origin",
            "run",
            "guard",
            "history",
            "approved_by",
            "approved_at",
            "posted_at",
            "error",
            "reason",
            "blockers",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "status",
            "origin",
            "approved_at",
            "posted_at",
            "error",
            "reason",
            "created_at",
            "updated_at",
        ]

    @extend_schema_field(ReputationBlockerSerializer(many=True))
    def get_blockers(self, row):
        return services.reply_preview(row) if row.status not in ("posted", "rejected") else []

    def validate_review(self, review):
        if not Review.objects.visible_to(self.context["request"].user).filter(pk=review.pk).exists():
            raise serializers.ValidationError("no such review")
        return review

    def create(self, validated):
        return services.draft_reply(validated["review"], self.context["request"].user, validated["text"])

    def update(self, row, validated):
        return services.edit_reply(row, self.context["request"].user, validated.get("text", row.text))


class ReputationReplyTextSerializer(serializers.Serializer):
    text = serializers.CharField(max_length=4096)


class ReputationReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, default="")


class ReputationForceSerializer(serializers.Serializer):
    force = serializers.BooleanField(default=False, help_text="Lift the gates a person may lift (gates.FORCEABLE).")


class ReputationEditSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="public_id", read_only=True)
    profile = serializers.SlugRelatedField(slug_field="public_id", queryset=Profile.objects.all())
    changes = serializers.DictField(
        child=serializers.CharField(allow_blank=True), help_text="description, website, phone."
    )
    base = serializers.DictField(child=serializers.CharField(allow_blank=True), read_only=True)
    approved_by = serializers.CharField(source="approved_by.username", read_only=True, default=None)
    created_by = serializers.CharField(source="created_by.username", read_only=True, default=None)
    blockers = serializers.SerializerMethodField()

    class Meta:
        model = ProfileEdit
        fields = [
            "id",
            "profile",
            "changes",
            "base",
            "status",
            "approved_by",
            "approved_at",
            "applied_at",
            "error",
            "reason",
            "blockers",
            "created_by",
            "created_at",
        ]
        read_only_fields = ["status", "approved_at", "applied_at", "error", "reason", "created_at"]

    @extend_schema_field(ReputationBlockerSerializer(many=True))
    def get_blockers(self, row):
        return services.edit_preview(row) if row.status not in ("applied", "rejected") else []

    def validate_profile(self, profile):
        if not Profile.objects.visible_to(self.context["request"].user).filter(pk=profile.pk).exists():
            raise serializers.ValidationError("no such profile")
        return profile

    def create(self, validated):
        return services.propose_edit(validated["profile"], self.context["request"].user, validated["changes"])


class ReputationCountSerializer(serializers.Serializer):
    month = serializers.CharField()
    count = serializers.IntegerField()
    average = serializers.FloatField(allow_null=True)


class ReputationTopicSerializer(serializers.Serializer):
    topic = serializers.CharField()
    count = serializers.IntegerField()
    average = serializers.FloatField(allow_null=True)


class ReputationWordSerializer(serializers.Serializer):
    word = serializers.CharField()
    count = serializers.IntegerField()


class ReputationInsightsSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    average = serializers.FloatField(allow_null=True)
    distribution = serializers.DictField(child=serializers.IntegerField(), help_text="Reviews per star, '1'…'5'.")
    replied = serializers.IntegerField()
    response_rate = serializers.FloatField(allow_null=True)
    median_reply_hours = serializers.FloatField(allow_null=True)
    unanswered = serializers.IntegerField()
    unanswered_negative = serializers.IntegerField()
    oldest_unanswered_days = serializers.IntegerField(allow_null=True)
    by_month = ReputationCountSerializer(many=True)
    analysed = serializers.IntegerField()
    sentiment = serializers.DictField(child=serializers.IntegerField())
    needs_attention = serializers.IntegerField()
    topics = ReputationTopicSerializer(many=True)
    keywords = ReputationWordSerializer(many=True)


class ReputationPublicFileSerializer(serializers.Serializer):
    path = serializers.CharField(help_text="Where a Jekyll site keeps it: _data/reviews.yml.")
    content = serializers.CharField(
        help_text="The featured reviews, Google's average and count, and its links, as YAML."
    )
