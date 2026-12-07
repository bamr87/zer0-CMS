"""Every call the Google Business Profile client can make, declared before it
is made — the hosts, the scope, the resource names the rest of the client
shares, and the limits Google sets on a reply and a description.

`Client.request` takes a call id, never a URL, so a request that is not on this
list cannot be expressed. Two assertions keep the list honest, as LinkedIn's
and X's do (`distribution/linkedin/plan.py`, `distribution/x/plan.py`), and both
are tests: every entry's `returns` sentence contains the word "own"
(`own_content_only`), and no declared path reaches another business's data —
search, chains, Google-updated attributes, verification, admins, media,
customers or the account's invitations (`forbidden_path`).

Which API holds what (Google moved accounts and locations to v1; reviews and
replies are still v4, which Google still maintains for them): accounts are the
Account Management API, a location's public profile the Business Information
API, and reviews and replies the v4 My Business API. The Q&A API was shut down
on 2025-11-03, so a profile's questions and answers are not reachable at all.
Every Business Profile API starts with a quota of zero until Google approves
the Cloud project that holds the platform's OAuth client.
"""

import re
from dataclasses import dataclass

SCOPE = "https://www.googleapis.com/auth/business.manage"
AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_HOST = "oauth2.googleapis.com"
ACCOUNTS_HOST = "mybusinessaccountmanagement.googleapis.com"
INFO_HOST = "mybusinessbusinessinformation.googleapis.com"
REVIEWS_HOST = "mybusiness.googleapis.com"
HOSTS = (TOKEN_HOST, ACCOUNTS_HOST, INFO_HOST, REVIEWS_HOST)

REPLY_MAX_BYTES = 4096  # Google refuses a longer reply (ReviewReply.comment)
DESCRIPTION_MAX = 750  # a profile's description, in characters
REVIEWS_PAGE = 50  # the most reviews.list returns at once
# What the platform reads of a location: its public profile and the links Google gives for it.
READ_MASK = "name,title,storefrontAddress,websiteUri,phoneNumbers,regularHours,profile,categories,metadata"
# What a person may change from the studio, and the top-level field of the location each is in — what the update
# mask names (a phone change sends `phoneNumbers` whole, its additional numbers as they were read). A title, an
# address or a category change can send a profile back to verification, so those stay in Google's own interface.
EDITABLE = {"description": "profile", "website": "websiteUri", "phone": "phoneNumbers"}

ACCOUNT = re.compile(r"\Aaccounts/[0-9]{1,30}\Z")
LOCATION = re.compile(r"\Alocations/[0-9]{1,30}\Z")
REVIEW_ID = re.compile(r"\A[A-Za-z0-9_-]{1,200}\Z")
FORBIDDEN = re.compile(
    r"search|chains|googleLocations|attributes:getGoogleUpdated|verif|admins|media|customers|invitations|questions",
    re.I,
)


@dataclass(frozen=True)
class Call:
    id: str
    verb: str
    host: str
    path: str
    purpose: str
    returns: str
    write: bool = False

    @property
    def grant(self) -> bool:
        """OAuth 2.0's token and revocation endpoints: the platform's app authenticates in the form."""
        return self.host == TOKEN_HOST

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "verb": self.verb,
            "host": self.host,
            "path": self.path,
            "write": self.write,
            "purpose": self.purpose,
            "returns": self.returns,
        }


CALLS = [
    Call(
        "token",
        "POST",
        TOKEN_HOST,
        "/token",
        "connect a profile through Google's consent screen, and renew its one-hour access token",
        "this app's own token for the account whose owner consented",
    ),
    Call(
        "revoke",
        "POST",
        TOKEN_HOST,
        "/revoke",
        "give back the grant of a profile a person disconnected",
        "nothing but this app's own grant, revoked",
    ),
    Call(
        "accounts",
        "GET",
        ACCOUNTS_HOST,
        "/v1/accounts",
        "list the Business Profile accounts the person who consented manages",
        "the consenting person's own accounts",
    ),
    Call(
        "locations",
        "GET",
        INFO_HOST,
        "/v1/{account}/locations",
        "list an account's locations, so a person picks the one a site's profile is",
        "the account's own locations, as their public profiles read",
    ),
    Call(
        "location",
        "GET",
        INFO_HOST,
        "/v1/{location}",
        "read a location's public profile: title, address, website, phone, hours, description, categories, links",
        "the profile's own public information",
    ),
    Call(
        "location_update",
        "PATCH",
        INFO_HOST,
        "/v1/{location}",
        "apply a profile edit a person approved: the description, the website or the phone",
        "the profile's own public information, as updated",
        write=True,
    ),
    Call(
        "reviews",
        "GET",
        REVIEWS_HOST,
        "/v4/{account}/{location}/reviews",
        "read the reviews customers left on the profile, newest change first, with the business's replies",
        "the reviews of the profile's own location and its own replies",
    ),
    Call(
        "reply",
        "PUT",
        REVIEWS_HOST,
        "/v4/{account}/{location}/reviews/{review}/reply",
        "post a reply a person approved, replacing the business's earlier reply to that review",
        "the business's own reply, as Google keeps it",
        write=True,
    ),
]

BY_ID = {call.id: call for call in CALLS}


def fetch(call_id: str) -> Call:
    from .client import Refused

    try:
        return BY_ID[call_id]
    except KeyError:
        raise Refused(f"{call_id} is not a declared Google Business Profile call") from None


def own_content_only(calls=None) -> bool:
    return all(re.search(r"\bown\b", call.returns) for call in (CALLS if calls is None else calls))


def forbidden_path(path) -> bool:
    return bool(FORBIDDEN.search(str(path or "")))


def reply_bytes(text) -> int:
    return len(str(text or "").encode("utf-8"))


def describe() -> str:
    """The surface as text, for a terminal or a job summary."""
    lines = ["Google Business Profile calls this CMS can make, and nothing else:", ""]
    for call in CALLS:
        lines.append(f"  {call.verb.ljust(6)} {call.host}{call.path}{'   [write]' if call.write else ''}")
        lines.append(f"    to        {call.purpose}")
        lines.append(f"    returns   {call.returns}")
        lines.append("")
    lines.append(f"One scope: {SCOPE}. No other business's data, no search, no Q&A (Google shut that API down),")
    lines.append("no verification, admins, media or customers. A reply and a profile edit go only once a person")
    lines.append("approved them, to a profile a person armed, on a deployment that armed Google (ZER0_GBP_PUBLISH).")
    return "\n".join(lines)
