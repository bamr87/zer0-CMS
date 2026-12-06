"""The Google Business Profile client (`reputation/google/`): the declared
plan and its two honesty checks, the gate that refuses an undeclared call, a
malformed resource name or another host before a socket opens, Google's
consent URL (offline access, PKCE), the token calls, retries that match what a
call can do twice, errors scrubbed of every credential, and the readers of
Google's JSON."""

from datetime import UTC, datetime

import httpx
import pytest
import respx

from distribution.linkedin.client import Response
from reputation.google import business, plan
from reputation.google.client import Client, HTTPError, OAuth, Refused, Session, UserToken, send

from .conftest import ACCOUNT, LOCATION, LOCATION_JSON, REVIEWS, review_json

NOWHERE = []


def test_every_call_returns_only_the_businesss_own_data_and_reaches_nothing_forbidden():
    assert plan.own_content_only()
    assert not any(plan.forbidden_path(call.path) for call in plan.CALLS)
    assert {call.host for call in plan.CALLS} <= set(plan.HOSTS)
    assert [c.id for c in plan.CALLS if c.write] == ["location_update", "reply"]
    assert "questions" not in plan.describe().lower().split("no q&a")[0]


def test_an_undeclared_call_a_bad_resource_name_or_another_host_never_opens_a_socket():
    def never(*args):
        NOWHERE.append(args)
        raise AssertionError("no socket")

    client = Client(bearer="ya29.token-0123456789", transport=never)
    with pytest.raises(Refused, match="not a declared"):
        client.request("delete_everything")
    with pytest.raises(Refused, match="location resource name"):
        client.request("location", path={"location": "locations/../accounts/1"})
    with pytest.raises(Refused, match="review resource name"):
        client.request("reply", path={"account": ACCOUNT, "location": LOCATION, "review": "a/b"})
    with pytest.raises(Refused, match="connect the profile"):
        Client(transport=never).request("accounts")
    with pytest.raises(Refused, match="only https"):
        send("GET", "https://evil.example/v1/accounts", {}, None)
    assert NOWHERE == []


def test_the_consent_url_asks_for_offline_access_with_state_and_pkce():
    url = OAuth("cid", "secret-0123456789").authorize_url(
        redirect_uri="https://cms.example/api/v2/reputation/oauth/google/", state="st4te", code_challenge="ch4llenge"
    )
    assert url.startswith(plan.AUTHORIZE_URL + "?")
    for part in (
        "access_type=offline",
        "prompt=consent",
        "state=st4te",
        "code_challenge=ch4llenge",
        "code_challenge_method=S256",
    ):
        assert part in url
    assert "business.manage" in url and "secret" not in url
    with pytest.raises(ValueError):
        OAuth("cid", "secret-0123456789").authorize_url(redirect_uri="cms.example/cb", state="s", code_challenge="c")


def test_the_token_endpoint_gets_the_app_in_the_form_once_and_its_errors_are_scrubbed():
    with respx.mock() as google:
        route = google.post("https://oauth2.googleapis.com/token").mock(
            side_effect=[
                httpx.Response(500, json={"error": "server_error", "error_description": "secret-0123456789 broke"}),
            ]
        )
        with pytest.raises(HTTPError) as e:
            OAuth("cid", "secret-0123456789", sleeper=lambda s: None).exchange(
                code="c0de", redirect_uri="https://cms.example/cb", code_verifier="v"
            )
        assert route.call_count == 1  # a code is single-use: never sent twice
        assert "secret-0123456789" not in str(e.value) and "[redacted]" in str(e.value)
        form = route.calls[0].request.content.decode()
        assert "client_secret=secret-0123456789" in form and "code_verifier=v" in form


def test_a_refused_renewal_says_connect_again():
    with respx.mock() as google:
        google.post("https://oauth2.googleapis.com/token").respond(
            400, json={"error": "invalid_grant", "error_description": "Token has been expired or revoked."}
        )
        with pytest.raises(HTTPError, match="connect the profile again"):
            OAuth("cid", "secret-0123456789").refresh(refresh_token="1//r")


def test_a_read_is_retried_and_so_is_an_idempotent_write():
    answers = iter(
        [
            Response(503),
            Response(200, {}, b'{"reviews": []}'),
            Response(503),
            Response(200, {}, b'{"comment": "Thanks"}'),
        ]
    )
    calls = []

    def transport(verb, url, headers, body):
        calls.append(verb)
        return next(answers)

    client = Client(bearer="ya29.token-0123456789", transport=transport, sleeper=lambda s: None)
    assert client.json("reviews", path={"account": ACCOUNT, "location": LOCATION}) == {"reviews": []}
    assert business.reply(client, ACCOUNT, LOCATION, "R1", "Thanks")["reply"] == "Thanks"
    assert calls == ["GET", "GET", "PUT", "PUT"]


def test_a_session_renews_a_lapsed_token_keeps_it_and_renews_once_on_a_401():
    kept = []
    with respx.mock() as google:
        google.post("https://oauth2.googleapis.com/token").respond(
            200, json={"access_token": "ya29.FRESH-0123456789", "expires_in": 3599}
        )
        accounts = google.get("https://mybusinessaccountmanagement.googleapis.com/v1/accounts").mock(
            side_effect=[
                httpx.Response(401, json={"error": {"code": 401, "message": "expired", "status": "UNAUTHENTICATED"}}),
                httpx.Response(200, json={"accounts": []}),
            ]
        )
        token = UserToken(
            access_token="ya29.OLD-0123456789",
            refresh_token="1//r-0123456789",
            client_id="cid",
            client_secret="secret-0123456789",
            expires_at=datetime(2099, 1, 1, tzinfo=UTC),
        )
        session = Session(token, keep=kept.append, sleeper=lambda s: None)
        assert session.run(business.accounts) == []
        assert accounts.calls[1].request.headers["Authorization"] == "Bearer ya29.FRESH-0123456789"
        assert [t.access_token for t in kept] == ["ya29.FRESH-0123456789"]
        assert kept[0].refresh_token == "1//r-0123456789"  # Google's refresh does not spend it


def test_googles_json_reads_as_the_platform_keeps_it():
    snapshot = business.snapshot_of(LOCATION_JSON)
    assert snapshot["title"] == "Northwind Plumbing"
    assert snapshot["address"] == "1 Main St, Springfield, CO 80000"
    assert snapshot["hours"] == ["MONDAY 08:30–17:00", "TUESDAY 08:00–17:00"]
    assert snapshot["phone"] == "+1 555-0100" and snapshot["additional_phones"] == ["+1 555-0199"]
    assert snapshot["review_uri"] == "https://g.page/r/abc/review" and snapshot["category"] == "Plumber"

    row = business.review_of(review_json("R1", 4, "Good", reply=("Thanks", "2026-11-21T09:00:00.123456789Z")))
    assert (row["google_id"], row["rating"], row["reviewer"]) == ("R1", 4, "Dana Whitfield")
    assert row["replied"] == datetime(2026, 11, 21, 9, 0, 0, 123456, tzinfo=UTC)
    hidden = business.review_of(review_json("R2", 1, "", anonymous=True))
    assert hidden["reviewer"] == "" and hidden["anonymous"] and hidden["comment"] == ""
    assert business.review_of({"reviewId": "R3", "starRating": "STAR_RATING_UNSPECIFIED"})["rating"] == 0


def test_reviews_are_read_page_by_page_and_say_when_the_read_was_cut_short():
    with respx.mock() as google:
        google.get(REVIEWS, params={"pageToken": "p2"}).respond(
            200, json={"reviews": [review_json("R2", 5, "Great")], "averageRating": 4.5, "totalReviewCount": 2}
        )
        google.get(REVIEWS).respond(200, json={"reviews": [review_json("R1", 4, "Good")], "nextPageToken": "p2"})
        client = Client(bearer="ya29.token-0123456789")
        read = business.reviews(client, ACCOUNT, LOCATION)
        assert [r["google_id"] for r in read["reviews"]] == ["R1", "R2"]
        assert (read["average"], read["total"], read["complete"]) == (4.5, 2, True)
        assert business.reviews(client, ACCOUNT, LOCATION, max_pages=1)["complete"] is False


def test_a_profile_edit_sends_whole_top_level_fields_and_keeps_additional_phones():
    mask, body = business.update_payload(
        {"phone": "+1 555-0111", "description": "New words"}, {"additional_phones": ["+1 555-0199"]}
    )
    assert mask == "phoneNumbers,profile"
    assert body == {
        "phoneNumbers": {"primaryPhone": "+1 555-0111", "additionalPhones": ["+1 555-0199"]},
        "profile": {"description": "New words"},
    }
    with pytest.raises(Exception, match="not a field"):
        business.update_payload({"title": "Renamed"}, {})


def test_a_reply_over_googles_limit_never_leaves():
    client = Client(bearer="ya29.token-0123456789", transport=lambda *a: pytest.fail("sent"))
    with pytest.raises(Exception, match="4096 bytes"):
        business.reply(client, ACCOUNT, LOCATION, "R1", "é" * 2049)
