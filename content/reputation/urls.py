"""`/api/v2/reputation/`: reputation's router (reputation/views.py), the
insights across profiles and Google's OAuth callback; included from
config/urls.py and, for the OpenAPI document, from ops/openapi.py."""

from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter(trailing_slash=True)
router.include_root_view = False
router.register("profiles", views.ReputationProfileViewSet, basename="reputation-profile")
router.register("reviews", views.ReputationReviewViewSet, basename="reputation-review")
router.register("replies", views.ReputationReplyViewSet, basename="reputation-reply")
router.register("edits", views.ReputationEditViewSet, basename="reputation-edit")

urlpatterns = [
    path("oauth/google/", views.google_callback, name="reputation-google-callback"),
    path("insights/", views.insights, name="reputation-insights"),
    *router.urls,
]
