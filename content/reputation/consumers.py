"""The new-review consumer: when a sync finds a review that is new or changed
(`content.review.received`, schemas/events/), a profile set to auto draft
gets the `reputation` agent's analysis of it and a draft reply — a draft, never
a post.

The drafting is a run of the GitOps agent (agents/definitions/reputation.yaml),
so it is audited like any agent's work and goes through the registry as the
agent user. The outbox dedupes the event per consumer (`ProcessedEvent`);
`services.auto_draft_due` also skips the first sync's backlog, a review the
business already replied to or has a reply waiting for, one gone from Google,
and a profile past its daily cap (`REPUTATION_AUTO_DRAFT_PER_DAY`).
"""

import logging

from outbox.consumers import handler

log = logging.getLogger(__name__)


@handler("content.review.received", consumer="reputation.auto-draft")
def draft_for_new_reviews(envelope: dict):
    from ops.errors import Conflict

    from .services import ask_agent, auto_draft_due

    review = auto_draft_due(envelope)
    if review is None:
        return
    try:
        ask_agent([review], None, draft=True, trigger="event", event_id=envelope["id"])
    except Conflict as e:
        log.warning("reputation: review %s was not drafted: %s", review.public_id, e.message)
