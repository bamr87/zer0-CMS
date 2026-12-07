"""What the platform asks Google Business Profile, and how each answer reads:
the accounts and locations a person who consented manages, a location's public
profile, its reviews with the business's replies, posting a reply, and applying
a profile edit.

The readers are pure (`review_of`, `snapshot_of`, `account_of`), so the tests
and the sync read Google's JSON one way. Every request is a declared call
(`plan.CALLS`) through `client.Client`; nothing here decides whether a reply
or an edit may go — that is `reputation.services` and `reputation.gates`.
"""

from datetime import datetime

from . import plan
from .client import Client, Error

RATINGS = {"ONE": 1, "TWO": 2, "THREE": 3, "FOUR": 4, "FIVE": 5}
DAYS = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")
MAX_PAGES = 40  # 2,000 reviews: past that a sync reads the newest changes only, and says so


def stamp(value) -> datetime | None:
    """Google's RFC 3339 time (with a `Z`, sometimes nanoseconds) as an aware datetime; None for anything else."""
    text = str(value or "").strip()
    if not text:
        return None
    if "." in text:  # Python reads at most microseconds
        head, _, tail = text.partition(".")
        digits = "".join(c for c in tail if c.isdigit())
        text = f"{head}.{digits[:6]}{tail[len(digits) :]}"
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def account_of(data: dict) -> dict:
    return {
        "name": str(data.get("name") or ""),
        "label": str(data.get("accountName") or data.get("name") or ""),
        "type": str(data.get("type") or ""),
    }


def _address(value) -> str:
    if not isinstance(value, dict):
        return ""
    parts = [*(value.get("addressLines") or []), value.get("locality"), value.get("administrativeArea")]
    line = ", ".join(str(p) for p in parts if p)
    return " ".join(p for p in (line, str(value.get("postalCode") or "")) if p)


def _time(value) -> str:
    value = value if isinstance(value, dict) else {}
    return f"{int(value.get('hours') or 0):02d}:{int(value.get('minutes') or 0):02d}"


def hours_of(value) -> list[str]:
    """Regular hours as lines a person reads, Monday first: `MONDAY 09:00–17:00`."""
    periods = (value or {}).get("periods") if isinstance(value, dict) else None
    rows = []
    for period in periods or []:
        if not isinstance(period, dict):
            continue
        day = str(period.get("openDay") or "")
        rows.append(
            (
                DAYS.index(day) if day in DAYS else 7,
                f"{day} {_time(period.get('openTime'))}–{_time(period.get('closeTime'))}",
            )
        )
    return [line for _, line in sorted(rows)]


def snapshot_of(data: dict) -> dict:
    """A location's public profile, as the platform keeps it on the profile row (`Profile.snapshot`)."""
    categories = data.get("categories") if isinstance(data.get("categories"), dict) else {}
    primary = categories.get("primaryCategory") if isinstance(categories.get("primaryCategory"), dict) else {}
    others = [c.get("displayName", "") for c in categories.get("additionalCategories") or [] if isinstance(c, dict)]
    phones = data.get("phoneNumbers") if isinstance(data.get("phoneNumbers"), dict) else {}
    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    profile = data.get("profile") if isinstance(data.get("profile"), dict) else {}
    return {
        "location": str(data.get("name") or ""),
        "title": str(data.get("title") or ""),
        "address": _address(data.get("storefrontAddress")),
        "website": str(data.get("websiteUri") or ""),
        "phone": str(phones.get("primaryPhone") or ""),
        "additional_phones": [str(p) for p in phones.get("additionalPhones") or []],
        "description": str(profile.get("description") or ""),
        "category": str(primary.get("displayName") or ""),
        "categories": [c for c in others if c],
        "hours": hours_of(data.get("regularHours")),
        "maps_uri": str(metadata.get("mapsUri") or ""),
        "review_uri": str(metadata.get("newReviewUri") or ""),
        "place_id": str(metadata.get("placeId") or ""),
        "pending_edits": bool(metadata.get("hasPendingEdits")),
    }


def review_of(data: dict) -> dict:
    """One review as the platform keeps it. A reviewer Google marks anonymous keeps no name."""
    reviewer = data.get("reviewer") if isinstance(data.get("reviewer"), dict) else {}
    reply = data.get("reviewReply") if isinstance(data.get("reviewReply"), dict) else {}
    anonymous = bool(reviewer.get("isAnonymous"))
    return {
        "google_id": str(data.get("reviewId") or str(data.get("name") or "").rsplit("/", 1)[-1]),
        "rating": RATINGS.get(str(data.get("starRating") or ""), 0),
        "comment": str(data.get("comment") or ""),
        "reviewer": "" if anonymous else str(reviewer.get("displayName") or ""),
        "anonymous": anonymous,
        "created": stamp(data.get("createTime")),
        "updated": stamp(data.get("updateTime")),
        "reply": str(reply.get("comment") or ""),
        "replied": stamp(reply.get("updateTime")),
        "reply_state": str(reply.get("reviewReplyState") or ""),
    }


# ── the calls ───────────────────────────────────────────────────────────────


def accounts(client: Client) -> list[dict]:
    found, token = [], ""
    for _ in range(MAX_PAGES):
        data = client.json("accounts", query=[("pageSize", "20"), *([("pageToken", token)] if token else [])])
        found += [account_of(a) for a in data.get("accounts") or [] if isinstance(a, dict)]
        token = str(data.get("nextPageToken") or "")
        if not token:
            break
    return [a for a in found if plan.ACCOUNT.match(a["name"])]


def locations(client: Client, account: str) -> list[dict]:
    """The account's locations, each as a snapshot with the account it belongs to."""
    found, token = [], ""
    for _ in range(MAX_PAGES):
        query = [("readMask", plan.READ_MASK), ("pageSize", "100"), *([("pageToken", token)] if token else [])]
        data = client.json("locations", path={"account": account}, query=query)
        found += [
            {**snapshot_of(loc), "account": account} for loc in data.get("locations") or [] if isinstance(loc, dict)
        ]
        token = str(data.get("nextPageToken") or "")
        if not token:
            break
    return [loc for loc in found if plan.LOCATION.match(loc["location"])]


def location(client: Client, name: str) -> dict:
    return snapshot_of(client.json("location", path={"location": name}, query=[("readMask", plan.READ_MASK)]))


def reviews(client: Client, account: str, name: str, *, max_pages: int = MAX_PAGES) -> dict:
    """Every review of the location, newest change first: `{"reviews", "average", "total", "complete"}` —
    `complete` is false when there were more pages than a sync reads. Each review once: Google pages by update time,
    so a review that arrives or changes while the pages are read can push another onto the next page as well."""
    found, token, data = [], "", {}
    for _ in range(max_pages):
        query = [("pageSize", str(plan.REVIEWS_PAGE)), ("orderBy", "updateTime desc")]
        data = client.json(
            "reviews",
            path={"account": account, "location": name},
            query=query + ([("pageToken", token)] if token else []),
        )
        found += [review_of(r) for r in data.get("reviews") or [] if isinstance(r, dict)]
        token = str(data.get("nextPageToken") or "")
        if not token:
            break
    once = {}
    for r in found:
        if plan.REVIEW_ID.match(r["google_id"]):
            once.setdefault(r["google_id"], r)
    rows = list(once.values())
    average = data.get("averageRating")
    return {
        "reviews": rows,
        "average": float(average) if isinstance(average, int | float) else None,
        "total": int(data.get("totalReviewCount") or len(rows)),
        "complete": not token,
    }


def reply(client: Client, account: str, name: str, review_id: str, text: str) -> dict:
    """Post (or replace) the business's reply; what Google kept: `{"reply", "replied", "reply_state"}`."""
    if not str(text or "").strip():
        raise Error("a reply needs words")
    if plan.reply_bytes(text) > plan.REPLY_MAX_BYTES:
        raise Error(f"a reply is at most {plan.REPLY_MAX_BYTES} bytes")
    data = client.json(
        "reply", path={"account": account, "location": name, "review": review_id}, json={"comment": text}
    )
    return {
        "reply": str(data.get("comment") or text),
        "replied": stamp(data.get("updateTime")),
        "reply_state": str(data.get("reviewReplyState") or ""),
    }


def update_payload(changes: dict, snapshot: dict) -> tuple[str, dict]:
    """The update mask and body for a profile edit: each changed field's top-level location field, whole (a phone
    change keeps the additional numbers the snapshot read)."""
    body, mask = {}, []
    for key, value in changes.items():
        if key not in plan.EDITABLE:
            raise Error(f"{key} is not a field the platform edits")
        mask.append(plan.EDITABLE[key])
        if key == "description":
            body["profile"] = {"description": value}
        elif key == "website":
            body["websiteUri"] = value
        else:
            body["phoneNumbers"] = {
                "primaryPhone": value,
                "additionalPhones": list(snapshot.get("additional_phones") or []),
            }
    return ",".join(sorted(mask)), body


def update(client: Client, name: str, changes: dict, snapshot: dict) -> dict:
    mask, body = update_payload(changes, snapshot)
    return snapshot_of(client.json("location_update", path={"location": name}, query=[("updateMask", mask)], json=body))
