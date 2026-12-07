"""Fixtures for reputation's tests: people with and without the rights a
profile needs, a site, a connected profile, and Google Business Profile as
recorded HTTP (respx — a request no route answers fails the test). Nothing
reaches Google."""

import json
from datetime import UTC, datetime

import pytest
import respx
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from wagtail.models import GroupPagePermission, Page, Site

from reputation.google import plan
from reputation.models import Profile
from tests.ai.conftest import api, worker  # noqa: F401 — shared fixtures

ACCOUNT = "accounts/111"
LOCATION = "locations/222"
ACCESS = "ya29.ACCESS-0123456789"
REFRESH = "1//REFRESH-0123456789"
APP = {
    "GOOGLE_BUSINESS_CLIENT_ID": "gcid.apps.googleusercontent.com",
    "GOOGLE_BUSINESS_CLIENT_SECRET": "GOCSPX-secret-0123",
}
REVIEWS = f"https://{plan.REVIEWS_HOST}/v4/{ACCOUNT}/{LOCATION}/reviews"
LOCATION_URL = f"https://{plan.INFO_HOST}/v1/{LOCATION}"
NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)

LOCATION_JSON = {
    "name": LOCATION,
    "title": "Northwind Plumbing",
    "storefrontAddress": {
        "addressLines": ["1 Main St"],
        "locality": "Springfield",
        "administrativeArea": "CO",
        "postalCode": "80000",
    },
    "websiteUri": "https://northwind.example",
    "phoneNumbers": {"primaryPhone": "+1 555-0100", "additionalPhones": ["+1 555-0199"]},
    "regularHours": {
        "periods": [
            {"openDay": "TUESDAY", "openTime": {"hours": 8}, "closeDay": "TUESDAY", "closeTime": {"hours": 17}},
            {
                "openDay": "MONDAY",
                "openTime": {"hours": 8, "minutes": 30},
                "closeDay": "MONDAY",
                "closeTime": {"hours": 17},
            },
        ]
    },
    "profile": {"description": "Plumbing for homes and small offices."},
    "categories": {"primaryCategory": {"name": "categories/gcid:plumber", "displayName": "Plumber"}},
    "metadata": {
        "mapsUri": "https://maps.google.com/?cid=1",
        "newReviewUri": "https://g.page/r/abc/review",
        "placeId": "ChIJ1",
    },
}


def review_json(
    rid, rating, text, *, name="Dana Whitfield", created="2026-11-20T10:00:00Z", reply=None, anonymous=False
):
    stars = {1: "ONE", 2: "TWO", 3: "THREE", 4: "FOUR", 5: "FIVE"}[rating]
    data = {
        "name": f"{ACCOUNT}/{LOCATION}/reviews/{rid}",
        "reviewId": rid,
        "reviewer": {"displayName": name, "isAnonymous": anonymous},
        "starRating": stars,
        "comment": text,
        "createTime": created,
        "updateTime": created,
    }
    if reply:
        data["reviewReply"] = {"comment": reply[0], "updateTime": reply[1]}
    return data


def person(username, *, perms=(), pages=True):
    """A person; `pages` gives them add/change/publish at the root (so they edit every site)."""
    user = get_user_model().objects.create_user(username, password="pw")
    user.user_permissions.add(
        *(Permission.objects.get(content_type__app_label="reputation", codename=c) for c in perms)
    )
    if pages:
        group, _ = Group.objects.get_or_create(name="Reputation test editors")
        for codename in ("add_page", "change_page", "publish_page"):
            GroupPagePermission.objects.get_or_create(
                group=group,
                page=Page.get_first_root_node(),
                permission=Permission.objects.get(content_type__app_label="wagtailcore", codename=codename),
            )
        user.groups.add(group)
    return get_user_model().objects.get(pk=user.pk)


@pytest.fixture
def manager(db):
    """Manages profiles and responds to reviews."""
    return person("morgan", perms=("change_profile", "respond_review"))


@pytest.fixture
def responder(db):
    """Responds to reviews; manages no profile."""
    return person("riley", perms=("respond_review",))


@pytest.fixture
def writer(db):
    """Edits the site's pages: sees its reviews and drafts replies, approves none."""
    return person("wren")


@pytest.fixture
def outsider(db):
    """No page rights and no reputation rights: sees nothing."""
    return person("olly", pages=False)


@pytest.fixture
def site(db):
    return Site.objects.filter(is_default_site=True).first() or Site.objects.first()


@pytest.fixture
def google_app(settings):
    for key, value in APP.items():
        setattr(settings, key, value)
    return settings


@pytest.fixture
def profile(site, manager, google_app):
    """Connected, with its location chosen, its token good for an hour, never synced."""
    row = Profile(site=site, name="Northwind", account=ACCOUNT, location=LOCATION, created_by=manager)
    row.set_credentials({"access_token": ACCESS, "refresh_token": REFRESH})
    row.expires_at = datetime(2099, 1, 1, tzinfo=UTC)
    row.choices = [{"location": LOCATION, "account": ACCOUNT, "title": "Northwind Plumbing"}]
    row.snapshot = {"location": LOCATION, "title": "Northwind Plumbing"}
    row.save()
    return row


@pytest.fixture
def google():
    """Google as recorded HTTP; each test adds the routes it needs."""
    with respx.mock(assert_all_called=False) as router:
        yield router


def reviews_page(*reviews, average=None, total=None, token=None):
    body = {"reviews": list(reviews)}
    if average is not None:
        body["averageRating"] = average
    body["totalReviewCount"] = total if total is not None else len(reviews)
    if token:
        body["nextPageToken"] = token
    return body


def body_of(call) -> dict:
    return json.loads(call.request.content or b"{}")
