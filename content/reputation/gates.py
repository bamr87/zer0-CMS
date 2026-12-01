"""The gates a reply and a profile edit pass before anything goes to Google, in
their fixed order — asked when a person (or the armed agent) asks, and again by
the worker that sends it, as distribution's are (`distribution/gates.py`).

| Gate | Blocks when | Lifted by |
|---|---|---|
| `not_connected` | the profile has no credential | connecting the profile |
| `no_location` | no Google location is chosen | choosing one |
| `review_gone` | the review is no longer on Google | nothing: there is nothing to reply to |
| `invalid` | an empty reply, one over Google's 4,096 bytes, or an edit Google would refuse | editing it — never `force` |
| `guard_error` | the brand guard has an error on the reply — run again when a post is asked for and by the worker, so a ban added since the approval holds | editing the text, or `force` |
| `changed_since` | someone replied on Google after the draft was made, or the profile's field changed after the edit was | `force`, once a person read what is there now |
| `not_approved` | a person has not approved it, or its text is not the text they approved | approval — never `force` |
| `publish_disabled` | the profile is not armed, or the deployment does not post to Google (`ZER0_GBP_PUBLISH`) | the operator — never `force` |

Both writes are idempotent (a reply replaces the business's reply; an edit sets
the values it names), so no attempt is left unconfirmed: a write that failed
can be tried again.
"""

import json
from dataclasses import dataclass

from .google import plan

ORDER = (
    "not_connected",
    "no_location",
    "review_gone",
    "invalid",
    "guard_error",
    "changed_since",
    "not_approved",
    "publish_disabled",
)
FORCEABLE = {"guard_error", "changed_since"}


@dataclass(frozen=True)
class Blocker:
    code: str
    message: str

    @property
    def forceable(self) -> bool:
        return self.code in FORCEABLE

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "forceable": self.forceable}


def _profile(profile, armed: bool) -> list[Blocker]:
    found = []
    if not profile.connected:
        found.append(Blocker("not_connected", "the profile is not connected to Google: connect it"))
    if not (profile.account and profile.location):
        found.append(Blocker("no_location", "no Google location is chosen for the profile"))
    return found


def _armed(profile, armed: bool) -> list[Blocker]:
    if not profile.armed:
        return [Blocker("publish_disabled", "the profile is not armed: a person who manages it arms it")]
    if not armed:
        return [Blocker("publish_disabled", "this deployment does not post to Google (ZER0_GBP_PUBLISH)")]
    return []


def text_problems(text: str) -> list[str]:
    if not str(text or "").strip():
        return ["a reply needs words"]
    size = plan.reply_bytes(text)
    return (
        [f"the reply is {size} bytes; Google takes at most {plan.REPLY_MAX_BYTES}"]
        if size > plan.REPLY_MAX_BYTES
        else []
    )


def reply_blockers(reply, *, armed: bool, force: bool = False) -> list[Blocker]:
    """Every gate that holds `reply` back now, in `ORDER`; with `force`, the forceable ones are lifted."""
    review, profile = reply.review, reply.review.profile
    found = _profile(profile, armed)
    if review.gone:
        found.append(Blocker("review_gone", "the review is no longer on Google"))
    found += [Blocker("invalid", problem) for problem in text_problems(reply.text)]
    errors = [f["message"] for f in reply.guard or [] if f.get("level") == "error"]
    if errors:
        found.append(Blocker("guard_error", "the brand guard: " + "; ".join(errors)))
    if review.replied and (reply.base_replied is None or review.replied > reply.base_replied):
        found.append(Blocker("changed_since", "someone replied to this review on Google after the draft was made"))
    if reply.status not in ("approved", "posting", "failed") or reply.approved_digest != reply.text_digest:
        found.append(Blocker("not_approved", "a person who may respond has not approved this exact text"))
    found += _armed(profile, armed)
    found = [b for b in found if not (force and b.forceable)]
    return sorted(found, key=lambda b: ORDER.index(b.code))


def edit_blockers(edit, *, armed: bool, problems=(), force: bool = False) -> list[Blocker]:
    """Every gate that holds a profile edit back now; `problems` are its own validation's."""
    profile = edit.profile
    found = _profile(profile, armed)
    found += [Blocker("invalid", problem) for problem in problems]
    snapshot = profile.snapshot or {}
    moved = sorted(k for k, v in (edit.base or {}).items() if json.dumps(snapshot.get(k, "")) != json.dumps(v))
    if moved:
        found.append(Blocker("changed_since", f"Google's profile changed since the edit was made: {', '.join(moved)}"))
    if edit.status not in ("approved", "applying", "failed") or edit.approved_digest != edit.changes_digest:
        found.append(Blocker("not_approved", "a person who manages the profile has not approved these exact values"))
    found += _armed(profile, armed)
    found = [b for b in found if not (force and b.forceable)]
    return sorted(found, key=lambda b: ORDER.index(b.code))
