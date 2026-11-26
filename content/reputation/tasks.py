"""Reputation's work on the worker, never inside a request: exchanging Google's
OAuth code, syncing a profile (on request, and hourly from beat for every
connected profile), posting an approved reply, applying an approved profile
edit, and giving a disconnected profile's grant back to Google.
"""

import logging

from celery import shared_task

from .google import Error
from .models import Profile

log = logging.getLogger(__name__)
SEND_TIME_LIMIT = 300


@shared_task
def exchange_code(profile_id: int) -> None:
    from .services import exchange

    exchange(Profile.objects.get(pk=profile_id))


@shared_task(time_limit=SEND_TIME_LIMIT, soft_time_limit=SEND_TIME_LIMIT - 30)
def sync_profile(profile_id: int) -> dict:
    from .services import sync

    try:
        return sync(Profile.objects.get(pk=profile_id))
    except Error as e:  # the profile says why (`last_error`); the worker stays up
        log.warning("reputation: sync of profile %s failed: %s", profile_id, e)
        return {"error": str(e)}


@shared_task
def sync_all() -> int:
    from .services import sync_due

    return sync_due()


@shared_task(time_limit=SEND_TIME_LIMIT, soft_time_limit=SEND_TIME_LIMIT - 30)
def post_reply(reply_id: int, force: bool = False) -> str:
    from .services import deliver

    return deliver(reply_id, force=force).status


@shared_task(time_limit=SEND_TIME_LIMIT, soft_time_limit=SEND_TIME_LIMIT - 30)
def apply_edit(edit_id: int, force: bool = False) -> str:
    from .services import apply

    return apply(edit_id, force=force).status


@shared_task
def revoke_grant(sealed: str) -> bool:
    from .services import revoke

    return revoke(sealed)
