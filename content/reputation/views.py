"""`/api/v2/reputation/`: profiles and their connection to Google, reviews, the
replies drafted to them, profile edits, insights and the site's reviews file,
over REST, for the studio's Reputation area and the extension.

Thin views: each validates, calls `reputation.services` and serializes. They
serve people (`IsPerson`); rows come from `visible_to` only, so a row someone
may not see is a 404. Whatever reaches Google — exchanging the OAuth code,
syncing, posting a reply, applying an edit — answers `202` and runs on the
worker; the studio follows the row. A refusal is the envelope: 403 for a right
the person lacks, 409 with every blocker for a reply or edit that may not go.
"""

import time

from django.conf import settings
from django.http import HttpResponseRedirect
from django.urls import reverse
from django_filters import rest_framework as filters
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema, extend_schema_view
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from api.pages import IsPerson, service_errors
from ops.errors import Forbidden, NotFound
from ops.openapi import ERROR_RESPONSES

from . import serializers as s
from . import services
from .google.client import STATE_TTL
from .models import Profile, ProfileEdit, Reply, Review

SESSION_KEY = "reputation_oauth"


class Paged(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200


def redirect_uri(request) -> str:
    return settings.GOOGLE_BUSINESS_REDIRECT_URI or request.build_absolute_uri(reverse("reputation-google-callback"))


# ── profiles ───────────────────────────────────────────────────────────────


@extend_schema_view(
    list=extend_schema(summary="The Google Business Profiles of the sites a person works on"),
    create=extend_schema(summary="Set up a profile for a site (people who manage profiles)"),
)
class ReputationProfileViewSet(viewsets.ModelViewSet):
    lookup_field = "public_id"
    permission_classes = [IsPerson]
    serializer_class = s.ReputationProfileSerializer
    pagination_class = Paged
    filter_backends = [filters.DjangoFilterBackend]
    filterset_fields = ["site"]
    http_method_names = ["get", "post", "patch", "delete"]
    queryset = Profile.objects.select_related("site")

    def get_queryset(self):
        return self.queryset.visible_to(self.request.user)

    def perform_create(self, serializer):
        with service_errors():
            serializer.save()

    def perform_update(self, serializer):
        with service_errors():
            serializer.save()

    def perform_destroy(self, profile):
        services.delete_profile(profile, self.request.user)

    @extend_schema(
        request=None,
        responses={200: s.ReputationConnectSerializer, **ERROR_RESPONSES},
        summary="Start connecting the profile: Google's consent URL for the business's owner (state + PKCE)",
    )
    @action(detail=True, methods=["post"])
    def connect(self, request, public_id=None):
        profile = self.get_object()
        started = services.start_connect(profile, request.user, redirect_uri(request))
        waiting = request.session.get(SESSION_KEY, {})
        waiting = {k: v for k, v in waiting.items() if time.time() - v["at"] < STATE_TTL}
        waiting[started["state"]] = {"profile": profile.pk, "verifier": started["verifier"], "at": time.time()}
        request.session[SESSION_KEY] = waiting
        return Response({"url": started["url"]})

    @extend_schema(
        request=None,
        responses={200: s.ReputationProfileSerializer, **ERROR_RESPONSES},
        summary="Forget the profile's credential here, disarm it, and give the grant back to Google",
    )
    @action(detail=True, methods=["post"])
    def disconnect(self, request, public_id=None):
        profile = services.disconnect(self.get_object(), request.user)
        return Response(self.get_serializer(profile).data)

    @extend_schema(
        request=None,
        responses={202: s.ReputationProfileSerializer, **ERROR_RESPONSES},
        summary="Read the public profile and every review from Google now (on the worker)",
    )
    @action(detail=True, methods=["post"])
    def sync(self, request, public_id=None):
        profile = self.get_object()
        services.ask_sync(profile, request.user)
        return Response(self.get_serializer(profile).data, status=status.HTTP_202_ACCEPTED)

    @extend_schema(
        request=None,
        responses={202: s.ReputationRunSerializer, **ERROR_RESPONSES},
        summary="Have the reputation agent read the reviews it has not read yet (at most 25 runs; no replies)",
    )
    @action(detail=True, methods=["post"])
    def analyse(self, request, public_id=None):
        runs = services.analyse_unread(self.get_object(), request.user)
        return Response({"runs": [str(r.public_id) for r in runs]}, status=status.HTTP_202_ACCEPTED)

    @extend_schema(
        request=None,
        responses={200: s.ReputationInsightsSerializer, **ERROR_RESPONSES},
        summary="What the profile's reviews say: ratings, replies, months, sentiment, topics, words",
    )
    @action(detail=True, methods=["get"])
    def insights(self, request, public_id=None):
        return Response(services.insights_for([self.get_object()]))

    @extend_schema(
        request=None,
        responses={200: s.ReputationPublicFileSerializer, **ERROR_RESPONSES},
        summary="The site's reviews file: the reviews a person chose, Google's average and count, its links",
    )
    @action(detail=True, methods=["get"], url_path="public-file")
    def public_file(self, request, public_id=None):
        return Response({"path": "_data/reviews.yml", "content": services.public_yaml(self.get_object())})


@extend_schema(
    request=None,
    responses={302: None, **ERROR_RESPONSES},
    summary="Where Google returns the business's owner; the code is exchanged on the worker",
)
@api_view(["GET"])
@permission_classes([IsPerson])
def google_callback(request):
    """A state this session started less than ten minutes ago, once; then the code goes to the worker."""
    state = request.query_params.get("state", "")
    waiting = request.session.get(SESSION_KEY, {})
    saved = waiting.pop(state, None) if state else None
    request.session[SESSION_KEY] = waiting  # a state is single-use
    if saved is None or time.time() - saved["at"] > STATE_TTL:
        raise Forbidden("this connection was not started here, or it expired: start it again from the profile")
    profile = Profile.objects.visible_to(request.user).filter(pk=saved["profile"]).first()
    if profile is None:
        raise NotFound("no such profile")
    target = f"/studio/reputation/profiles/{profile.public_id}"
    if request.query_params.get("error"):
        services.connect_refused(
            profile, request.query_params.get("error_description") or request.query_params["error"]
        )
        return HttpResponseRedirect(target)
    with service_errors():
        services.finish_connect(
            profile,
            code=request.query_params.get("code", ""),
            verifier=saved["verifier"],
            redirect_uri=redirect_uri(request),
        )
    return HttpResponseRedirect(f"{target}?connecting=1")


@extend_schema(
    parameters=[OpenApiParameter("site", OpenApiTypes.INT, description="One site's profiles; else every one seen.")],
    responses={200: s.ReputationInsightsSerializer, **ERROR_RESPONSES},
    summary="What the reviews of every profile a person sees say, together",
)
@api_view(["GET"])
@permission_classes([IsPerson])
def insights(request):
    profiles = Profile.objects.visible_to(request.user)
    if site := request.query_params.get("site"):
        profiles = profiles.filter(site_id=site) if site.isdigit() else profiles.none()
    return Response(services.insights_for(profiles))


# ── reviews ────────────────────────────────────────────────────────────────


class ReviewFilter(filters.FilterSet):
    profile = filters.UUIDFilter(field_name="profile__public_id")
    site = filters.NumberFilter(field_name="profile__site")
    stars = filters.MultipleChoiceFilter(
        choices=[(str(n), str(n)) for n in range(1, 6)], method="filter_stars", help_text="One or more star ratings."
    )
    unanswered = filters.BooleanFilter(method="filter_unanswered", help_text="Only reviews with no reply on Google.")
    sentiment = filters.ChoiceFilter(choices=s.SENTIMENT_CHOICES, field_name="analysis__sentiment")
    attention = filters.BooleanFilter(field_name="analysis__needs_attention", help_text="Flagged by the agent.")
    featured = filters.BooleanFilter()
    gone = filters.BooleanFilter()

    class Meta:
        model = Review
        fields = ["profile", "site", "stars", "unanswered", "sentiment", "attention", "featured", "gone"]

    def filter_stars(self, rows, name, value):
        return rows.filter(rating__in=[int(v) for v in value]) if value else rows

    def filter_unanswered(self, rows, name, value):
        return rows.filter(reply="") if value else rows.exclude(reply="")


@extend_schema_view(
    list=extend_schema(summary="Reviews of the profiles a person sees, newest first"),
    retrieve=extend_schema(summary="A review, its analysis and the reply waiting for it"),
)
class ReputationReviewViewSet(viewsets.ReadOnlyModelViewSet):
    lookup_field = "public_id"
    permission_classes = [IsPerson]
    serializer_class = s.ReputationReviewSerializer
    pagination_class = Paged
    filter_backends = [filters.DjangoFilterBackend]
    filterset_class = ReviewFilter
    queryset = Review.objects.select_related("profile", "analysis_run")

    def get_queryset(self):
        return self.queryset.visible_to(self.request.user)

    @extend_schema(
        request=s.ReputationFeatureSerializer,
        responses={200: s.ReputationReviewSerializer, **ERROR_RESPONSES},
        summary="Show the review on the site, or stop showing it (people who may respond)",
    )
    @action(detail=True, methods=["post"])
    def feature(self, request, public_id=None):
        body = s.ReputationFeatureSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        review = services.set_featured(self.get_object(), request.user, body.validated_data["featured"])
        return Response(self.get_serializer(review).data)

    @extend_schema(
        request=s.ReputationAskSerializer,
        responses={202: s.ReputationRunSerializer, **ERROR_RESPONSES},
        summary="Have the reputation agent read the review and, with draft, draft a reply to approve",
    )
    @action(detail=True, methods=["post"])
    def ask(self, request, public_id=None):
        body = s.ReputationAskSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        run = services.ask_for_review(
            self.get_object(),
            request.user,
            draft=body.validated_data["draft"],
            instruction=body.validated_data["instruction"],
        )
        return Response({"runs": [str(run.public_id)]}, status=status.HTTP_202_ACCEPTED)


# ── replies ────────────────────────────────────────────────────────────────


class ReplyFilter(filters.FilterSet):
    review = filters.UUIDFilter(field_name="review__public_id")
    profile = filters.UUIDFilter(field_name="review__profile__public_id")
    site = filters.NumberFilter(field_name="review__profile__site")
    status = filters.MultipleChoiceFilter(choices=Reply.Status.choices, help_text="One or more statuses.")

    class Meta:
        model = Reply
        fields = ["review", "profile", "site", "status"]


@extend_schema_view(
    list=extend_schema(summary="Replies drafted, approved, posted or rejected"),
    create=extend_schema(summary="Draft a reply to a review (a draft; nothing is posted)"),
    retrieve=extend_schema(summary="A reply, with what holds it back from Google now"),
    partial_update=extend_schema(summary="Change a reply's text (an approved one becomes a draft again)"),
)
class ReputationReplyViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    lookup_field = "public_id"
    permission_classes = [IsPerson]
    serializer_class = s.ReputationReplySerializer
    pagination_class = Paged
    filter_backends = [filters.DjangoFilterBackend]
    filterset_class = ReplyFilter
    http_method_names = ["get", "post", "patch", "delete"]
    queryset = Reply.objects.select_related("review__profile", "run", "approved_by", "created_by")

    def get_queryset(self):
        return self.queryset.visible_to(self.request.user)

    def perform_create(self, serializer):
        with service_errors():
            serializer.save()

    def perform_update(self, serializer):
        with service_errors():
            serializer.save()

    def perform_destroy(self, reply):
        services.delete_reply(reply, self.request.user)

    def _row(self, reply):
        return Response(self.get_serializer(Reply.objects.get(pk=reply.pk)).data)

    @extend_schema(
        request=None, responses={200: s.ReputationReplySerializer, **ERROR_RESPONSES}, summary="Approve this exact text"
    )
    @action(detail=True, methods=["post"])
    def approve(self, request, public_id=None):
        return self._row(services.approve_reply(self.get_object(), request.user))

    @extend_schema(
        request=s.ReputationReviseSerializer,
        responses={202: s.ReputationRunSerializer, **ERROR_RESPONSES},
        summary="Have the reputation agent revise it as the person says, or draft a new one in its place",
    )
    @action(detail=True, methods=["post"])
    def revise(self, request, public_id=None):
        body = s.ReputationReviseSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        run = services.revise_reply(
            self.get_object(),
            request.user,
            instruction=body.validated_data["instruction"],
            fresh=body.validated_data["fresh"],
        )
        return Response({"runs": [str(run.public_id)]}, status=status.HTTP_202_ACCEPTED)

    @extend_schema(
        request=s.ReputationReasonSerializer,
        responses={200: s.ReputationReplySerializer, **ERROR_RESPONSES},
        summary="Reject it",
    )
    @action(detail=True, methods=["post"])
    def reject(self, request, public_id=None):
        body = s.ReputationReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._row(services.reject_reply(self.get_object(), request.user, body.validated_data["reason"]))

    @extend_schema(
        request=s.ReputationForceSerializer,
        responses={202: s.ReputationReplySerializer, **ERROR_RESPONSES},
        summary="Post the approved reply to Google (on the worker, through every gate again)",
    )
    @action(detail=True, methods=["post"], url_path="post", url_name="post")
    def post_reply(self, request, public_id=None):
        body = s.ReputationForceSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        reply = services.request_post(self.get_object(), request.user, force=body.validated_data["force"])
        return Response(self.get_serializer(Reply.objects.get(pk=reply.pk)).data, status=status.HTTP_202_ACCEPTED)


# ── profile edits ──────────────────────────────────────────────────────────


class EditFilter(filters.FilterSet):
    profile = filters.UUIDFilter(field_name="profile__public_id")
    status = filters.MultipleChoiceFilter(choices=ProfileEdit.Status.choices)

    class Meta:
        model = ProfileEdit
        fields = ["profile", "status"]


@extend_schema_view(
    list=extend_schema(summary="Edits to the profiles' public information"),
    create=extend_schema(summary="Propose an edit of the description, website or phone (people who manage profiles)"),
    retrieve=extend_schema(summary="An edit, with what holds it back from Google now"),
)
class ReputationEditViewSet(
    mixins.ListModelMixin, mixins.CreateModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    lookup_field = "public_id"
    permission_classes = [IsPerson]
    serializer_class = s.ReputationEditSerializer
    pagination_class = Paged
    filter_backends = [filters.DjangoFilterBackend]
    filterset_class = EditFilter
    queryset = ProfileEdit.objects.select_related("profile", "approved_by", "created_by")

    def get_queryset(self):
        return self.queryset.visible_to(self.request.user)

    def perform_create(self, serializer):
        with service_errors():
            serializer.save()

    def _row(self, edit):
        return Response(self.get_serializer(ProfileEdit.objects.get(pk=edit.pk)).data)

    @extend_schema(
        request=None,
        responses={200: s.ReputationEditSerializer, **ERROR_RESPONSES},
        summary="Approve these exact values",
    )
    @action(detail=True, methods=["post"])
    def approve(self, request, public_id=None):
        return self._row(services.approve_edit(self.get_object(), request.user))

    @extend_schema(
        request=s.ReputationReasonSerializer,
        responses={200: s.ReputationEditSerializer, **ERROR_RESPONSES},
        summary="Reject it",
    )
    @action(detail=True, methods=["post"])
    def reject(self, request, public_id=None):
        body = s.ReputationReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return self._row(services.reject_edit(self.get_object(), request.user, body.validated_data["reason"]))

    @extend_schema(
        request=s.ReputationForceSerializer,
        responses={202: s.ReputationEditSerializer, **ERROR_RESPONSES},
        summary="Apply the approved edit to Google's profile (on the worker, through every gate again)",
    )
    @action(detail=True, methods=["post"])
    def apply(self, request, public_id=None):
        body = s.ReputationForceSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        edit = services.request_apply(self.get_object(), request.user, force=body.validated_data["force"])
        return Response(self.get_serializer(ProfileEdit.objects.get(pk=edit.pk)).data, status=status.HTTP_202_ACCEPTED)
