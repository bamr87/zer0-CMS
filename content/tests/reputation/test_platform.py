"""The platform's reputation app end to end (`reputation/` models, services,
API, tools, agent and consumer): a profile connected through Google's consent
screen with a one-use state and PKCE, the code exchanged on the worker, a sync
that keeps the public profile and every review and announces the new ones, the
agent's analysis and draft through the registry, a reply approved by someone
who may respond and posted by the worker only through every gate, a profile
edit applied the same way, the insights, the site's reviews file, and who may
see and do what.

Every Google request is recorded HTTP (respx); the worker runs what a request
queued after it commits (`worker`).
"""

import json
from datetime import UTC, datetime

import pytest
from django.test import override_settings
from django.urls import reverse

from agents.llm import Completion, FakeLLM, use_llm
from agents.models import AgentDefinition, AgentRun
from agents.registry import ToolContext, ToolError, registry
from cms.models import BrandRules
from ops.errors import Conflict
from outbox.consumers import handle_envelope
from outbox.models import OutboxEvent
from reputation import services
from reputation.google import plan
from reputation.models import Profile, ProfileEdit, Reply, Review

from .conftest import (
    ACCESS,
    ACCOUNT,
    APP,
    LOCATION,
    LOCATION_JSON,
    LOCATION_URL,
    REFRESH,
    REVIEWS,
    body_of,
    review_json,
    reviews_page,
)

API = "/api/v2/reputation"
ANSWER = {
    "sentiment": "mixed",
    "topics": ["punctuality", "communication"],
    "summary": "Polite technician, three hours late.",
    "needs_attention": True,
    "language": "en",
    "reply": "Thank you, Dana. We are sorry we kept you waiting; please call the office at 555-0100.",
}


def synced(google, profile, *reviews, average=4.0):
    google.get(LOCATION_URL).respond(200, json=LOCATION_JSON)
    google.get(REVIEWS).respond(200, json=reviews_page(*reviews, average=average))
    return services.sync(Profile.objects.get(pk=profile.pk))


# ── connecting ─────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_connecting_is_state_and_pkce_one_use_and_the_code_is_exchanged_on_the_worker(
    api, worker, manager, site, google_app, google
):
    client = api(manager)
    made = client.post(f"{API}/profiles/", {"site": site.pk, "name": "Northwind"}, format="json")
    assert made.status_code == 201, made.content
    pid = made.json()["id"]
    url = client.post(f"{API}/profiles/{pid}/connect/").json()["url"]
    assert url.startswith(plan.AUTHORIZE_URL) and "access_type=offline" in url
    state = url.split("state=")[1].split("&")[0]

    token = google.post("https://oauth2.googleapis.com/token").respond(
        200, json={"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3599, "scope": plan.SCOPE}
    )
    google.get(f"https://{plan.ACCOUNTS_HOST}/v1/accounts").respond(
        200, json={"accounts": [{"name": ACCOUNT, "accountName": "Northwind"}]}
    )
    google.get(f"https://{plan.INFO_HOST}/v1/{ACCOUNT}/locations").respond(200, json={"locations": [LOCATION_JSON]})
    google.get(LOCATION_URL).respond(200, json=LOCATION_JSON)
    google.get(REVIEWS).respond(200, json=reviews_page(review_json("R1", 5, "Great work"), average=5.0))

    callback = reverse("reputation-google-callback")
    back = worker(client.get, callback, {"state": state, "code": "4/c0de"})
    assert back.status_code == 302 and back["Location"].endswith(f"/studio/reputation/profiles/{pid}?connecting=1")
    assert "code_verifier=" in token.calls[0].request.content.decode()
    profile = Profile.objects.get(public_id=pid)
    # One location to choose from: taken, and its first sync ran.
    assert (profile.account, profile.location, profile.connected) == (ACCOUNT, LOCATION, True)
    assert profile.credentials() == {"access_token": ACCESS, "refresh_token": REFRESH}
    assert profile.reviews.count() == 1 and profile.average_rating == 5.0
    # The state was spent; the credential never travels.
    assert client.get(callback, {"state": state, "code": "again"}).status_code == 403
    shown = client.get(f"{API}/profiles/{pid}/").json()
    assert ACCESS not in json.dumps(shown) and REFRESH not in json.dumps(shown) and shown["connected"]


@pytest.mark.django_db
def test_only_a_manager_sets_up_connects_or_arms_and_a_stranger_sees_nothing(api, manager, writer, outsider, profile):
    assert (
        api(writer).post(f"{API}/profiles/", {"site": profile.site_id, "name": "x"}, format="json").status_code == 403
    )
    assert api(writer).post(f"{API}/profiles/{profile.public_id}/connect/").status_code == 403
    assert api(writer).patch(f"{API}/profiles/{profile.public_id}/", {"armed": True}, format="json").status_code == 403
    assert api(outsider).get(f"{API}/profiles/{profile.public_id}/").status_code == 404
    assert api(outsider).get(f"{API}/profiles/").json()["count"] == 0
    assert (
        api(manager).patch(f"{API}/profiles/{profile.public_id}/", {"armed": True}, format="json").json()["armed"]
        is True
    )


@pytest.mark.django_db
def test_a_location_the_connection_does_not_manage_is_refused(api, manager, profile):
    answer = api(manager).patch(f"{API}/profiles/{profile.public_id}/", {"location": "locations/999"}, format="json")
    assert answer.status_code == 422


@pytest.mark.django_db
def test_disconnecting_forgets_the_credential_disarms_and_gives_the_grant_back(api, worker, manager, profile, google):
    revoke = google.post("https://oauth2.googleapis.com/revoke").respond(200)
    Profile.objects.filter(pk=profile.pk).update(armed=True)
    shown = worker(api(manager).post, f"{API}/profiles/{profile.public_id}/disconnect/").json()
    assert shown["connected"] is False and shown["armed"] is False
    assert f"token={REFRESH.replace('/', '%2F')}" in revoke.calls[0].request.content.decode()


@pytest.mark.django_db
def test_reconnecting_as_someone_who_manages_the_location_from_another_account_takes_that_account(profile, google):
    agency = "accounts/333"
    google.post("https://oauth2.googleapis.com/token").respond(
        200, json={"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3599, "scope": plan.SCOPE}
    )
    google.get(f"https://{plan.ACCOUNTS_HOST}/v1/accounts").respond(
        200, json={"accounts": [{"name": agency, "accountName": "Northwind's agency"}]}
    )
    google.get(f"https://{plan.INFO_HOST}/v1/{agency}/locations").respond(200, json={"locations": [LOCATION_JSON]})
    profile.set_pending({"code": "4/c0de", "verifier": "v" * 43, "redirect_uri": "https://cms.example/oauth/"})
    profile.save()
    services.exchange(Profile.objects.get(pk=profile.pk))
    profile.refresh_from_db()
    # The reviews and replies are asked for through the account the new token reaches the location by.
    assert (profile.account, profile.location, profile.connected, profile.last_error) == (agency, LOCATION, True, "")


# ── the sync and the agent ─────────────────────────────────────────────────


@pytest.mark.django_db
def test_a_sync_keeps_the_profile_and_reviews_and_announces_new_ones_the_first_as_backlog(profile, google):
    got = synced(
        google,
        profile,
        review_json("R1", 5, "Great"),
        review_json("R2", 2, "Late", reply=("Sorry", "2026-11-21T09:00:00Z")),
    )
    assert got == {"read": 2, "new": 2, "changed": 0, "gone": 0, "complete": True}
    profile.refresh_from_db()
    assert profile.snapshot["title"] == "Northwind Plumbing" and profile.average_rating == 4.0
    events = OutboxEvent.objects.filter(type="content.review.received")
    assert [e.data["backlog"] for e in events] == [True, True]
    assert all("Late" not in json.dumps(e.data) for e in events)  # no customer text in a stream

    google.reset()
    got = synced(google, profile, review_json("R2", 3, "Late, but fixed it"), review_json("R3", 4, "Fine"))
    assert got == {"read": 2, "new": 1, "changed": 1, "gone": 1, "complete": True}
    later = [e.data for e in OutboxEvent.objects.filter(type="content.review.received") if not e.data["backlog"]]
    assert sorted((e["new"], e["rating"]) for e in later) == [(False, 3), (True, 4)]
    assert Review.objects.get(google_id="R1").gone


@pytest.mark.django_db
def test_a_review_on_two_pages_is_kept_once_and_a_profile_that_fails_never_stops_the_others(
    profile, google, monkeypatch
):
    google.get(LOCATION_URL).respond(200, json=LOCATION_JSON)
    # R0 arrived while Google paged by update time, and pushed R1 onto the second page as well.
    google.get(REVIEWS, params={"pageToken": "p2"}).respond(
        200, json=reviews_page(review_json("R1", 5, "Great"), review_json("R2", 2, "Late"))
    )
    google.get(REVIEWS).respond(
        200, json=reviews_page(review_json("R0", 4, "New"), review_json("R1", 5, "Great"), token="p2")
    )
    got = services.sync(Profile.objects.get(pk=profile.pk))
    assert (got["read"], got["new"]) == (3, 3)
    assert sorted(Review.objects.values_list("google_id", flat=True)) == ["R0", "R1", "R2"]

    Profile.objects.create(site=profile.site, name="Zephyr", location="locations/333", credential_encrypted="sealed")
    seen = []

    def sync(row):
        seen.append(row.name)
        if row.name == "Northwind":
            raise RuntimeError("a bug, not Google")
        return {}

    monkeypatch.setattr(services, "sync", sync)
    assert services.sync_due() == 1 and seen == ["Northwind", "Zephyr"]


@pytest.mark.django_db
def test_auto_draft_runs_the_agent_for_a_new_review_only(profile, google, worker):
    synced(google, profile, review_json("R0", 5, "Old"))  # the backlog: no drafts
    Profile.objects.filter(pk=profile.pk).update(auto_draft=True)
    google.reset()
    synced(google, profile, review_json("R0", 5, "Old"), review_json("R1", 2, "Three hours late, nobody called."))
    with use_llm(FakeLLM([Completion(text=json.dumps(ANSWER))])):
        for event in OutboxEvent.objects.filter(type="content.review.received"):
            worker(handle_envelope, event.envelope())
    review = Review.objects.get(google_id="R1")
    assert review.analysis["sentiment"] == "mixed" and review.analysis_current
    reply = review.replies.get()
    assert (reply.status, reply.origin) == (Reply.Status.DRAFT, Reply.Origin.AGENT)
    assert reply.text.startswith("Thank you, Dana")
    run = AgentRun.objects.get(pk=reply.run_id)
    assert run.agent.slug == "reputation" and run.trigger == "event" and run.status == AgentRun.SUCCEEDED
    assert not Review.objects.get(google_id="R0").replies.exists()


@pytest.mark.django_db
def test_a_person_asks_the_agent_and_a_waiting_reply_is_not_drafted_twice(api, worker, writer, profile, google):
    synced(google, profile, review_json("R1", 2, "Late."))
    review = Review.objects.get()
    with use_llm(FakeLLM([Completion(text=json.dumps(ANSWER))])):
        asked = worker(api(writer).post, f"{API}/reviews/{review.public_id}/ask/", {"draft": True}, format="json")
    assert asked.status_code == 202
    assert review.replies.count() == 1
    again = api(writer).post(f"{API}/reviews/{review.public_id}/ask/", {"draft": True}, format="json")
    assert again.status_code == 409


# ── replies ────────────────────────────────────────────────────────────────


def draft(client, review, text="Thank you, Dana. We are sorry for the wait."):
    made = client.post(f"{API}/replies/", {"review": str(review.public_id), "text": text}, format="json")
    assert made.status_code == 201, made.content
    return made.json()["id"]


@pytest.mark.django_db
def test_a_reply_goes_only_approved_armed_and_switched_on_and_the_worker_asks_again(
    api, worker, writer, responder, profile, google
):
    synced(google, profile, review_json("R1", 2, "Late."))
    review = Review.objects.get()
    rid = draft(api(writer), review)
    assert (
        api(writer).post(f"{API}/replies/{rid}/approve/").status_code == 403
    )  # a writer does not speak for the business
    blocked = api(responder).post(f"{API}/replies/{rid}/post/", {}, format="json")
    assert blocked.status_code == 409 and "not_approved" in blocked.json()["error"]["message"]
    assert api(responder).post(f"{API}/replies/{rid}/approve/").json()["status"] == "approved"
    codes = {b["code"] for b in api(responder).get(f"{API}/replies/{rid}/").json()["blockers"]}
    assert codes == {"publish_disabled"}  # the profile is not armed
    Profile.objects.filter(pk=profile.pk).update(armed=True)
    still = api(responder).post(f"{API}/replies/{rid}/post/", {"force": True}, format="json")
    assert still.status_code == 409 and "ZER0_GBP_PUBLISH" in still.json()["error"]["message"]  # never forced

    put = google.put(f"{REVIEWS}/R1/reply").respond(
        200, json={"comment": "Thank you, Dana. We are sorry for the wait.", "updateTime": "2026-11-26T12:00:00Z"}
    )
    with override_settings(REPUTATION_ARMED=True):
        posted = worker(api(responder).post, f"{API}/replies/{rid}/post/", {}, format="json")
    assert posted.status_code == 202
    assert body_of(put.calls[0]) == {"comment": "Thank you, Dana. We are sorry for the wait."}
    assert put.calls[0].request.headers["Authorization"] == f"Bearer {ACCESS}"
    assert Reply.objects.get(public_id=rid).status == Reply.Status.POSTED
    review.refresh_from_db()
    assert review.reply.startswith("Thank you, Dana") and review.replied == datetime(2026, 11, 26, 12, tzinfo=UTC)


@pytest.mark.django_db
def test_changing_approved_text_needs_a_new_approval_and_the_guard_holds_approval(
    api, writer, responder, profile, google
):
    synced(google, profile, review_json("R1", 2, "Late."))
    review = Review.objects.get()
    rid = draft(api(writer), review)
    api(responder).post(f"{API}/replies/{rid}/approve/")
    changed = api(writer).patch(f"{API}/replies/{rid}/", {"text": "Thank you. Something else."}, format="json").json()
    assert changed["status"] == "draft"
    reread = api(writer).get(f"{API}/replies/{rid}/").json()
    assert reread["approved_by"] is None and reread["approved_at"] is None  # the approval was of the old text
    bad = api(writer).patch(f"{API}/replies/{rid}/", {"text": "Thanks <script>alert(1)</script>"}, format="json").json()
    assert any(f["level"] == "error" for f in bad["guard"])
    assert api(responder).post(f"{API}/replies/{rid}/approve/").status_code == 409
    second = api(writer).post(f"{API}/replies/", {"review": str(review.public_id), "text": "Another"}, format="json")
    assert second.status_code == 409  # one reply waits per review


def answering(reply_text, **analysis):
    return Completion(text=json.dumps({**ANSWER, **analysis, "reply": reply_text}))


@pytest.mark.django_db
def test_a_person_steers_the_draft_and_has_the_agent_revise_it_keeping_every_earlier_text(
    api, worker, writer, responder, profile, google
):
    synced(google, profile, review_json("R1", 2, "Late."))
    review = Review.objects.get()
    model = FakeLLM([answering("Thank you, Dana. We are sorry for the wait; please call 555-0100.")])
    with use_llm(model):
        asked = worker(
            api(writer).post,
            f"{API}/reviews/{review.public_id}/ask/",
            {"draft": True, "instruction": "Mention the new dispatch line."},
            format="json",
        )
    assert asked.status_code == 202
    told = model.calls[0]["messages"][0]["content"]
    assert 'Direction: """Mention the new dispatch line."""' in told and told.endswith("draft the reply.")
    rid = str(review.replies.get().public_id)
    assert api(responder).post(f"{API}/replies/{rid}/approve/").json()["status"] == "approved"

    model = FakeLLM([answering("Thank you, Dana. Sorry for the wait.", sentiment="negative", summary="Rewritten.")])
    with use_llm(model):
        revised = worker(api(writer).post, f"{API}/replies/{rid}/revise/", {"instruction": "Shorter."}, format="json")
    assert revised.status_code == 202
    told = model.calls[0]["messages"][0]["content"]
    assert '"""Thank you, Dana. We are sorry for the wait; please call 555-0100."""' in told
    assert "The draft is the business's own" in told  # a fact a person gave is not stripped as unsourced
    assert 'Direction: """Shorter."""' in told and "revise the waiting draft" in told
    review.refresh_from_db()
    assert review.analysis["sentiment"] == "mixed" and review.analysis["summary"] == ANSWER["summary"]  # kept
    run = AgentRun.objects.get(public_id=revised.json()["runs"][0])
    assert run.status == AgentRun.SUCCEEDED and run.output["json"]["revised"] is True
    reply = api(writer).get(f"{API}/replies/{rid}/").json()
    assert reply["text"] == "Thank you, Dana. Sorry for the wait." and reply["status"] == "draft"  # approval undone
    assert reply["approved_by"] is None and reply["approved_at"] is None
    assert reply["origin"] == "agent" and reply["run"] == str(run.public_id)
    assert [(v["text"][:24], v["by"], v["instruction"]) for v in reply["history"]] == [
        ("Thank you, Dana. We are ", "agent", "Shorter.")
    ]

    model = FakeLLM([answering("Dana, thank you for telling us. Please call 555-0100.")])
    with use_llm(model):
        worker(api(writer).post, f"{API}/replies/{rid}/revise/", {"fresh": True}, format="json")
    assert "a different answer, not a rewording" in model.calls[0]["messages"][0]["content"]
    api(writer).patch(f"{API}/replies/{rid}/", {"text": "Thank you, Dana. Sorry for the wait."}, format="json")
    reply = Reply.objects.get(public_id=rid)
    assert reply.text == "Thank you, Dana. Sorry for the wait."  # a person took an earlier text back
    assert [v["by"] for v in reply.history] == ["person", "agent", "agent"]

    nothing = api(writer).post(f"{API}/replies/{rid}/revise/", {}, format="json")
    assert nothing.status_code == 422  # say what to change, or ask for a new one
    too_long = api(writer).post(f"{API}/replies/{rid}/revise/", {"instruction": "x" * 501}, format="json")
    assert too_long.status_code == 422


@pytest.mark.django_db
def test_a_revision_keeps_a_persons_newer_text_and_a_posted_reply_is_not_revised(
    api, writer, outsider, profile, google
):
    from agents.runner import execute

    synced(google, profile, review_json("R1", 2, "Late."))
    review = Review.objects.get()
    rid = draft(api(writer), review)
    assert (
        api(outsider).post(f"{API}/replies/{rid}/revise/", {"instruction": "Shorter."}, format="json").status_code
        == 404
    )
    asked = api(writer).post(f"{API}/replies/{rid}/revise/", {"instruction": "Shorter."}, format="json")
    run = AgentRun.objects.get(public_id=asked.json()["runs"][0])  # queued; a person edits before it runs
    api(writer).patch(f"{API}/replies/{rid}/", {"text": "Thank you, Dana. We will call you."}, format="json")
    with use_llm(FakeLLM([answering("Sorry, Dana.")])):
        execute(run)
    run.refresh_from_db()
    assert run.status == AgentRun.SUCCEEDED and run.output["json"]["drafted"] is False
    assert "newer text is kept" in run.output["json"]["skipped"]
    reply = Reply.objects.get(public_id=rid)
    assert reply.text == "Thank you, Dana. We will call you." and [v["by"] for v in reply.history] == ["person"]

    Reply.objects.filter(public_id=rid).update(status=Reply.Status.POSTED)
    posted = api(writer).post(f"{API}/replies/{rid}/revise/", {"instruction": "Shorter."}, format="json")
    assert posted.status_code == 409


@pytest.mark.django_db
def test_a_reply_someone_posted_on_google_meanwhile_holds_the_draft_until_forced(
    api, worker, writer, responder, profile, google
):
    synced(google, profile, review_json("R1", 2, "Late."))
    review = Review.objects.get()
    rid = draft(api(writer), review)
    api(responder).post(f"{API}/replies/{rid}/approve/")
    Review.objects.filter(pk=review.pk).update(reply="Answered in Google", replied=datetime(2026, 11, 25, tzinfo=UTC))
    Profile.objects.filter(pk=profile.pk).update(armed=True)
    with override_settings(REPUTATION_ARMED=True):
        held = api(responder).post(f"{API}/replies/{rid}/post/", {}, format="json")
        assert held.status_code == 409 and "changed_since" in held.json()["error"]["message"]
        google.put(f"{REVIEWS}/R1/reply").respond(200, json={"comment": "x", "updateTime": "2026-11-26T12:00:00Z"})
        assert (
            worker(api(responder).post, f"{API}/replies/{rid}/post/", {"force": True}, format="json").status_code == 202
        )
    assert Reply.objects.get(public_id=rid).status == Reply.Status.POSTED


@pytest.mark.django_db
def test_a_ban_added_after_the_approval_holds_the_post_and_the_worker_until_forced(
    api, worker, writer, responder, profile, google
):
    synced(google, profile, review_json("R1", 2, "Late."))
    rid = draft(api(writer), Review.objects.get())  # "… We are sorry for the wait."
    api(responder).post(f"{API}/replies/{rid}/approve/")
    Profile.objects.filter(pk=profile.pk).update(armed=True)
    BrandRules.objects.create(name="house", banned_patterns=[{"name": "sorry", "pattern": r"\bsorry\b"}])
    with override_settings(REPUTATION_ARMED=True):
        held = api(responder).post(f"{API}/replies/{rid}/post/", {}, format="json")
        assert held.status_code == 409 and "guard_error" in held.json()["error"]["message"]
        queued = Reply.objects.get(public_id=rid)  # a post asked for before the ban, sent after it
        Reply.objects.filter(pk=queued.pk).update(status=Reply.Status.POSTING, attempted_at=None)
        failed = services.deliver(queued.pk)
        assert failed.status == Reply.Status.FAILED and 'banned phrase "sorry"' in failed.error
        put = google.put(f"{REVIEWS}/R1/reply").respond(
            200, json={"comment": "x", "updateTime": "2026-11-26T12:00:00Z"}
        )
        forced = worker(api(responder).post, f"{API}/replies/{rid}/post/", {"force": True}, format="json")
        assert forced.status_code == 202
    assert put.call_count == 1 and Reply.objects.get(public_id=rid).status == Reply.Status.POSTED


@pytest.mark.django_db
def test_googles_refusal_fails_the_reply_with_its_reason_and_it_can_be_tried_again(
    api, worker, writer, responder, profile, google
):
    synced(google, profile, review_json("R1", 2, "Late."))
    rid = draft(api(writer), Review.objects.get())
    api(responder).post(f"{API}/replies/{rid}/approve/")
    Profile.objects.filter(pk=profile.pk).update(armed=True)
    google.put(f"{REVIEWS}/R1/reply").respond(
        403,
        json={"error": {"code": 403, "message": "The caller does not have permission", "status": "PERMISSION_DENIED"}},
    )
    with override_settings(REPUTATION_ARMED=True):
        worker(api(responder).post, f"{API}/replies/{rid}/post/", {}, format="json")
    failed = Reply.objects.get(public_id=rid)
    assert failed.status == Reply.Status.FAILED and "does not have permission" in failed.error
    assert {b["code"] for b in api(responder).get(f"{API}/replies/{rid}/").json()["blockers"]} == {"publish_disabled"}


@pytest.mark.django_db
def test_an_attempt_whose_worker_died_is_tried_again_and_a_live_one_is_not(
    api, worker, writer, responder, profile, google
):
    from datetime import timedelta

    from django.utils import timezone

    synced(google, profile, review_json("R1", 2, "Late."))
    rid = draft(api(writer), Review.objects.get())
    api(responder).post(f"{API}/replies/{rid}/approve/")
    Profile.objects.filter(pk=profile.pk).update(armed=True)
    Reply.objects.filter(public_id=rid).update(status=Reply.Status.POSTING, attempted_at=timezone.now())
    with override_settings(REPUTATION_ARMED=True):
        assert api(responder).post(f"{API}/replies/{rid}/post/", {}, format="json").status_code == 409
        Reply.objects.filter(public_id=rid).update(attempted_at=timezone.now() - timedelta(hours=1))
        put = google.put(f"{REVIEWS}/R1/reply").respond(
            200, json={"comment": "x", "updateTime": "2026-11-26T12:00:00Z"}
        )
        assert worker(api(responder).post, f"{API}/replies/{rid}/post/", {}, format="json").status_code == 202
    assert put.call_count == 1 and Reply.objects.get(public_id=rid).status == Reply.Status.POSTED


@pytest.mark.django_db
def test_a_reject_or_a_delete_acts_on_the_row_as_it_is_now_not_as_the_caller_read_it(
    api, writer, responder, manager, profile, google
):
    synced(google, profile, review_json("R1", 2, "Late."))
    read = Reply.objects.get(public_id=draft(api(writer), Review.objects.get()))  # a draft, as a page read it
    Reply.objects.filter(pk=read.pk).update(status=Reply.Status.POSTING)  # then a Post landed
    with pytest.raises(Conflict):
        services.reject_reply(read, responder)
    with pytest.raises(Conflict):
        services.delete_reply(read, writer)
    assert Reply.objects.get(pk=read.pk).status == Reply.Status.POSTING
    edit = ProfileEdit.objects.create(profile=profile, changes={"website": "https://n.example"}, base={"website": ""})
    ProfileEdit.objects.filter(pk=edit.pk).update(status=ProfileEdit.Status.APPLYING)
    with pytest.raises(Conflict):
        services.reject_edit(edit, manager)
    assert ProfileEdit.objects.get(pk=edit.pk).status == ProfileEdit.Status.APPLYING


# ── profile edits ──────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_a_profile_edit_is_approved_then_applied_and_refused_when_google_changed_since(
    api, worker, manager, writer, profile, google
):
    synced(google, profile)
    assert (
        api(writer)
        .post(
            f"{API}/edits/",
            {"profile": str(profile.public_id), "changes": {"website": "https://n.example"}},
            format="json",
        )
        .status_code
        == 403
    )
    bad = api(manager).post(
        f"{API}/edits/", {"profile": str(profile.public_id), "changes": {"website": "n.example"}}, format="json"
    )
    assert bad.status_code == 422
    made = api(manager).post(
        f"{API}/edits/",
        {"profile": str(profile.public_id), "changes": {"description": "Plumbing, done on time."}},
        format="json",
    )
    assert made.status_code == 201 and made.json()["base"] == {"description": "Plumbing for homes and small offices."}
    eid = made.json()["id"]
    api(manager).post(f"{API}/edits/{eid}/approve/")
    Profile.objects.filter(pk=profile.pk).update(armed=True)

    google.reset()
    moved = {**LOCATION_JSON, "profile": {"description": "Someone changed it in Google."}}
    google.get(LOCATION_URL).respond(200, json=moved)
    with override_settings(REPUTATION_ARMED=True):
        worker(api(manager).post, f"{API}/edits/{eid}/apply/", {}, format="json")
    held = ProfileEdit.objects.get(public_id=eid)
    assert held.status == ProfileEdit.Status.FAILED and "changed since" in held.error

    patch = google.patch(LOCATION_URL).respond(
        200, json={**LOCATION_JSON, "profile": {"description": "Plumbing, done on time."}}
    )
    with override_settings(REPUTATION_ARMED=True):
        api(manager).post(f"{API}/edits/{eid}/approve/")
        worker(api(manager).post, f"{API}/edits/{eid}/apply/", {"force": True}, format="json")
    assert ProfileEdit.objects.get(public_id=eid).status == ProfileEdit.Status.APPLIED
    assert "updateMask=profile" in str(patch.calls[0].request.url)
    assert body_of(patch.calls[0]) == {"profile": {"description": "Plumbing, done on time."}}
    profile.refresh_from_db()
    assert profile.snapshot["description"] == "Plumbing, done on time."


# ── tools, insights, the site's file ───────────────────────────────────────


@pytest.mark.django_db
def test_the_agent_drafts_through_the_registry_and_cannot_post(profile, google):
    from django.contrib.auth import get_user_model

    synced(google, profile, review_json("R1", 2, "Late."))
    review = Review.objects.get()
    agent = AgentDefinition.objects.get(slug="reputation")
    ctx = ToolContext(user=get_user_model().objects.get(username="agent:reputation"), agent=agent)
    read = registry.call("reputation.get_review", {"review": str(review.public_id)}, ctx)
    assert read["text"] == "Late." and read["reviewer"] == "Dana"
    made = registry.call("reputation.propose_reply", {"review": str(review.public_id), "text": "Thank you, Dana."}, ctx)
    reply = Reply.objects.get(public_id=made["reply"])
    assert reply.origin == Reply.Origin.AGENT and reply.status == Reply.Status.DRAFT
    waiting = registry.call("reputation.get_review", {"review": str(review.public_id)}, ctx)["waiting"]
    assert waiting["reply"] == made["reply"] and waiting["text"] == "Thank you, Dana."
    with pytest.raises(ToolError) as stale:
        registry.call("reputation.revise_reply", {"reply": made["reply"], "text": "Thanks.", "base": "0" * 64}, ctx)
    assert stale.value.code == "not_allowed"
    revised = registry.call(
        "reputation.revise_reply",
        {"reply": made["reply"], "text": "Thank you, Dana, for telling us.", "base": waiting["base"]},
        ctx,
    )
    assert revised["status"] == "draft"
    assert Reply.objects.get(pk=reply.pk).history[0]["text"] == "Thank you, Dana."
    with pytest.raises(ToolError) as refused:
        registry.call("reputation.post_reply", {"reply": made["reply"]}, ctx)
    assert refused.value.code == "policy"


@pytest.mark.django_db
def test_insights_and_the_sites_file_show_only_what_a_person_chose(api, manager, writer, profile, google):
    synced(
        google,
        profile,
        review_json("R1", 5, "Fast and friendly service", name="Dana Whitfield"),
        review_json("R2", 4, "Friendly, fast", name="Lee"),
        review_json("R3", 1, "Never again", anonymous=True),
    )
    insight = api(writer).get(f"{API}/profiles/{profile.public_id}/insights/").json()
    assert insight["count"] == 3 and insight["unanswered"] == 3 and insight["unanswered_negative"] == 1
    assert {"word": "fast", "count": 2} in insight["keywords"]

    first = Review.objects.get(google_id="R1")
    assert (
        api(writer).post(f"{API}/reviews/{first.public_id}/feature/", {"featured": True}, format="json").status_code
        == 403
    )
    assert (
        api(manager)
        .post(f"{API}/reviews/{first.public_id}/feature/", {"featured": True}, format="json")
        .json()["featured"]
    )
    file = api(writer).get(f"{API}/profiles/{profile.public_id}/public-file/").json()
    assert file["path"] == "_data/reviews.yml"
    data = __import__("yaml").safe_load(file["content"])
    assert data["attribution"] == "Reviews from Google" and data["review_uri"] == "https://g.page/r/abc/review"
    assert data["reviews"] == [
        {"reviewer": "Dana W.", "rating": 5, "text": "Fast and friendly service", "date": "2026-11-20", "reply": ""}
    ]


@pytest.mark.django_db
def test_the_sites_file_exports_as_yaml_or_as_json_for_a_build_that_reads_json(manager, profile, google, tmp_path):
    from django.core.management import call_command

    synced(google, profile, review_json("R1", 5, "Fast and friendly service", name="Dana Whitfield"))
    Review.objects.filter(google_id="R1").update(featured=True)
    out = tmp_path / "reviews.json"
    call_command("reputation", "export", profile=str(profile.public_id), out=str(out))
    data = json.loads(out.read_text())
    assert data["_generated"].startswith("zer0-CMS") and data["attribution"] == "Reviews from Google"
    assert data["reviews"][0]["reviewer"] == "Dana W." and data["reviews"][0]["rating"] == 5
    yml = tmp_path / "reviews.yml"
    call_command("reputation", "export", profile=str(profile.public_id), out=str(yml))
    assert yml.read_text().startswith("# Generated by zer0-CMS")
    call_command("reputation", "export", profile=str(profile.public_id), out=str(yml), format="json")
    assert json.loads(yml.read_text())["reviews"] == data["reviews"]


@pytest.mark.django_db
def test_the_unread_reviews_are_analysed_at_most_once_each(api, worker, writer, profile, google):
    synced(google, profile, review_json("R1", 2, "Late."), review_json("R2", 5, "Great"))
    answers = [Completion(text=json.dumps({**ANSWER, "reply": ""})) for _ in range(2)]
    with use_llm(FakeLLM(answers)):
        ran = worker(api(writer).post, f"{API}/profiles/{profile.public_id}/analyse/")
    assert ran.status_code == 202 and len(ran.json()["runs"]) == 2
    assert all(r.analysis_current for r in Review.objects.all()) and not Reply.objects.exists()
    assert api(writer).post(f"{API}/profiles/{profile.public_id}/analyse/").json()["runs"] == []


def test_the_app_credentials_are_only_read_from_settings():
    assert set(APP) == {"GOOGLE_BUSINESS_CLIENT_ID", "GOOGLE_BUSINESS_CLIENT_SECRET"}
