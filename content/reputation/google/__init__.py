"""A Google Business Profile client: OAuth 2.0 with PKCE through Google's
consent screen, a profile's token renewed by itself, the accounts and locations
a person manages, a location's public profile and its edits, and its reviews
and the business's replies — the counterpart of `distribution/x/` and
`distribution/linkedin/`, over httpx.

Every call it can make is declared in `plan.CALLS` as data — verb, host, path
and a sentence saying what comes back — and `client.Client.request` takes a
call id, never a URL, refusing anything not on that list before a socket opens.
Nothing here decides what to post or whether it may: that is
`reputation.services` and `reputation.gates`.

| Module | What it holds |
|---|---|
| `plan.py` | the hosts, the one scope, the resource names, Google's limits (a reply's 4,096 bytes, a description's 750 characters), what a profile edit may change, and every call as data |
| `client.py` | `Client.request(call_id, …)`: the plan's gate, a bearer token or the app's credentials, retries, scrubbed errors; `OAuth` (consent URL, code exchange, renewal, revocation); `Session` (a profile's token renewed before it lapses or once on a 401) |
| `business.py` | the readers of Google's JSON (pure) and the calls: accounts, locations, a location, its reviews, a reply, a profile edit |
"""

from . import business, plan
from .client import Client, Error, HTTPError, NetworkError, OAuth, Refused, Session, UserToken

__all__ = [
    "Client",
    "Error",
    "HTTPError",
    "NetworkError",
    "OAuth",
    "Refused",
    "Session",
    "UserToken",
    "business",
    "plan",
]
