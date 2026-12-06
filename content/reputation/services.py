"""Reputation's commands: a profile and its connection to Google, the sync of
its public profile and reviews, a review's analysis and its replies, edits to
the public profile, what the reviews say (`insights`), and the file a site
shows its chosen reviews from. Views, tools, the agent, the consumer and the
workers call these; nothing else writes the tables.

    Google ──sync (beat, hourly)──▶ reviews ──new review──▶ reputation agent ──▶ analysis + a draft reply
                                                (event)    (a profile set to        (`propose`: nothing leaves)
                                                            auto draft)                     │
         ◀──worker: every gate again──── post (202) ◀── approve ◀── edit ◀───────────────────┘
            a person who may respond    an armed profile,    the exact     a person, or
            approved this exact text    ZER0_GBP_PUBLISH     text          the agent's draft

A profile edit (description, website, phone) takes the same road: a person
proposes it, one who manages profiles approves it, and the worker applies it
through every gate (`gates.edit_blockers`), refusing when Google's profile
changed since. Both writes are idempotent, so a failed one is simply tried
again — nothing is left half-sent.
"""

import json
import logging
import re
from collections.abc import Iterable
from datetime import timedelta
from urllib.parse import urlsplit

import yaml
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from ai import crypto
from ai.models import sites_for
from ai.providers import NotConfigured
from ops.errors import Conflict, Forbidden, Invalid, NotFound
from outbox.services import emit
from suggestions.guard import markup_findings, page_findings

from . import gates, insights
from .google import business, plan
from .google.client import STATE_TTL, Error, OAuth, Session, UserToken, challenge, new_state, new_verifier
from .models import Profile, ProfileEdit, Reply, Review, manages_profiles, responds

log = logging.getLogger(__name__)
EVENT = "content.review.received"
AGENT = "reputation"
OPEN = (Reply.Status.DRAFT, Reply.Status.APPROVED, Reply.Status.POSTING, Reply.Status.FAILED)
EDITABLE = (Reply.Status.DRAFT, Reply.Status.APPROVED, Reply.Status.FAILED)
HISTORY = 10  # a reply's earlier texts kept, newest first
INSTRUCTION_MAX = 500  # what a person may ask the agent for, in characters
PHONE = re.compile(r"\A\+?[0-9 ().-]{5,30}\Z")

__all__ = ["STATE_TTL"]


def _detail(field_name, message):
    return [{"field": field_name, "code": "invalid", "message": message}]


def armed_for_google() -> bool:
    return bool(settings.REPUTATION_ARMED)


def google_app() -> tuple[str, str]:
    return settings.GOOGLE_BUSINESS_CLIENT_ID, settings.GOOGLE_BUSINESS_CLIENT_SECRET


def may_see(profile, user) -> bool:
    return Profile.objects.visible_to(user).filter(pk=profile.pk).exists()


def _manager(user, what: str) -> None:
    if not manages_profiles(user):
        raise Forbidden(f"{what} needs the right to manage reputation profiles")


# ── profiles ───────────────────────────────────────────────────────────────


@transaction.atomic
def save_profile(user, *, profile=None, **fields) -> Profile:
    """Create or change a profile: its site, name, reply guidance, location (one of those its connection manages),
    and the two switches — auto draft, and armed (which needs a connected profile with a location)."""
    _manager(user, "setting up a profile")
    if profile is None:
        site = fields.get("site")
        if site is None:
            raise Invalid("a profile belongs to a site", details=_detail("site", "required"))
        profile = Profile(site=site, created_by=user)
    elif "site" in fields and fields["site"].pk != profile.site_id and profile.reviews.exists():
        raise Conflict("a profile with reviews stays with its site: remove it and set up another")
    for key in ("site", "name", "reply_guidance", "auto_draft"):
        if key in fields:
            setattr(profile, key, fields[key])
    if not str(profile.name or "").strip():
        raise Invalid("a profile needs a name", details=_detail("name", "required"))
    if "location" in fields and fields["location"] != profile.location:
        _choose(profile, str(fields["location"] or ""))
    if "armed" in fields:
        if fields["armed"] and not (profile.connected and profile.location):
            raise Conflict("connect the profile and choose its location before arming it")
        profile.armed = bool(fields["armed"])
    profile.save()
    return profile


def _choose(profile, location: str) -> None:
    if profile.pk and profile.reviews.exists():
        raise Conflict("this profile already holds another location's reviews: remove it and set up another")
    if not location:
        profile.account = profile.location = ""
        profile.snapshot, profile.armed = {}, False
        return
    chosen = next((c for c in profile.choices or [] if c.get("location") == location), None)
    if chosen is None:
        raise Invalid(
            "choose one of the locations the connection manages", details=_detail("location", "not one of them")
        )
    twin = Profile.objects.filter(location=location).exclude(pk=profile.pk).first()
    if twin is not None:
        raise Conflict(f"{twin.name} already is that Google location: one profile per location")
    profile.account, profile.location = chosen["account"], location
    profile.snapshot = {k: v for k, v in chosen.items() if k != "account"}


def delete_profile(profile, user) -> None:
    """The profile and what the platform kept of it — its reviews as read, drafts and edits. Nothing on Google
    changes; the grant is given back."""
    _manager(user, "removing a profile")
    sealed = profile.credential_encrypted
    profile.delete()
    if sealed:
        from .tasks import revoke_grant

        transaction.on_commit(lambda: revoke_grant.delay(sealed))


def disconnect(profile, user) -> Profile:
    _manager(user, "disconnecting a profile")
    sealed = profile.credential_encrypted
    profile.forget_credentials()
    profile.armed = False
    profile.save()
    if sealed:
        from .tasks import revoke_grant

        # Google keeps a grant until it is given back: the worker revokes it from the credential as it was sealed,
        # so the token never crosses the queue in the clear.
        transaction.on_commit(lambda: revoke_grant.delay(sealed))
    return profile


def revoke(sealed: str) -> bool:
    """Give back the grant behind a credential as a profile sealed it. Best effort: the profile has already
    forgotten it, so a refusal or a Google out of reach is logged, never raised."""
    try:
        values = json.loads(crypto.decrypt(sealed))
    except (crypto.InvalidToken, ValueError):
        return False
    token = values.get("refresh_token") or values.get("access_token")
    client_id, client_secret = google_app()
    if not token or not (client_id and client_secret):
        return False
    try:
        OAuth(client_id, client_secret).revoke(token)
    except Error as e:
        log.warning("reputation: Google did not take back a disconnected profile's grant: %s", e)
        return False
    return True


@transaction.atomic
def rotate_credentials(**_signal) -> int:
    """Every profile's credential and pending code under the AI layer's first key (`manage.py
    rotate_ai_credentials`); one no key can read stops the rotation, naming the profile, before anything is
    written."""
    rows = list(Profile.objects.exclude(credential_encrypted="", pending_encrypted=""))
    fresh = []
    for profile in rows:
        try:
            fresh.append(
                [crypto.encrypt(crypto.decrypt(v)) for v in (profile.credential_encrypted, profile.pending_encrypted)]
            )
        except crypto.InvalidToken as e:
            raise NotConfigured(
                f"the credential of the reputation profile {profile.name!r} was encrypted with a key that is gone: "
                "add that key to AI_CREDENTIAL_KEYS and rotate again, or connect the profile again"
            ) from e
    for profile, (credential, pending) in zip(rows, fresh, strict=True):
        Profile.objects.filter(pk=profile.pk).update(credential_encrypted=credential, pending_encrypted=pending)
    return len(rows)


# ── connecting ─────────────────────────────────────────────────────────────


def start_connect(profile, user, redirect_uri: str) -> dict:
    """Google's consent URL for the business's owner, with a fresh `state` and a PKCE verifier the caller keeps
    for this browser session (and nowhere else) until Google comes back."""
    _manager(user, "connecting a profile")
    client_id, client_secret = google_app()
    if not client_id or not client_secret:
        raise Conflict("set GOOGLE_BUSINESS_CLIENT_ID and GOOGLE_BUSINESS_CLIENT_SECRET before connecting a profile")
    state, verifier = new_state(), new_verifier()
    url = OAuth(client_id, client_secret).authorize_url(
        redirect_uri=redirect_uri, state=state, code_challenge=challenge(verifier)
    )
    return {"url": url, "state": state, "verifier": verifier}


def connect_refused(profile, reason: str) -> None:
    Profile.objects.filter(pk=profile.pk).update(last_error=f"Google: {reason}"[:1000])


@transaction.atomic
def finish_connect(profile, *, code: str, verifier: str, redirect_uri: str) -> Profile:
    from .tasks import exchange_code

    if not code:
        raise Invalid("Google sent no authorization code")
    profile.set_pending({"code": code, "verifier": verifier, "redirect_uri": redirect_uri})
    profile.last_error = ""
    profile.save(update_fields=["pending_encrypted", "last_error", "updated_at"])
    transaction.on_commit(lambda: exchange_code.delay(profile.pk))
    return profile


def exchange(profile) -> Profile:
    """In the worker: the code for a token pair, stored encrypted; then the accounts and locations it manages, so
    a person chooses one — a profile that already names its location keeps it only while the connection manages
    it (through an account the connection reaches it by), and one with a single location to choose from takes it."""
    pending = profile.pending()
    if not pending:
        return profile
    try:
        token = OAuth(*google_app()).exchange(
            code=pending["code"], redirect_uri=pending["redirect_uri"], code_verifier=pending["verifier"]
        )
        client = Session(UserToken(access_token=token.access_token)).client()
        found = business.accounts(client)
        choices = [loc for account in found for loc in business.locations(client, account["name"])]
    except (Error, ValueError) as e:
        Profile.objects.filter(pk=profile.pk).update(pending_encrypted="", last_error=f"Google: {e}"[:1000])
        return profile
    if not token.refresh_token:
        message = "Google sent no refresh token: remove the platform's access at myaccount.google.com and connect again"
        Profile.objects.filter(pk=profile.pk).update(pending_encrypted="", last_error=message)
        return profile
    if profile.location and not any(c["location"] == profile.location for c in choices):
        message = f"the Google account you approved as does not manage {profile.label}: sign in as one that does"
        try:
            OAuth(*google_app()).revoke(token.refresh_token)
        except Error as e:
            log.warning("reputation: could not give Google back a token it did not need: %s", e)
        Profile.objects.filter(pk=profile.pk).update(pending_encrypted="", last_error=message)
        return profile
    profile.set_pending(None)
    profile.set_credentials({"access_token": token.access_token, "refresh_token": token.refresh_token})
    profile.expires_at, profile.scopes = token.expires_at, token.scopes
    profile.connected_as = ", ".join(a["label"] for a in found)[:255]
    profile.choices = choices
    profile.last_error = ""
    if profile.location:
        # The account this connection reaches the location through: another Google sign-in may manage it from another.
        through = [c["account"] for c in choices if c["location"] == profile.location]
        profile.account = profile.account if profile.account in through else through[0]
    if not profile.location and len(choices) == 1:
        taken = Profile.objects.filter(location=choices[0]["location"]).exclude(pk=profile.pk).exists()
        if not taken:
            _choose(profile, choices[0]["location"])
    profile.save()
    if profile.location:
        from .tasks import sync_profile

        transaction.on_commit(lambda: sync_profile.delay(profile.pk))
    return profile


def session_for(profile) -> Session:
    def keep(token):
        """A renewed access token replaces the stored one, so the next run does not renew again."""
        stored = profile.credentials()
        if stored:
            profile.set_credentials({**stored, "access_token": token.access_token})
            profile.expires_at = token.expires_at
            profile.save(update_fields=["credential_encrypted", "expires_at", "connected_at", "updated_at"])

    stored = profile.credentials()
    client_id, client_secret = google_app()
    token = UserToken(
        access_token=stored.get("access_token", ""),
        refresh_token=stored.get("refresh_token", ""),
        client_id=client_id,
        client_secret=client_secret,
        expires_at=profile.expires_at,
    )
    return Session(token, keep=keep)


# ── the sync ───────────────────────────────────────────────────────────────


def ask_sync(profile, user) -> None:
    if not may_see(profile, user):
        raise NotFound("no such profile")
    if not (profile.connected and profile.location):
        raise Conflict("connect the profile and choose its location before syncing it")
    from .tasks import sync_profile

    transaction.on_commit(lambda: sync_profile.delay(profile.pk))


def sync(profile, *, now=None) -> dict:
    """In the worker: the public profile and every review, as Google has them now. A review not seen before, or
    one its author changed, is announced (`content.review.received`) in the transaction that keeps it; the
    first sync's are `backlog`, which nothing drafts for automatically. A review missing from a complete read is
    marked gone; an incomplete one (more than `business.MAX_PAGES` pages) marks nothing."""
    now = now or timezone.now()
    if not (profile.connected and profile.location):
        return {"read": 0}
    session = session_for(profile)
    try:
        snapshot = session.run(lambda c: business.location(c, profile.location))
        read = session.run(lambda c: business.reviews(c, profile.account, profile.location))
    except Error as e:
        Profile.objects.filter(pk=profile.pk).update(last_error=f"sync: {e}"[:1000])
        raise
    with transaction.atomic():
        profile = Profile.objects.select_for_update().get(pk=profile.pk)
        backlog = profile.synced_at is None
        known = {r.google_id: r for r in profile.reviews.all()}
        new = changed = 0
        for row in read["reviews"]:
            review = known.pop(row["google_id"], None)
            fresh = review is None
            if fresh:
                review = Review(profile=profile, google_id=row["google_id"])
            moved = not fresh and (review.rating, review.comment) != (row["rating"], row["comment"])
            for key in (
                "rating",
                "comment",
                "reviewer",
                "anonymous",
                "created",
                "updated",
                "reply",
                "replied",
                "reply_state",
            ):
                setattr(review, key, row[key])
            review.gone, review.synced_at = False, now
            review.save()
            if fresh or moved:
                new += fresh
                changed += moved
                emit(
                    EVENT,
                    {
                        "profile": str(profile.public_id),
                        "review": str(review.public_id),
                        "site_id": profile.site_id,
                        "rating": review.rating,
                        "new": fresh,
                        "replied": bool(review.reply),
                        "backlog": backlog,
                    },
                    subject=f"review:{review.public_id}",
                )
        gone = 0
        if read["complete"]:
            gone = Review.objects.filter(pk__in=[r.pk for r in known.values()], gone=False).update(gone=True)
        profile.snapshot = {**snapshot, "location": profile.location}
        profile.average_rating, profile.total_reviews = read["average"], read["total"]
        profile.synced_at, profile.sync_complete, profile.last_error = now, read["complete"], ""
        profile.save()
    return {"read": len(read["reviews"]), "new": new, "changed": changed, "gone": gone, "complete": read["complete"]}


def sync_due() -> int:
    """From beat: every connected profile with a location, each on its own — one Google refuses is recorded on
    the profile, and the rest still run."""
    done = 0
    for profile in Profile.objects.exclude(credential_encrypted="").exclude(location=""):
        try:
            sync(profile)
            done += 1
        except Error as e:
            log.warning("reputation: sync of profile %s failed: %s", profile.public_id, e)
        except Exception:  # noqa: BLE001 — anything else is a bug for the log, never a reason to skip the next profile
            log.exception("reputation: sync of profile %s failed", profile.public_id)
    return done


# ── reviews: featuring, analysis, the agent ────────────────────────────────


def set_featured(review, user, featured: bool) -> Review:
    """Showing a review on the site speaks for the business: someone who may respond, or manages profiles."""
    if not (responds(user) or manages_profiles(user)):
        raise Forbidden("choosing reviews for the site needs the right to respond to reviews")
    if featured and review.gone:
        raise Conflict("the review is no longer on Google")
    review.featured = bool(featured)
    review.save(update_fields=["featured"])
    return review


def agent_definition():
    from agents.models import AgentDefinition

    definition = AgentDefinition.objects.filter(slug=AGENT).first()
    if definition is None:
        raise Conflict("the reputation agent is missing: run manage.py sync_agents --publish")
    return definition


def ask_agent(reviews: Iterable[Review], user, *, draft: bool, trigger="rest", event_id="", extra=None, kind=""):
    """A run of the `reputation` agent per review: its analysis and — with `draft` — a reply to approve. `extra`
    joins the run's input (a person's instruction; the reply to revise), and `kind` names its recording."""
    from agents.runner import RunRefused, start_run

    definition = agent_definition()
    kind = kind or ("draft" if draft else "read")
    runs = []
    for review in reviews:
        try:
            runs.append(
                start_run(
                    definition,
                    trigger=trigger,
                    target=review,
                    # `scenario` names the run's recording (agents/llm.py): one per review and kind of run, so a demo
                    # recorded once against a live model replays exactly with LLM_BACKEND=recorded.
                    input={
                        "review": str(review.public_id),
                        "draft": draft,
                        **(extra or {}),
                        "scenario": f"review-{review.google_id}-{kind}",
                    },
                    user=user,
                    event_id=event_id,
                )
            )
        except RunRefused as e:
            raise Conflict(str(e)) from e
    return runs


def _instruction(text) -> str:
    text = str(text or "").strip()
    if len(text) > INSTRUCTION_MAX:
        raise Invalid(
            f"say it in {INSTRUCTION_MAX} characters or fewer",
            details=_detail("instruction", f"at most {INSTRUCTION_MAX} characters"),
        )
    return text


def ask_for_review(review, user, *, draft: bool, instruction: str = ""):
    """The agent's reading of a review and — with `draft` — a reply to approve, written as the person's
    `instruction` asks when they gave one."""
    if review.gone:
        raise Conflict("the review is no longer on Google")
    if draft and open_reply(review) is not None:
        raise Conflict("the review already has a reply waiting: revise or edit that one")
    instruction = _instruction(instruction) if draft else ""
    return ask_agent([review], user, draft=draft, extra={"instruction": instruction} if instruction else None)[0]


def revise_reply(reply, user, *, instruction: str = "", fresh: bool = False):
    """A person asks the agent to rewrite a reply that waits for approval: as `instruction` says, or — `fresh` —
    a new draft in place of this one. The run carries the digest of the text it was asked about, so a text a person
    changed meanwhile is kept, not overwritten (`revise_text`)."""
    reply = Reply.objects.select_related("review__profile").get(pk=reply.pk)
    if not may_draft(reply.review, user):
        raise NotFound("no such reply")
    if reply.status not in EDITABLE:
        raise Conflict(f"a reply that is {reply.status} is not revised")
    if reply.review.gone:
        raise Conflict("the review is no longer on Google")
    instruction = _instruction(instruction)
    if not instruction and not fresh:
        raise Invalid("say what to change, or ask for a new draft", details=_detail("instruction", "required"))
    extra = {"reply": str(reply.public_id), "base": reply.text_digest, "instruction": instruction, "fresh": fresh}
    return ask_agent([reply.review], user, draft=True, extra=extra, kind="revise")[0]


def analyse_unread(profile, user, *, limit: int = 25) -> list:
    """The agent's reading of the reviews of `profile` that have none, or whose text changed since — at most
    `limit` runs at once, each with its own budget; no reply is drafted."""
    if not may_see(profile, user):
        raise NotFound("no such profile")
    rows = [r for r in profile.reviews.filter(gone=False).order_by("-created") if not r.analysis_current][:limit]
    return ask_agent(rows, user, draft=False)


def record_analysis(review, values: dict, *, run=None) -> Review:
    """Keep the agent's reading of a review (sentiment, topics, a summary, whether it needs a person, its
    language), tied to the rating and text it read."""
    topics = [str(t).strip().lower()[:40] for t in values.get("topics") or [] if str(t).strip()][:5]
    review.analysis = {
        "sentiment": values["sentiment"],
        "topics": topics,
        "summary": str(values.get("summary") or "")[:500],
        "needs_attention": bool(values.get("needs_attention")),
        "language": str(values.get("language") or "")[:16],
    }
    review.analysis_digest, review.analyzed_at, review.analysis_run = review.content_digest, timezone.now(), run
    review.save(update_fields=["analysis", "analysis_digest", "analyzed_at", "analysis_run"])
    return review


# ── replies ────────────────────────────────────────────────────────────────


def reply_guard(text: str, site) -> list[dict]:
    """The brand guard on a reply (the site's bans, the active brand rules, the built-in filler), no active markup,
    and Google's own limits as errors."""
    findings = [{"level": "error", "message": p} for p in gates.text_problems(text)]
    return findings + markup_findings(text or "") + page_findings(text or "", site=site)


def open_reply(review) -> Reply | None:
    return review.replies.filter(status__in=OPEN).first()


def may_draft(review, user) -> bool:
    return Review.objects.visible_to(user).filter(pk=review.pk).exists()


@transaction.atomic
def draft_reply(review, user, text: str, *, origin=Reply.Origin.PERSON, run=None) -> Reply:
    """A draft reply — never approved, never posted. One reply waits per review at a time."""
    if origin == Reply.Origin.PERSON and not may_draft(review, user):
        raise NotFound("no such review")
    review = Review.objects.select_for_update().get(pk=review.pk)
    if review.gone:
        raise Conflict("the review is no longer on Google")
    if (waiting := open_reply(review)) is not None:
        raise Conflict(f"the review already has a reply waiting ({waiting.get_status_display().split(' —')[0]})")
    return Reply.objects.create(
        review=review,
        text=str(text or "").strip(),
        origin=origin,
        run=run,
        guard=reply_guard(text, review.profile.site),
        base_replied=review.replied,
        created_by=user if origin == Reply.Origin.PERSON else None,
    )


def _replace(reply, text: str, *, by: str, instruction: str = "") -> bool:
    """Give `reply` a new text, keeping the one it had in its history; an approval was of that text, so it is gone —
    who gave it and when included — and an approved or failed reply is a draft again. False when the text is the
    same."""
    text = str(text or "").strip()
    if text == reply.text:
        return False
    earlier = {"text": reply.text, "at": timezone.now().isoformat(), "by": by, "instruction": instruction}
    reply.history = [earlier, *(reply.history or [])][:HISTORY]
    reply.text = text
    reply.guard = reply_guard(text, reply.review.profile.site)
    reply.approved_by, reply.approved_at, reply.approved_digest = None, None, ""
    if reply.status in (Reply.Status.APPROVED, Reply.Status.FAILED):
        reply.status = Reply.Status.DRAFT  # its approval was of the text it had
    return True


@transaction.atomic
def edit_reply(reply, user, text: str) -> Reply:
    reply = Reply.objects.select_for_update().select_related("review__profile").get(pk=reply.pk)
    if not may_draft(reply.review, user):
        raise NotFound("no such reply")
    if reply.status not in EDITABLE:
        raise Conflict(f"a reply that is {reply.status} is not edited")
    _replace(reply, text, by="person")
    reply.save()
    return reply


@transaction.atomic
def revise_text(reply, text: str, *, base: str = "", instruction: str = "", run=None) -> Reply:
    """The agent's rewrite of a reply that waits (`reputation.revise_reply`): the text it replaces kept in the
    history, never approved. Refused when the reply changed since `base` (the digest of the text the revision was
    asked about) — the newer text is a person's, and it stays."""
    reply = Reply.objects.select_for_update().select_related("review__profile").get(pk=reply.pk)
    if reply.status not in EDITABLE:
        raise Conflict(f"a reply that is {reply.status} is not revised")
    if reply.review.gone:
        raise Conflict("the review is no longer on Google")
    if base and base != reply.text_digest:
        raise Conflict("the reply changed after the revision was asked for; its newer text is kept")
    if _replace(reply, text, by="agent", instruction=str(instruction or "")[:INSTRUCTION_MAX]):
        reply.origin, reply.run = Reply.Origin.AGENT, run
    reply.save()
    return reply


@transaction.atomic
def approve_reply(reply, user) -> Reply:
    reply = Reply.objects.select_for_update().select_related("review__profile").get(pk=reply.pk)
    if not responds(user) or not may_draft(reply.review, user):
        raise Forbidden("approving a reply needs the right to respond to reviews")
    if reply.status not in (Reply.Status.DRAFT, Reply.Status.FAILED):
        raise Conflict(f"a reply that is {reply.status} is not approved")
    reply.guard = reply_guard(reply.text, reply.review.profile.site)
    errors = [f["message"] for f in reply.guard if f["level"] == "error"]
    if errors:
        raise Conflict("the brand guard has errors: " + "; ".join(errors), code="reputation.guard")
    reply.status, reply.approved_by, reply.approved_at = Reply.Status.APPROVED, user, timezone.now()
    reply.approved_digest, reply.error = reply.text_digest, ""
    reply.save()
    return reply


@transaction.atomic
def reject_reply(reply, user, reason: str = "") -> Reply:
    # The row as it is now, held: a Post that landed since the caller read it is not overwritten, nor sent after this.
    reply = Reply.objects.select_for_update().select_related("review__profile").get(pk=reply.pk)
    if not responds(user) or not may_draft(reply.review, user):
        raise Forbidden("rejecting a reply needs the right to respond to reviews")
    if reply.status not in EDITABLE:
        raise Conflict(f"a reply that is {reply.status} is not rejected")
    reply.status, reply.reason, reply.approved_digest = Reply.Status.REJECTED, str(reason or "")[:1000], ""
    reply.save()
    return reply


@transaction.atomic
def delete_reply(reply, user) -> None:
    reply = Reply.objects.select_for_update().select_related("review__profile").get(pk=reply.pk)
    if not may_draft(reply.review, user):
        raise NotFound("no such reply")
    if reply.status not in (Reply.Status.DRAFT, Reply.Status.REJECTED):
        raise Conflict("only a draft or a rejected reply is deleted")
    reply.delete()


def _stale(row) -> bool:
    """An attempt queued or claimed longer ago than a task may run (`tasks.SEND_TIME_LIMIT`): its worker died, or no
    worker took it. Both writes are idempotent, so such an attempt is simply made again."""
    from .tasks import SEND_TIME_LIMIT

    began = row.attempted_at or row.updated_at
    return began is not None and timezone.now() - began > timedelta(seconds=SEND_TIME_LIMIT)


def reply_preview(reply, *, force: bool = False) -> list[dict]:
    return [b.as_dict() for b in gates.reply_blockers(reply, armed=armed_for_google(), force=force)]


@transaction.atomic
def request_post(reply, user, *, force: bool = False, agent: bool = False) -> Reply:
    """A person who may respond asks for the reply to go — or the armed agent, through `reputation.post_reply`,
    whose call the registry already held to the `auto` policy and the respond permission, and which never forces:
    every gate now (the worker asks again), then the worker is queued."""
    from .tasks import post_reply

    reply = Reply.objects.select_for_update().select_related("review__profile").get(pk=reply.pk)
    if agent:
        force = False
    elif not responds(user) or not may_draft(reply.review, user):
        raise Forbidden("posting a reply needs the right to respond to reviews")
    if reply.status == Reply.Status.POSTING:
        if not _stale(reply):
            raise Conflict("it is being posted now: wait for it", code="reputation.posting")
        # Its worker died, or none took it: Google's write replaces the reply, so trying again cannot post twice.
        reply.status, reply.error = Reply.Status.FAILED, "the worker did not finish the last attempt"
    reply.guard = reply_guard(reply.text, reply.review.profile.site)  # a ban added since the approval holds too
    blockers = gates.reply_blockers(reply, armed=armed_for_google(), force=force)
    if blockers:
        raise Conflict(
            "; ".join(f"{b.code}: {b.message}" for b in blockers),
            code="reputation.blocked",
            details=[{"field": b.code, "code": b.code, "message": b.message} for b in blockers],
        )
    reply.status, reply.error, reply.attempted_at = Reply.Status.POSTING, "", None
    reply.save()
    transaction.on_commit(lambda: post_reply.delay(reply.pk, force))
    return reply


def deliver(reply_id: int, *, force: bool = False) -> Reply:
    """In the worker: claim the attempt, ask every gate again, post the reply, keep what Google kept."""
    with transaction.atomic():
        claimed = Reply.objects.filter(pk=reply_id, status=Reply.Status.POSTING, attempted_at=None).update(
            attempted_at=timezone.now()
        )
    reply = Reply.objects.select_related("review__profile").get(pk=reply_id)
    if not claimed:
        return reply
    reply.guard = reply_guard(reply.text, reply.review.profile.site)
    blockers = gates.reply_blockers(reply, armed=armed_for_google(), force=force)
    if blockers:
        return _failed_reply(reply, "; ".join(b.message for b in blockers))
    review, profile = reply.review, reply.review.profile
    try:
        kept = session_for(profile).run(
            lambda c: business.reply(c, profile.account, profile.location, review.google_id, reply.text)
        )
    except Error as e:
        return _failed_reply(reply, f"Google: {e}")
    with transaction.atomic():
        Review.objects.filter(pk=review.pk).update(
            reply=kept["reply"], replied=kept["replied"] or timezone.now(), reply_state=kept["reply_state"]
        )
        Reply.objects.filter(pk=reply.pk).update(status=Reply.Status.POSTED, posted_at=timezone.now(), error="")
    reply.refresh_from_db()
    return reply


def _failed_reply(reply, message: str) -> Reply:
    Reply.objects.filter(pk=reply.pk).update(status=Reply.Status.FAILED, error=message[:2000])
    reply.refresh_from_db()
    return reply


# ── profile edits ──────────────────────────────────────────────────────────


def clean_changes(changes: dict) -> tuple[dict, list[str]]:
    """The changes a person asked for, trimmed, and what Google would refuse in them."""
    unknown = sorted(set(changes) - set(plan.EDITABLE))
    if unknown:
        raise Invalid(
            f"a profile edit changes {', '.join(plan.EDITABLE)}", details=_detail("changes", ", ".join(unknown))
        )
    clean = {k: str(v or "").strip() for k, v in changes.items()}
    problems = []
    if not clean:
        problems.append("an edit changes at least one field")
    if len(clean.get("description", "")) > plan.DESCRIPTION_MAX:
        problems.append(f"a description is at most {plan.DESCRIPTION_MAX} characters")
    if "website" in clean:
        parts = urlsplit(clean["website"])
        if parts.scheme not in ("http", "https") or not parts.hostname:
            problems.append("a website is an http(s) address")
    if "phone" in clean and not PHONE.match(clean["phone"]):
        problems.append("a phone number is digits, spaces, + ( ) . and -")
    return clean, problems


@transaction.atomic
def propose_edit(profile, user, changes: dict) -> ProfileEdit:
    _manager(user, "editing a profile")
    if not profile.location:
        raise Conflict("choose the profile's location before editing it")
    clean, problems = clean_changes(changes)
    if problems:
        raise Invalid(
            "; ".join(problems), details=[{"field": "changes", "code": "invalid", "message": p} for p in problems]
        )
    snapshot = profile.snapshot or {}
    if all(snapshot.get(k, "") == v for k, v in clean.items()):
        raise Invalid("the profile already reads like that", details=_detail("changes", "unchanged"))
    return ProfileEdit.objects.create(
        profile=profile, changes=clean, base={k: snapshot.get(k, "") for k in clean}, created_by=user
    )


@transaction.atomic
def approve_edit(edit, user) -> ProfileEdit:
    _manager(user, "approving a profile edit")
    edit = ProfileEdit.objects.select_for_update().get(pk=edit.pk)
    if edit.status not in (ProfileEdit.Status.DRAFT, ProfileEdit.Status.FAILED):
        raise Conflict(f"an edit that is {edit.status} is not approved")
    edit.status, edit.approved_by, edit.approved_at = ProfileEdit.Status.APPROVED, user, timezone.now()
    edit.approved_digest, edit.error = edit.changes_digest, ""
    edit.save()
    return edit


@transaction.atomic
def reject_edit(edit, user, reason: str = "") -> ProfileEdit:
    _manager(user, "rejecting a profile edit")
    edit = ProfileEdit.objects.select_for_update().get(pk=edit.pk)
    if edit.status not in (ProfileEdit.Status.DRAFT, ProfileEdit.Status.APPROVED, ProfileEdit.Status.FAILED):
        raise Conflict(f"an edit that is {edit.status} is not rejected")
    edit.status, edit.reason, edit.approved_digest = ProfileEdit.Status.REJECTED, str(reason or "")[:1000], ""
    edit.save()
    return edit


def edit_preview(edit, *, force: bool = False) -> list[dict]:
    _, problems = clean_changes(edit.changes)
    return [b.as_dict() for b in gates.edit_blockers(edit, armed=armed_for_google(), problems=problems, force=force)]


@transaction.atomic
def request_apply(edit, user, *, force: bool = False) -> ProfileEdit:
    from .tasks import apply_edit

    _manager(user, "applying a profile edit")
    edit = ProfileEdit.objects.select_for_update().select_related("profile").get(pk=edit.pk)
    if edit.status == ProfileEdit.Status.APPLYING:
        if not _stale(edit):
            raise Conflict("it is being applied now: wait for it", code="reputation.applying")
        edit.status, edit.error = ProfileEdit.Status.FAILED, "the worker did not finish the last attempt"
    _, problems = clean_changes(edit.changes)
    blockers = gates.edit_blockers(edit, armed=armed_for_google(), problems=problems, force=force)
    if blockers:
        raise Conflict("; ".join(f"{b.code}: {b.message}" for b in blockers), code="reputation.blocked")
    edit.status, edit.error, edit.attempted_at = ProfileEdit.Status.APPLYING, "", None
    edit.save()
    transaction.on_commit(lambda: apply_edit.delay(edit.pk, force))
    return edit


def apply(edit_id: int, *, force: bool = False) -> ProfileEdit:
    """In the worker: read Google's profile again (the gate compares what the edit was made from), apply the edit,
    keep the profile Google answers with."""
    with transaction.atomic():
        claimed = ProfileEdit.objects.filter(pk=edit_id, status=ProfileEdit.Status.APPLYING, attempted_at=None).update(
            attempted_at=timezone.now()
        )
    edit = ProfileEdit.objects.select_related("profile").get(pk=edit_id)
    if not claimed:
        return edit
    profile = edit.profile
    session = session_for(profile)
    try:
        current = session.run(lambda c: business.location(c, profile.location))
        Profile.objects.filter(pk=profile.pk).update(snapshot={**current, "location": profile.location})
        profile.refresh_from_db()
        edit.profile = profile
        _, problems = clean_changes(edit.changes)
        blockers = gates.edit_blockers(edit, armed=armed_for_google(), problems=problems, force=force)
        if blockers:
            return _failed_edit(edit, "; ".join(b.message for b in blockers))
        updated = session.run(lambda c: business.update(c, profile.location, edit.changes, profile.snapshot))
    except Error as e:
        return _failed_edit(edit, f"Google: {e}")
    with transaction.atomic():
        Profile.objects.filter(pk=profile.pk).update(snapshot={**updated, "location": profile.location})
        ProfileEdit.objects.filter(pk=edit.pk).update(status=ProfileEdit.Status.APPLIED, applied_at=timezone.now())
    edit.refresh_from_db()
    return edit


def _failed_edit(edit, message: str) -> ProfileEdit:
    ProfileEdit.objects.filter(pk=edit.pk).update(status=ProfileEdit.Status.FAILED, error=message[:2000])
    edit.refresh_from_db()
    return edit


# ── what the reviews say, and the site's file ──────────────────────────────


def _row(review) -> dict:
    return {
        "rating": review.rating,
        "comment": review.comment,
        "created": review.created,
        "reply": review.reply,
        "replied": review.replied,
        "gone": review.gone,
        "analysis": review.analysis if review.analysis_current else {},
    }


def insights_for(profiles, *, now=None) -> dict:
    rows = Review.objects.filter(profile__in=profiles)
    return insights.summarize([_row(r) for r in rows], now=now or timezone.now())


def short_name(name: str) -> str:
    """How the site names a reviewer: the first name and the last name's initial, as many review widgets do — the
    review is public on Google, the full name need not be repeated."""
    parts = str(name or "").split()
    if not parts:
        return "A Google user"
    return parts[0] if len(parts) == 1 else f"{parts[0]} {parts[-1][0]}."


def public_file(profile) -> dict:
    """What the site shows: the profile's links, Google's average and count, and the reviews a person chose
    (`featured`), newest first — never one that is gone. Google's attribution goes with them."""
    chosen = profile.reviews.filter(featured=True, gone=False).order_by("-created")
    snapshot = profile.snapshot or {}
    return {
        "source": "Google",
        "attribution": "Reviews from Google",
        "title": snapshot.get("title") or profile.name,
        "maps_uri": snapshot.get("maps_uri", ""),
        "review_uri": snapshot.get("review_uri", ""),
        "average": profile.average_rating,
        "total": profile.total_reviews,
        "synced_at": profile.synced_at.isoformat() if profile.synced_at else None,
        "reviews": [
            {
                "reviewer": short_name(r.reviewer),
                "rating": r.rating,
                "text": r.comment,
                "date": r.created.date().isoformat() if r.created else None,
                "reply": r.reply,
            }
            for r in chosen
        ],
    }


def public_yaml(profile) -> str:
    header = (
        "# Generated by zer0-CMS (reputation/services.py public_file) from the reviews a person chose to show.\n"
        "# Do not edit by hand: choose reviews in the studio's Reputation area and download the file again.\n"
    )
    return header + yaml.safe_dump(public_file(profile), sort_keys=False, allow_unicode=True, width=120)


def public_json(profile) -> str:
    """The same file as JSON, for a site whose build reads JSON rather than Jekyll's YAML (a static site generated
    by a script, say). JSON has no comments, so the provenance goes in a `_generated` key."""
    data = {
        "_generated": "zer0-CMS (reputation/services.py public_file) from the reviews a person chose to show. "
        "Do not edit by hand: choose reviews in the studio's Reputation area and export the file again.",
        **public_file(profile),
    }
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def auto_draft_due(envelope: dict) -> Review | None:
    """The review an event asks the agent to draft for, if it should: a profile set to auto draft, a review that
    is new or changed outside the first sync's backlog, still on Google, with no reply from the business and none
    waiting — under the profile's daily cap."""
    data = envelope["data"]
    review = Review.objects.select_related("profile").filter(public_id=data["review"]).first()
    if review is None or data.get("backlog") or not review.profile.auto_draft:
        return None
    if review.gone or review.reply or open_reply(review) is not None:
        return None
    from django.contrib.contenttypes.models import ContentType

    from agents.models import AgentRun

    since = timezone.now() - timedelta(days=1)
    today = AgentRun.objects.filter(
        agent__slug=AGENT,
        trigger="event",
        created_at__gte=since,
        target_ct=ContentType.objects.get_for_model(Review),
        target_id__in=review.profile.reviews.values("pk"),
    ).count()
    if today >= settings.REPUTATION_AUTO_DRAFT_PER_DAY:
        log.warning("reputation: profile %s reached its %s drafts a day", review.profile.public_id, today)
        return None
    return review


def visible_sites(user) -> list[int]:
    return sites_for(user)
