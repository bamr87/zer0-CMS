"""A stand-in for Google Business Profile: the OAuth consent screen and token
endpoint, the Account Management, Business Information and v4 review calls the
platform declares (`reputation/google/plan.py`), and a public page that shows
the business as customers would see it — with a form a simulated customer
posts a review through.

It exists so the reputation app can be demonstrated and tested end to end with
no Google account, no approved Cloud project and nothing sent to Google: the
platform's own client reaches it when `ZER0_GBP_SIMULATOR` names it
(`google/client.py` keeps every call's declared host and path and only changes
where it is sent). The pages say on every screen that it is a simulation; it
copies no Google branding.

Standard library only, so it runs wherever Python does (`python -m
reputation.simulator`). State lives in memory, or in a JSON file with
`--data`. A control API under `/_sim/` (JSON, CORS-open, for a harness on this
machine) resets the scenario, adds reviews as customers would, and returns the
state and the log of every API call the platform made.

Its checks are the ones that matter to a client: a code is single-use, short-
lived and tied to its PKCE challenge, its redirect URI and its client; a call
without a live access token is a 401, so renewal is exercised; a review id that
does not exist is a 404, in Google's error shape.
"""

import base64
import hashlib
import html
import json
import re
import secrets
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

DEMO = Path(__file__).with_name("demo.json")
SCENARIO_NAME = re.compile(r"[a-z][a-z0-9-]{0,40}")
ACCESS_TTL = 3600
CODE_TTL = 600
PAGE_SIZE_MAX = 50
STARS = {1: "ONE", 2: "TWO", 3: "THREE", 4: "FOUR", 5: "FIVE"}


def review_id(spec: dict) -> str:
    """A review posted without an id gets one from its words, so a demo that posts the same review replays the same
    recording (verify/demos/reputation/)."""
    words = f"{spec.get('reviewer', '')}\n{spec.get('rating', '')}\n{spec.get('comment', '')}"
    return "sim-" + hashlib.sha256(words.encode()).hexdigest()[:12]


def scenario_file(name: str) -> Path:
    """The dataset a scenario name stands for: `demo` is `demo.json`, the fictional plumbing company; any other name is
    `<name>.json` beside it (`restaurant.json`, a fictional restaurant). Only a plain lowercase name is accepted, so a
    name can never reach outside this folder."""
    if not SCENARIO_NAME.fullmatch(name or ""):
        raise ValueError(f"a scenario is a lowercase name, not {name!r}")
    path = DEMO.with_name(f"{name}.json")
    if not path.is_file():
        raise ValueError(f"no scenario {name!r}: expected {path.name} beside demo.json")
    return path


def stamp(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def now() -> datetime:
    return datetime.now(UTC)


class State:
    """The simulated business, its reviews and the grants it handed out, under one lock."""

    def __init__(self, path: Path | None = None, scenario: str = "demo"):
        self.path, self.lock = path, threading.RLock()
        self.data = json.loads(path.read_text()) if path and path.is_file() else {}
        if not self.data:
            self.reset(scenario)

    # ── persistence ────────────────────────────────────────────────────────
    def save(self):
        if self.path:
            self.path.write_text(json.dumps(self.data, indent=1, ensure_ascii=False))

    def reset(self, scenario="demo", dataset: dict | None = None):
        source = dataset or json.loads(scenario_file(scenario).read_text())
        at = now()
        with self.lock:
            self.data = {
                "scenario": scenario,
                "business": source["business"],
                "guidance": source.get("guidance", ""),
                "arrivals": source.get("arrivals", []),
                "walk_in": source.get("walk_in"),
                "reviews": [self._review(r, at) for r in source.get("backlog", [])],
                "codes": {},
                "access": {},
                "refresh": [],
                "log": [],
            }
            self.save()

    @staticmethod
    def _review(spec: dict, at: datetime) -> dict:
        written = at - timedelta(days=float(spec.get("days_ago", 0)))
        reply = spec.get("reply")
        return {
            "reviewId": spec.get("id") or review_id(spec),
            "rating": int(spec["rating"]),
            "comment": spec.get("comment", ""),
            "reviewer": spec.get("reviewer", ""),
            "anonymous": bool(spec.get("anonymous")),
            "createTime": stamp(written),
            "updateTime": stamp(written),
            "reply": (
                {"comment": reply["comment"], "updateTime": stamp(at - timedelta(days=float(reply.get("days_ago", 0))))}
                if reply
                else None
            ),
        }

    def add_review(self, spec: dict) -> dict:
        rating = int(spec.get("rating") or 0)
        if rating not in STARS:
            raise ValueError("a rating is 1 to 5 stars")
        with self.lock:
            review = self._review({**spec, "days_ago": 0}, now())
            if any(r["reviewId"] == review["reviewId"] for r in self.data["reviews"]):
                raise ValueError(f"review {review['reviewId']} exists")
            self.data["reviews"].append(review)
            self.save()
            return review

    def note(self, method: str, path: str, status: int):
        with self.lock:
            self.data["log"].append({"at": stamp(now()), "method": method, "path": path, "status": status})
            self.data["log"] = self.data["log"][-500:]
            self.save()

    # ── what Google's JSON looks like ──────────────────────────────────────
    def location_json(self, base: str = "") -> dict:
        b = self.data["business"]
        return {
            "name": b["location"],
            "title": b["title"],
            "storefrontAddress": b["address"],
            "websiteUri": b["website"],
            "phoneNumbers": {"primaryPhone": b["phone"], "additionalPhones": b.get("additional_phones", [])},
            "regularHours": {
                "periods": [
                    {
                        "openDay": day,
                        "openTime": {"hours": oh, "minutes": om},
                        "closeDay": day,
                        "closeTime": {"hours": ch, "minutes": cm},
                    }
                    for day, oh, om, ch, cm in b.get("hours", [])
                ]
            },
            "profile": {"description": b["description"]},
            "categories": {
                "primaryCategory": {"name": "categories/sim", "displayName": b["category"]},
                "additionalCategories": [{"displayName": c} for c in b.get("categories", [])],
            },
            "metadata": {
                "mapsUri": f"{base}/",
                "newReviewUri": f"{base}/#write",
                "placeId": b["place_id"],
            },
        }

    def review_json(self, r: dict) -> dict:
        b = self.data["business"]
        out = {
            "name": f"{b['account']}/{b['location']}/reviews/{r['reviewId']}",
            "reviewId": r["reviewId"],
            "reviewer": {"displayName": "" if r["anonymous"] else r["reviewer"], "isAnonymous": r["anonymous"]},
            "starRating": STARS[r["rating"]],
            "comment": r["comment"],
            "createTime": r["createTime"],
            "updateTime": r["updateTime"],
        }
        if r["reply"]:
            out["reviewReply"] = {**r["reply"], "reviewReplyState": "APPROVED"}
        return out

    def average(self) -> float | None:
        ratings = [r["rating"] for r in self.data["reviews"]]
        return round(sum(ratings) / len(ratings), 2) if ratings else None


# ── the request handler ────────────────────────────────────────────────────

GOOGLE_ERROR = {401: "UNAUTHENTICATED", 403: "PERMISSION_DENIED", 404: "NOT_FOUND", 400: "INVALID_ARGUMENT"}


def make_handler(state: State, *, quiet: bool = True):
    class Handler(BaseHTTPRequestHandler):
        server_version = "gbp-simulator/1"

        def log_message(self, fmt, *args):  # noqa: D401 — the stdlib's hook; quiet unless asked
            if not quiet:
                super().log_message(fmt, *args)

        # ── plumbing ───────────────────────────────────────────────────────
        def _send(self, status: int, body: bytes, kind: str, headers=None):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def json(self, status: int, data, *, cors=False):
            headers = {"Access-Control-Allow-Origin": "*"} if cors else {}
            self._send(
                status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8", headers
            )

        def page(self, status: int, markup: str):
            self._send(status, markup.encode(), "text/html; charset=utf-8")

        def redirect(self, location: str):
            self._send(302, b"", "text/plain", {"Location": location})

        def error(self, status: int, message: str):
            self.json(
                status, {"error": {"code": status, "message": message, "status": GOOGLE_ERROR.get(status, "UNKNOWN")}}
            )

        def body(self) -> bytes:
            return self.rfile.read(int(self.headers.get("Content-Length") or 0))

        def form(self) -> dict:
            return {k: v[0] for k, v in parse_qs(self.body().decode()).items()}

        def base(self) -> str:
            return f"http://{self.headers.get('Host') or 'localhost'}"

        def authorized(self) -> bool:
            token = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
            expires = state.data["access"].get(token)
            return bool(expires) and datetime.fromisoformat(expires) > now()

        def do_OPTIONS(self):  # the control API's CORS preflight
            self._send(
                204,
                b"",
                "text/plain",
                {
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "GET, POST",
                    "Access-Control-Allow-Headers": "Content-Type",
                },
            )

        def do_GET(self):
            self.route("GET")

        def do_POST(self):
            self.route("POST")

        def do_PUT(self):
            self.route("PUT")

        def do_PATCH(self):
            self.route("PATCH")

        def do_DELETE(self):
            self.route("DELETE")

        def route(self, method: str):
            parts = urlsplit(self.path)
            path, query = parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}
            for verb, pattern, fn in self.routes:
                match = re.fullmatch(pattern, path)
                if verb == method and match:
                    api = ".googleapis.com/" in path
                    try:
                        fn(self, query, *match.groups())
                    finally:
                        if api:
                            state.note(method, path, getattr(self, "_status", 200))
                    return
            self.error(404, f"no route for {method} {path}")

        def send_response(self, code, message=None):
            self._status = code
            super().send_response(code, message)

    # ── OAuth ──────────────────────────────────────────────────────────────
    def consent(h, q):
        missing = [k for k in ("client_id", "redirect_uri", "state", "code_challenge") if not q.get(k)]
        if missing or q.get("code_challenge_method") != "S256":
            return h.page(
                400, shell("Sign-in request refused", f"<p>Missing: {html.escape(', '.join(missing) or 'S256')}</p>")
            )
        b = state.data["business"]
        allow = "/accounts.google.com/o/oauth2/v2/approve?" + urlencode({**q, "decision": "allow"})
        deny = "/accounts.google.com/o/oauth2/v2/approve?" + urlencode({**q, "decision": "deny"})
        h.page(
            200,
            shell(
                "Sign in to continue",
                f"""
<section class="consent">
  <p class="who">Signed in as <b>owner@{html.escape(b["website"].split("//")[-1])}</b></p>
  <h2>zer0-CMS wants to manage your Business Profile</h2>
  <p>It will be able to read <b>{html.escape(b["title"])}</b>'s public profile and reviews, post replies to reviews, and change the profile's description, website and phone.</p>
  <ul><li>Scope: <code>{html.escape(q.get("scope", ""))}</code></li>
      <li>Returns to: <code>{html.escape(q["redirect_uri"])}</code></li></ul>
  <div class="actions"><a class="btn ghost" href="{html.escape(deny)}">Cancel</a>
  <a class="btn" href="{html.escape(allow)}">Allow</a></div>
</section>""",
            ),
        )

    def approve(h, q):
        target = q.get("redirect_uri", "")
        if q.get("decision") != "allow":
            return h.redirect(f"{target}?{urlencode({'error': 'access_denied', 'state': q.get('state', '')})}")
        code = "4/sim-" + secrets.token_urlsafe(24)
        with state.lock:
            state.data["codes"][code] = {
                "client_id": q["client_id"],
                "redirect_uri": target,
                "challenge": q["code_challenge"],
                "expires": (now() + timedelta(seconds=CODE_TTL)).isoformat(),
            }
            state.save()
        h.redirect(f"{target}?{urlencode({'code': code, 'state': q['state'], 'scope': q.get('scope', '')})}")

    def token(h, q):
        f = h.form()
        with state.lock:
            if f.get("grant_type") == "authorization_code":
                grant = state.data["codes"].pop(f.get("code", ""), None)
                state.save()
                verifier = f.get("code_verifier", "")
                challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
                if (
                    grant is None
                    or datetime.fromisoformat(grant["expires"]) < now()
                    or grant["redirect_uri"] != f.get("redirect_uri")
                    or grant["client_id"] != f.get("client_id")
                    or grant["challenge"] != challenge
                ):
                    return h.json(400, {"error": "invalid_grant", "error_description": "Bad Request"})
                refresh = "1//sim-" + secrets.token_urlsafe(24)
                state.data["refresh"].append(refresh)
            elif f.get("grant_type") == "refresh_token":
                refresh = f.get("refresh_token", "")
                if refresh not in state.data["refresh"]:
                    return h.json(
                        400, {"error": "invalid_grant", "error_description": "Token has been expired or revoked."}
                    )
            else:
                return h.json(400, {"error": "unsupported_grant_type"})
            access = "ya29.sim-" + secrets.token_urlsafe(24)
            state.data["access"][access] = (now() + timedelta(seconds=ACCESS_TTL)).isoformat()
            state.save()
        answer = {
            "access_token": access,
            "expires_in": ACCESS_TTL - 1,
            "token_type": "Bearer",
            "scope": "https://www.googleapis.com/auth/business.manage",
        }
        if f.get("grant_type") == "authorization_code":
            answer["refresh_token"] = refresh
        h.json(200, answer)

    def revoke(h, q):
        tok = h.form().get("token", "")
        with state.lock:
            state.data["refresh"] = [r for r in state.data["refresh"] if r != tok]
            state.data["access"].pop(tok, None)
            state.save()
        h.json(200, {})

    # ── the APIs ───────────────────────────────────────────────────────────
    def guarded(fn):
        def run(h, q, *args):
            if not h.authorized():
                return h.error(401, "Request had invalid authentication credentials.")
            return fn(h, q, *args)

        return run

    @guarded
    def accounts(h, q):
        b = state.data["business"]
        h.json(200, {"accounts": [{"name": b["account"], "accountName": b["account_name"], "type": "PERSONAL"}]})

    @guarded
    def locations(h, q, account):
        b = state.data["business"]
        h.json(200, {"locations": [state.location_json(h.base())] if account == b["account"] else []})

    @guarded
    def location(h, q, name):
        if name != state.data["business"]["location"]:
            return h.error(404, "Requested entity was not found.")
        h.json(200, state.location_json(h.base()))

    @guarded
    def location_update(h, q, name):
        if name != state.data["business"]["location"]:
            return h.error(404, "Requested entity was not found.")
        body = json.loads(h.body() or b"{}")
        mask = [m for m in q.get("updateMask", "").split(",") if m]
        if not mask:
            return h.error(400, "updateMask is required")
        with state.lock:
            b = state.data["business"]
            for field in mask:
                if field == "profile":
                    b["description"] = (body.get("profile") or {}).get("description", "")
                elif field == "websiteUri":
                    b["website"] = body.get("websiteUri", "")
                elif field == "phoneNumbers":
                    phones = body.get("phoneNumbers") or {}
                    b["phone"], b["additional_phones"] = (
                        phones.get("primaryPhone", ""),
                        phones.get("additionalPhones", []),
                    )
                else:
                    return h.error(400, f"{field} cannot be updated here")
            state.save()
        h.json(200, state.location_json(h.base()))

    @guarded
    def reviews(h, q, account, name):
        b = state.data["business"]
        if (account, name) != (b["account"], b["location"]):
            return h.error(404, "Requested entity was not found.")
        rows = sorted(state.data["reviews"], key=lambda r: r["updateTime"], reverse=True)
        size = max(1, min(int(q.get("pageSize") or PAGE_SIZE_MAX), PAGE_SIZE_MAX))
        start = int(q.get("pageToken") or 0)
        page = rows[start : start + size]
        answer = {
            "reviews": [state.review_json(r) for r in page],
            "averageRating": state.average(),
            "totalReviewCount": len(rows),
        }
        if start + size < len(rows):
            answer["nextPageToken"] = str(start + size)
        h.json(200, answer)

    def _review(account, name, rid):
        b = state.data["business"]
        if (account, name) != (b["account"], b["location"]):
            return None
        return next((r for r in state.data["reviews"] if r["reviewId"] == rid), None)

    @guarded
    def reply_put(h, q, account, name, rid):
        review = _review(account, name, rid)
        if review is None:
            return h.error(404, "Requested entity was not found.")
        comment = (json.loads(h.body() or b"{}").get("comment") or "").strip()
        if not comment or len(comment.encode()) > 4096:
            return h.error(400, "A reply is 1 to 4096 bytes.")
        with state.lock:
            review["reply"] = {"comment": comment, "updateTime": stamp(now())}
            state.save()
        h.json(200, {**review["reply"], "reviewReplyState": "APPROVED"})

    @guarded
    def reply_delete(h, q, account, name, rid):
        review = _review(account, name, rid)
        if review is None:
            return h.error(404, "Requested entity was not found.")
        with state.lock:
            review["reply"] = None
            state.save()
        h.json(200, {})

    # ── the public page, the customer's form, the call log ─────────────────
    def public(h, q):
        h.page(200, profile_page(state, posted=q.get("posted", "")))

    def post_review(h, q):
        f = h.form()
        try:
            review = state.add_review(
                {
                    "rating": f.get("rating"),
                    "reviewer": f.get("name", "").strip()[:60],
                    "comment": f.get("comment", "").strip()[:4000],
                }
            )
        except ValueError as e:
            return h.page(
                400, shell("Review not posted", f"<p>{html.escape(str(e))}</p><p><a href='/#write'>Back</a></p>")
            )
        h.redirect(f"/?posted={review['reviewId']}#review-{review['reviewId']}")

    def call_log(h, q):
        h.page(200, log_page(state))

    # ── the control API for a harness ──────────────────────────────────────
    def sim_reset(h, q):
        body = json.loads(h.body() or b"{}")
        try:
            state.reset(body.get("scenario", "demo"), body.get("dataset"))
        except ValueError as e:
            return h.json(400, {"error": str(e)}, cors=True)
        h.json(200, {"scenario": state.data["scenario"], "reviews": len(state.data["reviews"])}, cors=True)

    def sim_reviews(h, q):
        body = json.loads(h.body() or b"{}")
        specs = body.get("reviews")
        if specs == "arrivals":
            specs = state.data.get("arrivals", [])
        try:
            added = [state.add_review(s)["reviewId"] for s in specs or []]
        except ValueError as e:
            return h.json(400, {"error": str(e)}, cors=True)
        h.json(200, {"added": added}, cors=True)

    def sim_state(h, q):
        d = state.data
        h.json(
            200,
            {
                "business": d["business"],
                "guidance": d["guidance"],
                "reviews": d["reviews"],
                "average": state.average(),
                "walk_in": d.get("walk_in"),
                "log": d["log"],
            },
            cors=True,
        )

    Handler.routes = [
        ("GET", r"/accounts\.google\.com/o/oauth2/v2/auth", consent),
        ("GET", r"/accounts\.google\.com/o/oauth2/v2/approve", approve),
        ("POST", r"/oauth2\.googleapis\.com/token", token),
        ("POST", r"/oauth2\.googleapis\.com/revoke", revoke),
        ("GET", r"/mybusinessaccountmanagement\.googleapis\.com/v1/accounts", accounts),
        ("GET", r"/mybusinessbusinessinformation\.googleapis\.com/v1/(accounts/\d+)/locations", locations),
        ("GET", r"/mybusinessbusinessinformation\.googleapis\.com/v1/(locations/\d+)", location),
        ("PATCH", r"/mybusinessbusinessinformation\.googleapis\.com/v1/(locations/\d+)", location_update),
        ("GET", r"/mybusiness\.googleapis\.com/v4/(accounts/\d+)/(locations/\d+)/reviews", reviews),
        (
            "PUT",
            r"/mybusiness\.googleapis\.com/v4/(accounts/\d+)/(locations/\d+)/reviews/([A-Za-z0-9_-]+)/reply",
            reply_put,
        ),
        (
            "DELETE",
            r"/mybusiness\.googleapis\.com/v4/(accounts/\d+)/(locations/\d+)/reviews/([A-Za-z0-9_-]+)/reply",
            reply_delete,
        ),
        ("GET", r"/", public),
        ("POST", r"/review", post_review),
        ("GET", r"/calls", call_log),
        ("POST", r"/_sim/reset", sim_reset),
        ("POST", r"/_sim/reviews", sim_reviews),
        ("GET", r"/_sim/state", sim_state),
    ]
    return Handler


# ── pages ──────────────────────────────────────────────────────────────────

CSS = """
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;background:#f4f5f7;color:#1d2330}
.banner{background:#2b2f3a;color:#f4f5f7;padding:8px 16px;font-size:13px;text-align:center}
.banner b{color:#ffd479}
main{max-width:860px;margin:24px auto;padding:0 16px}
.card{background:#fff;border:1px solid #dde1e8;border-radius:10px;padding:20px 24px;margin-bottom:16px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:18px;margin:0 0 12px}
.muted{color:#5b6475}.stars{color:#e0a100;letter-spacing:1px}
.facts{display:grid;grid-template-columns:110px 1fr;gap:4px 12px;margin-top:12px;font-size:14px}
.review{border-top:1px solid #eef0f4;padding:14px 0}.review:first-of-type{border-top:0}
.who{font-weight:600}.reply{margin:10px 0 0 18px;padding:10px 14px;background:#f1f6ff;border-left:3px solid #4a7bd0;border-radius:4px}
.reply .label{font-size:12px;font-weight:600;color:#2f5aa8;text-transform:uppercase;letter-spacing:.04em}
.new{outline:3px solid #ffd479;border-radius:6px;padding:14px}
form label{display:block;font-weight:600;margin:10px 0 4px}form input,form textarea,form select{width:100%;padding:8px;border:1px solid #c8cdd7;border-radius:6px;font:inherit}
.btn{display:inline-block;background:#2f5aa8;color:#fff;border:0;border-radius:6px;padding:9px 18px;font:inherit;font-weight:600;text-decoration:none;cursor:pointer}
.btn.ghost{background:#fff;color:#2f5aa8;border:1px solid #2f5aa8}.actions{display:flex;gap:10px;justify-content:flex-end;margin-top:18px}
.consent{max-width:520px;margin:40px auto}table{width:100%;border-collapse:collapse;font-size:13px}td,th{text-align:left;padding:6px 8px;border-bottom:1px solid #eef0f4}
code{background:#f1f2f5;padding:1px 4px;border-radius:3px;font-size:12px}
"""


def shell(title: str, inner: str) -> str:
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} — simulated Business Profile</title><style>{CSS}</style></head><body>
<div class="banner"><b>Simulation.</b> A local stand-in for Google Business Profile, for demos and tests of zer0-CMS. Nothing here is Google, and nothing is sent to Google. The business and its reviews are fictional.</div>
<main>{inner}</main></body></html>"""


def stars(n: int) -> str:
    return f'<span class="stars" aria-label="{n} of 5 stars">{"★" * n}{"☆" * (5 - n)}</span>'


def ago(iso: str) -> str:
    days = (now() - datetime.fromisoformat(iso.replace("Z", "+00:00"))).days
    return (
        "today"
        if days < 1
        else "yesterday"
        if days < 2
        else f"{days} days ago"
        if days < 60
        else f"{days // 30} months ago"
    )


def profile_page(state: State, *, posted: str = "") -> str:
    b, rows = state.data["business"], sorted(state.data["reviews"], key=lambda r: r["createTime"], reverse=True)
    average = state.average()
    hours = "; ".join(
        f"{d.title()[:3]} {oh:02d}:{om:02d}–{ch:02d}:{cm:02d}" for d, oh, om, ch, cm in b.get("hours", [])
    )
    address = ", ".join(
        [
            *b["address"].get("addressLines", []),
            b["address"].get("locality", ""),
            b["address"].get("administrativeArea", ""),
        ]
    )
    items = []
    for r in rows:
        reply = (
            f'<div class="reply"><div class="label">Response from the owner · {ago(r["reply"]["updateTime"])}</div>'
            f"<div>{html.escape(r['reply']['comment'])}</div></div>"
            if r["reply"]
            else ""
        )
        who = "A customer" if r["anonymous"] else html.escape(r["reviewer"] or "A customer")
        text = html.escape(r["comment"]) if r["comment"] else '<span class="muted">(a rating with no text)</span>'
        items.append(
            f'<div class="review{" new" if r["reviewId"] == posted else ""}" id="review-{html.escape(r["reviewId"])}">'
            f'<div class="who">{who}</div><div>{stars(r["rating"])} <span class="muted">· {ago(r["createTime"])}</span></div>'
            f"<p>{text}</p>{reply}</div>"
        )
    return shell(
        b["title"],
        f"""
<section class="card">
  <h1>{html.escape(b["title"])}</h1>
  <div>{stars(round(average or 0))} <b>{average if average is not None else "—"}</b> <span class="muted">· {len(rows)} reviews · {html.escape(b["category"])}</span></div>
  <p>{html.escape(b["description"])}</p>
  <div class="facts"><span class="muted">Address</span><span>{html.escape(address)}</span>
  <span class="muted">Phone</span><span>{html.escape(b["phone"])}</span>
  <span class="muted">Website</span><span>{html.escape(b["website"])}</span>
  <span class="muted">Hours</span><span>{html.escape(hours)}</span></div>
</section>
<section class="card"><h2>Reviews</h2>{"".join(items) or '<p class="muted">No reviews yet.</p>'}</section>
<section class="card" id="write"><h2>Write a review</h2>
<form method="post" action="/review">
  <label for="name">Your name</label><input id="name" name="name" autocomplete="off" required>
  <label for="rating">Rating</label><select id="rating" name="rating">{"".join(f'<option value="{n}">{n} stars</option>' for n in (5, 4, 3, 2, 1))}</select>
  <label for="comment">Your review</label><textarea id="comment" name="comment" rows="4"></textarea>
  <div class="actions"><button class="btn" type="submit">Post review</button></div>
</form></section>
<p class="muted" style="text-align:center"><a href="/calls">Every API call the platform made</a></p>""",
    )


def log_page(state: State) -> str:
    rows = "".join(
        f"<tr><td>{html.escape(e['at'][11:19])}</td><td><code>{html.escape(e['method'])}</code></td>"
        f"<td><code>{html.escape(e['path'])}</code></td><td>{e['status']}</td></tr>"
        for e in reversed(state.data["log"])
    )
    return shell(
        "API calls",
        f"""<section class="card"><h2>Every call the platform made</h2>
<p class="muted">Newest first. Only the calls zer0-CMS declares in <code>reputation/google/plan.py</code> are answered here.</p>
<table><thead><tr><th>Time (UTC)</th><th>Verb</th><th>Path</th><th>Status</th></tr></thead><tbody>{rows or "<tr><td colspan=4>None yet.</td></tr>"}</tbody></table>
<p><a href="/">Back to the profile</a></p></section>""",
    )


def serve(
    host: str = "127.0.0.1", port: int = 8765, data: Path | None = None, *, quiet: bool = True, scenario: str = "demo"
) -> ThreadingHTTPServer:
    """A running server (call `serve_forever()` on it, or run it in a thread for a test)."""
    state = State(data, scenario)
    server = ThreadingHTTPServer((host, port), make_handler(state, quiet=quiet))
    server.state = state
    return server
