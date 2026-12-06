"""`manage.py reputation_demo seed|deliver|capture` — the reputation app's demo
against the simulated Business Profile (reputation/simulator/), for the harness
in `verify/demos/reputation/` and for a person showing the platform.

- `seed [--username editor] [--scenario demo|restaurant]`: reset the simulator
  to a fictional business (`simulator/demo.json`, a plumber, or
  `simulator/restaurant.json`), give the person the two reputation rights, and set
  up a profile for the default site — not connected: connecting it is the
  demo's first step, through the simulated consent screen.
- `deliver`: hand every `content.review.received` event this platform emitted
  to its consumers in this process — what the `events` service does from Redis
  — so a stack without Redis (the verify kit's) drafts for new reviews too.
  The outbox's per-consumer record keeps an event from being handled twice.
- `capture [--out FILE]`: the demo as data — the profile, each review with
  the agent's reading, the agent's draft beside the text a person approved and
  posted, the insights and how the drafts were generated — for a site to
  replay (bash-365.com's reputation demo reads it).

It refuses to run unless `ZER0_GBP_SIMULATOR` names a simulator: it never
touches a real Business Profile.
"""

import json
import urllib.request
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management.base import BaseCommand, CommandError
from wagtail.models import Site

from outbox.consumers import handle_envelope
from outbox.models import OutboxEvent
from reputation import services
from reputation.google.client import simulator
from reputation.models import Profile, ProfileEdit, Reply, Review
from reputation.simulator.server import scenario_file

EVENT = services.EVENT


def _post(base: str, path: str, body: dict) -> dict:
    request = urllib.request.Request(
        f"{base}{path}", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(request, timeout=10) as answer:  # noqa: S310 — the simulator, checked local above
        return json.loads(answer.read() or b"{}")


class Command(BaseCommand):
    help = "The reputation demo against the simulated Business Profile: seed, deliver, capture."

    def add_arguments(self, parser):
        parser.add_argument("step", choices=["seed", "deliver", "capture"])
        parser.add_argument("--username", default="editor", help="seed: the person who runs the demo")
        parser.add_argument("--scenario", default="demo", help="seed: the fictional business, demo or restaurant")
        parser.add_argument("--out", help="capture: write the JSON here instead of printing it")

    def handle(self, *args, step, username, out=None, scenario="demo", **options):
        base = simulator()
        if not base:
            raise CommandError(
                "set ZER0_GBP_SIMULATOR to the simulated Business Profile (python -m reputation.simulator)"
            )
        getattr(self, step)(base, username=username, out=out, scenario=scenario)

    # ── seed ───────────────────────────────────────────────────────────────
    def seed(self, base, *, username, scenario="demo", **_):
        person = get_user_model().objects.filter(username=username).first()
        if person is None:
            raise CommandError(f"no person {username!r}: run manage.py seed_demo first")
        person.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="reputation", codename__in=["change_profile", "respond_review"]
            )
        )
        try:
            dataset = json.loads(scenario_file(scenario).read_text())
        except ValueError as e:
            raise CommandError(str(e)) from e
        _post(base, "/_sim/reset", {"scenario": scenario})
        site = Site.objects.filter(is_default_site=True).first() or Site.objects.first()
        title = dataset["business"]["title"]
        Profile.objects.filter(name=title).delete()
        profile = Profile.objects.create(site=site, name=title, reply_guidance=dataset["guidance"], created_by=person)
        self.stdout.write(
            f"profile {profile.public_id} for {site.site_name or site.hostname}; simulator reset at {base}"
        )

    # ── deliver ────────────────────────────────────────────────────────────
    def deliver(self, base, **_):
        ran = 0
        for event in OutboxEvent.objects.filter(type=EVENT).order_by("created_at"):
            ran += len(handle_envelope(event.envelope()))
        self.stdout.write(f"handled {ran} new-review event(s)")

    # ── capture ────────────────────────────────────────────────────────────
    def capture(self, base, *, out=None, **_):
        profile = Profile.objects.exclude(location="").order_by("-updated_at").first()
        if profile is None:
            raise CommandError("no connected profile: run the demo first")
        data = {
            "simulated": True,
            "note": "A fictional business on a simulated Business Profile; the drafts were generated by the platform's "
            "reputation agent and approved by a person in the studio.",
            "business": profile.snapshot,
            "profile": {
                "name": profile.name,
                "auto_draft": profile.auto_draft,
                "armed": profile.armed,
                "reply_guidance": profile.reply_guidance,
                "average_rating": profile.average_rating,
                "total_reviews": profile.total_reviews,
            },
            "reviews": [self._review(r) for r in profile.reviews.filter(gone=False).order_by("created")],
            "edits": [
                {"changes": e.changes, "base": e.base, "status": e.status}
                for e in ProfileEdit.objects.filter(profile=profile).order_by("created_at")
            ],
            "insights": services.insights_for([profile]),
        }
        text = json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n"
        if out:
            Path(out).write_text(text, encoding="utf-8")
            self.stdout.write(f"wrote {out}")
        else:
            self.stdout.write(text, ending="")

    @staticmethod
    def _review(review: Review) -> dict:
        replies = []
        for reply in review.replies.order_by("created_at"):
            run = reply.run
            drafted = ((run.output or {}).get("json") or {}).get("reply", "") if run else ""
            step = run.steps.filter(kind="llm").first() if run else None
            replies.append(
                {
                    "status": reply.status,
                    "origin": reply.origin,
                    "draft": drafted or (reply.text if reply.origin == Reply.Origin.PERSON else ""),
                    "text": reply.text,
                    "edited_by_person": bool(drafted) and drafted.strip() != reply.text.strip(),
                    "guard": reply.guard,
                    "approved_by": reply.approved_by.username if reply.approved_by else None,
                    "posted_at": reply.posted_at,
                    "model": step.name if step else None,
                    "backend": run.llm_backend if run else None,
                    "trigger": run.trigger if run else None,
                }
            )
        return {
            "id": review.google_id,
            "rating": review.rating,
            "reviewer": services.short_name(review.reviewer) if review.reviewer else "A customer",
            "text": review.comment,
            "written": review.created,
            "analysis": review.analysis if review.analysis_current else None,
            "reply_on_google": review.reply,
            "replied": review.replied,
            "featured": review.featured,
            "replies": replies,
        }
