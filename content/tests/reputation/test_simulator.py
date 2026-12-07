"""The simulated Business Profile (`reputation/simulator/`) and the platform
talking to it: the real client — no recorded HTTP — connects through its
consent screen, syncs the fictional business's reviews, posts a reply and
applies an edit, and the simulator's public page shows them; the simulator
holds a client to what Google would (a single-use code tied to its PKCE
challenge, a 401 without a live token, Google's error shape); the platform
reaches it only on this machine or a service on its network; and
`manage.py reputation_demo` seeds, delivers and captures a demo end to end."""

import json
import threading
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core.management import call_command
from django.test import override_settings

from agents.llm import Completion, FakeLLM, use_llm
from reputation import services
from reputation.google import Client, HTTPError, Refused, business
from reputation.google.client import OAuth, challenge, new_verifier, send, simulator
from reputation.models import Profile, ProfileEdit, Reply, Review
from reputation.simulator import serve

from .conftest import APP

CALLBACK = "http://testserver/api/v2/reputation/oauth/google/"


@pytest.fixture
def sim(tmp_path):
    """The simulator on a free port, in a thread, its state in this test's own file."""
    server = serve("127.0.0.1", 0, tmp_path / "sim.json")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    with override_settings(GOOGLE_BUSINESS_SIMULATOR=base, REPUTATION_ARMED=True, **APP):
        yield base, server.state
    server.shutdown()
    server.server_close()


def fetch(url, *, data=None, method=None):
    """A request that does not follow redirects: (status, location, body)."""

    class Stay(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    request = urllib.request.Request(url, data=data, method=method)
    try:
        answer = urllib.request.build_opener(Stay).open(request, timeout=5)
        return answer.status, answer.headers.get("Location", ""), answer.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Location", ""), e.read().decode()


def consent(url: str) -> str:
    """Press Allow on the simulated consent screen; the code it sends back."""
    status, _, page = fetch(url)
    assert status == 200 and "wants to manage your Business Profile" in page and "Simulation." in page
    allow = page.split('class="btn" href="')[1].split('"')[0].replace("&amp;", "&")
    status, location, _ = fetch(urlsplit(url)._replace(path="", query="").geturl() + allow)
    assert status == 302 and location.startswith(CALLBACK)
    return parse_qs(urlsplit(location).query)["code"][0]


@pytest.mark.django_db
def test_the_platform_runs_end_to_end_against_the_simulator(sim, site, manager, worker):
    base, state = sim
    profile = services.save_profile(manager, site=site, name="Demo")
    started = services.start_connect(profile, manager, CALLBACK)
    assert started["url"].startswith(f"{base}/accounts.google.com/o/oauth2/v2/auth?")
    code = consent(started["url"])
    worker(services.finish_connect, profile, code=code, verifier=started["verifier"], redirect_uri=CALLBACK)
    profile.refresh_from_db()
    assert (profile.account, profile.location) == ("accounts/1001", "locations/2002")  # one location: taken
    assert profile.snapshot["title"] == "Quillfeather Plumbing & Heating"
    assert profile.reviews.count() == 6 and profile.reviews.filter(reply="").count() == 5  # the first sync ran

    fetch(f"{base}/_sim/reviews", data=json.dumps({"reviews": "arrivals"}).encode(), method="POST")
    assert services.sync(Profile.objects.get(pk=profile.pk))["new"] == 4

    review = Review.objects.get(google_id="qf-erik-noshow")
    reply = services.draft_reply(
        review, manager, "Erik, we are sorry. Please call (303) 555-0100. The Quillfeather team"
    )
    services.approve_reply(reply, manager)
    Profile.objects.filter(pk=profile.pk).update(armed=True)
    worker(services.request_post, reply, manager)
    assert Reply.objects.get(pk=reply.pk).status == Reply.Status.POSTED
    shown = next(r for r in state.data["reviews"] if r["reviewId"] == "qf-erik-noshow")
    assert shown["reply"]["comment"].startswith("Erik, we are sorry")

    edit = services.propose_edit(Profile.objects.get(pk=profile.pk), manager, {"description": "Plumbing, on time."})
    services.approve_edit(edit, manager)
    worker(services.request_apply, edit, manager)
    assert ProfileEdit.objects.get(pk=edit.pk).status == ProfileEdit.Status.APPLIED
    assert state.data["business"]["description"] == "Plumbing, on time."
    page = fetch(f"{base}/")[2]
    assert "Erik, we are sorry" in page and "Plumbing, on time." in page
    calls = [(e["method"], e["path"]) for e in state.data["log"]]
    assert ("PUT", "/mybusiness.googleapis.com/v4/accounts/1001/locations/2002/reviews/qf-erik-noshow/reply") in calls


def test_the_simulator_holds_a_client_to_what_google_would(tmp_path):
    server = serve("127.0.0.1", 0, None)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with override_settings(GOOGLE_BUSINESS_SIMULATOR=base):
            verifier = new_verifier()
            flow = OAuth("cid", "secret-0123456789")
            url = flow.authorize_url(redirect_uri=CALLBACK, state="s", code_challenge=challenge(verifier))
            code = consent(url)
            with pytest.raises(HTTPError, match="invalid_grant|Bad Request"):
                flow.exchange(code=code, redirect_uri=CALLBACK, code_verifier="not-the-verifier")
            with pytest.raises(HTTPError):  # spent by the refused attempt: a code is single-use
                flow.exchange(code=code, redirect_uri=CALLBACK, code_verifier=verifier)
            token = flow.exchange(code=consent(url), redirect_uri=CALLBACK, code_verifier=verifier)
            assert token.refresh_token and token.access_token
            with pytest.raises(HTTPError) as e:
                business.accounts(Client(bearer="ya29.not-a-live-token"))
            assert e.value.unauthorized
            client = Client(bearer=token.access_token)
            with pytest.raises(HTTPError) as e:
                business.reply(client, "accounts/1001", "locations/2002", "no-such-review", "Thanks")
            assert e.value.status == 404 and e.value.code == "NOT_FOUND"
            assert flow.refresh(refresh_token=token.refresh_token).access_token
    finally:
        server.shutdown()
        server.server_close()


def test_the_platform_reaches_a_simulator_only_on_this_machine_or_its_network():
    with override_settings(GOOGLE_BUSINESS_SIMULATOR=""):
        assert simulator() == ""
    for allowed in ("http://127.0.0.1:8765", "http://localhost:8765/", "http://gbp-sim:8765", "http://[::1]:8765"):
        with override_settings(GOOGLE_BUSINESS_SIMULATOR=allowed):
            assert simulator() == allowed.rstrip("/")
    # An address without a dot is still an address, and could be anywhere: an IPv6 literal, 8.8.8.8 as an integer.
    public = ("http://[2001:db8::1]:8765", "http://134744072:8765", "http://0x8080808", "http://0:8765")
    for refused in ("https://gbp.example.com", "http://10.0.0.5.nip.io", "ftp://localhost", *public):
        with override_settings(GOOGLE_BUSINESS_SIMULATOR=refused), pytest.raises(Refused):
            send("GET", "https://mybusinessaccountmanagement.googleapis.com/v1/accounts", {}, None)


def test_a_customer_posts_a_review_on_the_public_page(tmp_path):
    server = serve("127.0.0.1", 0, None)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        status, location, _ = fetch(f"{base}/review", data=b"name=Taylor+B&rating=4&comment=Fair+price", method="POST")
        assert status == 302 and "posted=" in location
        page = fetch(f"{base}{location}")[2]
        assert "Taylor B" in page and "Fair price" in page and 'class="review new"' in page
        assert fetch(f"{base}/review", data=b"name=x&rating=9", method="POST")[0] == 400
        assert "<script>" not in fetch(f"{base}/review", data=b"name=%3Cscript%3E&rating=5", method="POST")[2]
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.django_db
def test_the_demo_command_seeds_delivers_and_captures(sim, site, manager, worker, tmp_path):
    from django.contrib.auth import get_user_model

    base, state = sim
    get_user_model().objects.create_user("editor", password="pw")
    call_command("reputation_demo", "seed", username="editor")
    profile = Profile.objects.get(name="Quillfeather Plumbing & Heating")
    editor = get_user_model().objects.get(username="editor")
    assert editor.has_perm("reputation.respond_review") and not profile.connected

    started = services.start_connect(profile, editor, CALLBACK)
    worker(
        services.finish_connect,
        profile,
        code=consent(started["url"]),
        verifier=started["verifier"],
        redirect_uri=CALLBACK,
    )
    services.save_profile(editor, profile=Profile.objects.get(pk=profile.pk), auto_draft=True)
    fetch(f"{base}/_sim/reviews", data=json.dumps({"reviews": "arrivals"}).encode(), method="POST")
    services.sync(Profile.objects.get(pk=profile.pk))

    answer = {
        "sentiment": "negative",
        "topics": ["punctuality"],
        "summary": "No-show twice.",
        "needs_attention": True,
        "language": "en",
        "reply": "Erik, we are sorry. Please call (303) 555-0100. The Quillfeather team",
    }
    with use_llm(FakeLLM([Completion(text=json.dumps(answer)) for _ in range(4)])):
        worker(call_command, "reputation_demo", "deliver")
        worker(call_command, "reputation_demo", "deliver")  # handled once: nothing runs again
    assert Reply.objects.filter(origin=Reply.Origin.AGENT).count() == 4  # the four arrivals, not the backlog

    out = tmp_path / "capture.json"
    call_command("reputation_demo", "capture", out=str(out))
    data = json.loads(out.read_text())
    assert data["simulated"] is True and data["business"]["title"] == "Quillfeather Plumbing & Heating"
    erik = next(r for r in data["reviews"] if r["id"] == "qf-erik-noshow")
    assert erik["reviewer"] == "Erik T." and erik["replies"][0]["draft"].startswith("Erik, we are sorry")
    assert erik["analysis"]["needs_attention"] is True


def test_the_demo_command_refuses_without_a_simulator(settings):
    from django.core.management.base import CommandError

    settings.GOOGLE_BUSINESS_SIMULATOR = ""
    with pytest.raises(CommandError, match="ZER0_GBP_SIMULATOR"):
        call_command("reputation_demo", "seed")


@pytest.mark.parametrize("name", ["demo", "restaurant"])
def test_each_scenario_is_fictional_and_its_story_names_reviews_it_has(name):
    from reputation.simulator.server import scenario_file

    data = json.loads(scenario_file(name).read_text())
    assert "fictional" in data["_comment"].lower()
    business = data["business"]
    assert business["website"].endswith(".example") and "555-01" in business["phone"]
    ids = {r["id"] for r in data["backlog"] + data["arrivals"]}
    story = data["story"]
    for role in ("failure", "injection", "private", "praise", "old_complaint"):
        assert story[role]["id"] in ids, role
    assert set(story["website"]) <= ids and story["description"]
    # The person's added line goes before the sign-off the guidance asks for.
    assert story["failure"]["signoff"] in data["guidance"]


def test_a_scenario_is_a_plain_name_beside_demo_json(tmp_path):
    from reputation.simulator.server import scenario_file

    for bad in ("../settings", "Demo", "demo.json", "", "nope"):
        with pytest.raises(ValueError):
            scenario_file(bad)
    server = serve("127.0.0.1", 0, tmp_path / "sim.json", scenario="restaurant")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        assert "Larkhollow Kitchen" in fetch(f"{base}/")[2]
        status, _, body = fetch(f"{base}/_sim/reset", data=json.dumps({"scenario": "../x"}).encode(), method="POST")
        assert status == 400 and "lowercase" in body
        status, _, body = fetch(f"{base}/_sim/reset", data=json.dumps({"scenario": "demo"}).encode(), method="POST")
        assert status == 200 and json.loads(body)["scenario"] == "demo"
        assert "Quillfeather" in fetch(f"{base}/")[2]
    finally:
        server.shutdown()
        server.server_close()
