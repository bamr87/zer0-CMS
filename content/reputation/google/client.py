"""The one gateway to Google Business Profile, its OAuth 2.0 flow, and a
profile's token at work.

`Client.request` takes a call id from `plan`, never a URL: it refuses a call the
plan does not declare, fills the declared path from validated resource names,
authorizes it with the profile's bearer token (or, at the token endpoint, the
platform's own client id and secret in the form, as Google documents), sends
it with httpx and maps a non-2xx answer to `HTTPError`. Only https to the four
declared hosts leaves here (`send`).

Retries follow what each call can do twice. A read is retried on 429, 5xx and
a dropped connection, honouring `retry-after`. Both writes are idempotent — a
reply PUT replaces the business's reply, a profile PATCH sets the values it
names — so they are retried the same way: a second attempt can only write the
same thing again. The token calls go once (a code is single-use), except on a
429, which Google sends before acting. An error's message is built from
Google's error body, never from the request, and every credential the client
holds is scrubbed out of it.

`OAuth` is Google's authorization code flow with PKCE (S256) for a web server:
`access_type=offline` and `prompt=consent` so Google returns a refresh token,
one scope (`plan.SCOPE`). An access token lasts an hour; Google's refresh token
lasts until its owner revokes it — or seven days, while the Cloud project's
consent screen is in "Testing" — and a refresh does not spend it, so two
workers that renew at once both get a working token. `Session` renews before
the token lapses, or once on a 401, and hands each new access token to `keep`.
"""

import json as jsonlib
import re
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urlencode, urlsplit

import httpx
from django.core.exceptions import ImproperlyConfigured

from distribution.linkedin.client import Response
from distribution.linkedin.oauth import STATE_TTL, Token, challenge, new_state, new_verifier, state_matches

from . import plan

RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 4
TIMEOUT = httpx.Timeout(30.0, connect=10.0)
EARLY = timedelta(minutes=2)  # renew this long before Google says the token lapses
NAMES = {"account": plan.ACCOUNT, "location": plan.LOCATION, "review": plan.REVIEW_ID}

__all__ = [
    "STATE_TTL",
    "Client",
    "Error",
    "HTTPError",
    "NetworkError",
    "OAuth",
    "Refused",
    "Session",
    "Token",
    "UserToken",
    "challenge",
    "new_state",
    "new_verifier",
    "send",
    "simulator",
    "state_matches",
]


class Error(Exception):
    """Anything the Google client cannot do; the message is safe to show a person."""


class Refused(Error):
    """A request the declared plan does not contain, a resource name that is not one, or no credential to send it
    with. Raised before any socket opens."""


class NetworkError(Error):
    """The socket could not be opened, or the peer went away."""


class HTTPError(Error):
    """A non-2xx answer from Google, after the retries a call is allowed."""

    def __init__(self, status: int, message: str, *, code=None, body=None):
        self.status, self.message, self.code, self.body = status, message, code, body
        super().__init__(f"HTTP {status}: {message}" + (f" ({code})" if code else ""))

    @property
    def unauthorized(self) -> bool:
        return self.status == 401


LOOPBACK = ("localhost", "127.0.0.1", "::1")
# A service on this machine's network, as compose names one: one DNS label that starts with a letter. Never an
# address, which could be anywhere — an IPv6 literal (`[2001:db8::1]`), or an IPv4 one as an integer (`134744072`).
SERVICE = re.compile(r"[a-z][a-z0-9_-]{0,62}")


def simulator() -> str:
    """The simulated Business Profile's base URL (`ZER0_GBP_SIMULATOR`, reputation/simulator/), or "" for Google.
    Only this machine or a service on its network (`SERVICE`): a profile's tokens are never sent anywhere public but
    Google."""
    try:
        from django.conf import settings

        base = str(getattr(settings, "GOOGLE_BUSINESS_SIMULATOR", "") or "")
    except ImproperlyConfigured:  # the client used outside the platform, with no settings: Google itself
        return ""
    if not base:
        return ""
    parts = urlsplit(base)
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or not host or not (host in LOOPBACK or SERVICE.fullmatch(host)):
        raise Refused(f"ZER0_GBP_SIMULATOR must be this machine or a service on its network, not {host or base!r}")
    return base.rstrip("/")


def send(verb: str, url: str, headers: dict, body) -> Response:
    """One HTTPS request to a declared host; `Client` owns authorization, retries and error mapping. With a simulator
    configured the same declared host and path go to it instead (`{simulator}/{host}{path}`)."""
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in plan.HOSTS:
        raise Refused(f"only https to Google Business Profile's hosts is allowed: {parts.scheme}://{parts.hostname}")
    if base := simulator():
        url = f"{base}/{parts.hostname}{parts.path}" + (f"?{parts.query}" if parts.query else "")
    try:
        with httpx.Client(timeout=TIMEOUT) as http:
            answer = http.request(verb, url, headers=headers, content=body)
    except httpx.TransportError as e:
        raise NetworkError(f"{parts.hostname}: {type(e).__name__}") from e
    return Response(answer.status_code, {k.lower(): v for k, v in answer.headers.items()}, answer.content)


class Client:
    """`bearer` is a profile's access token; `app` is the platform's (client id, client secret) for the token
    endpoint. `secrets` are more strings to scrub out of an error."""

    def __init__(self, *, bearer: str = "", app=None, secrets=(), sleeper=time.sleep, transport=send):
        self.bearer, self.app = str(bearer or ""), app
        self.sleeper, self.transport = sleeper, transport
        held = (self.bearer, *(app or ()), *secrets)
        self.secrets = [s for s in held if s and len(s) >= 8]

    def request(self, call_id, *, path=None, query=(), json=None, form=None) -> Response:
        call = plan.fetch(call_id)
        target = self._url(call, path or {}, query)
        headers = {"Accept": "application/json"}
        body = None
        if call.grant:
            if not (self.app and all(self.app)):
                raise Refused("no Google OAuth client (GOOGLE_BUSINESS_CLIENT_ID and GOOGLE_BUSINESS_CLIENT_SECRET)")
            fields = {**(form or {}), "client_id": self.app[0], "client_secret": self.app[1]}
            body = urlencode(list(fields.items())).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            if not self.bearer:
                raise Refused("no Google access token: connect the profile")
            headers["Authorization"] = f"Bearer {self.bearer}"
            if json is not None:
                body = jsonlib.dumps(json, separators=(",", ":"), ensure_ascii=False).encode()
                headers["Content-Type"] = "application/json"
        return self._send(call, target, headers, body)

    def json(self, call_id, **options) -> dict:
        data = self.request(call_id, **options).json()
        return data if isinstance(data, dict) else {}

    def _send(self, call, target, headers, body) -> Response:
        attempt = 0
        while True:
            attempt += 1
            try:
                response = self.transport(call.verb, target, headers, body)
            except NetworkError as e:
                if call.grant or attempt >= MAX_ATTEMPTS:
                    raise HTTPError(0, self.scrub(str(e))) from e
                self.sleeper(self._backoff(attempt, None))
                continue
            if response.success:
                return response
            retry = response.status == 429 if call.grant else response.status in RETRY_STATUSES
            if not retry or attempt >= MAX_ATTEMPTS:
                raise self._error(response)
            self.sleeper(self._backoff(attempt, response))

    @staticmethod
    def _backoff(attempt, response) -> int:
        after = response.header("retry-after") if response is not None else ""
        if after.isdigit():
            return min(int(after), 60)
        return min(2**attempt, 30)

    @staticmethod
    def _url(call, params, query) -> str:
        def fill(match):
            name = match.group(1)
            value = str(params.get(name) or "")
            if name not in NAMES or not NAMES[name].match(value):
                raise Refused(f"{call.id} needs a {name} resource name, got {value!r}")
            return value

        path = re.sub(r"\{(\w+)\}", fill, call.path)
        if plan.forbidden_path(path):
            raise Refused(f"{call.id} resolves to a forbidden path: {path}")
        qs = urlencode(list(query))
        return f"https://{call.host}{path}{'?' + qs if qs else ''}"

    def _error(self, response) -> HTTPError:
        data = response.json()
        data = data if isinstance(data, dict) else {}
        error = data.get("error")
        if isinstance(error, dict):  # the APIs' own envelope: {"error": {"code", "message", "status"}}
            message, code = error.get("message"), error.get("status")
        else:  # the token endpoint's (RFC 6749 § 5.2): {"error": "invalid_grant", "error_description": …}
            message, code = data.get("error_description") or error, error
        message = message or response.body.decode("utf-8", errors="replace").strip()[:300] or "request failed"
        return HTTPError(response.status, self.scrub(str(message)), code=code, body=data)

    def scrub(self, text: str) -> str:
        for secret in self.secrets:
            text = text.replace(secret, "[redacted]")
        return text


class OAuth:
    """Google's consent screen and token endpoint, as the platform's own OAuth client."""

    def __init__(self, client_id: str, client_secret: str, *, transport=send, sleeper=time.sleep):
        self.client_id, self.client_secret = str(client_id or ""), str(client_secret or "")
        if not self.client_id or not self.client_secret:
            raise ValueError("GOOGLE_BUSINESS_CLIENT_ID and GOOGLE_BUSINESS_CLIENT_SECRET are both required")
        self.client = Client(app=(self.client_id, self.client_secret), transport=transport, sleeper=sleeper)

    def authorize_url(self, *, redirect_uri: str, state: str, code_challenge: str) -> str:
        parts = urlsplit(str(redirect_uri or ""))
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.fragment:
            raise ValueError("redirect_uri must be an absolute http(s) URL without a fragment")
        if not state or not code_challenge:
            raise ValueError("state and a PKCE challenge are required")
        pairs = [
            ("response_type", "code"),
            ("client_id", self.client_id),
            ("redirect_uri", redirect_uri),
            ("scope", plan.SCOPE),
            ("state", state),
            ("code_challenge", code_challenge),
            ("code_challenge_method", "S256"),
            ("access_type", "offline"),
            ("prompt", "consent"),  # without it Google returns a refresh token only the first time
            ("include_granted_scopes", "true"),
        ]
        base = simulator()
        consent = (
            f"{base}/{urlsplit(plan.AUTHORIZE_URL).hostname}{urlsplit(plan.AUTHORIZE_URL).path}"
            if base
            else plan.AUTHORIZE_URL
        )
        return f"{consent}?{urlencode(pairs, quote_via=quote)}"

    def exchange(self, *, code: str, redirect_uri: str, code_verifier: str, now=None) -> Token:
        if not code:
            raise ValueError("authorization code is empty")
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
        }
        return _token(self.client.json("token", form=form), now)

    def refresh(self, *, refresh_token: str, now=None) -> Token:
        if not refresh_token:
            raise ValueError("refresh token is empty")
        try:
            data = self.client.json("token", form={"grant_type": "refresh_token", "refresh_token": refresh_token})
        except HTTPError as e:
            if e.status not in (400, 401):
                raise
            raise HTTPError(
                e.status,
                f"Google would not renew the token ({e.message}): connect the profile again",
                code=e.code,
            ) from e
        return _token(data, now)

    def revoke(self, token: str) -> None:
        self.client.request("revoke", form={"token": token})


def _token(data: dict, now) -> Token:
    now = now or datetime.now(UTC)
    access = str(data.get("access_token") or "")
    if not access:
        raise Error("Google returned no access_token")
    expires = data.get("expires_in")
    return Token(
        access_token=access,
        expires_at=now + timedelta(seconds=int(expires)) if expires else None,
        refresh_token=str(data.get("refresh_token") or "") or None,
        scopes=str(data.get("scope") or "").split(),
    )


@dataclass
class UserToken:
    """A profile's access and refresh tokens, when the access token lapses, and the platform's OAuth client."""

    access_token: str = ""
    refresh_token: str = ""
    client_id: str = ""
    client_secret: str = ""
    expires_at: datetime | None = None

    @property
    def refreshable(self) -> bool:
        return bool(self.client_id and self.client_secret and self.refresh_token)

    def lapsed(self, now: datetime) -> bool:
        return self.expires_at is not None and now >= self.expires_at - EARLY


class Session:
    """A client that renews the access token before it lapses — or once on a 401 — and repeats the work. Google's
    refresh does not spend the refresh token, so `keep(token)` only has to store the new access token."""

    def __init__(self, token: UserToken, *, keep=None, sleeper=time.sleep, transport=send, now=None):
        self.token, self.keep = token, keep
        self.sleeper, self.transport, self.now = sleeper, transport, now
        self.refreshed = False

    def client(self) -> Client:
        t = self.token
        if t.refreshable and not self.refreshed and (not t.access_token or t.lapsed(self.now or datetime.now(UTC))):
            self.refresh()
        return Client(
            bearer=self.token.access_token,
            secrets=(self.token.refresh_token, self.token.client_secret),
            sleeper=self.sleeper,
            transport=self.transport,
        )

    def refresh(self) -> UserToken:
        self.refreshed = True
        flow = OAuth(self.token.client_id, self.token.client_secret, transport=self.transport, sleeper=self.sleeper)
        fresh = flow.refresh(refresh_token=self.token.refresh_token, now=self.now)
        self.token = replace(
            self.token,
            access_token=fresh.access_token,
            refresh_token=fresh.refresh_token or self.token.refresh_token,
            expires_at=fresh.expires_at,
        )
        if self.keep is not None:
            self.keep(self.token)
        return self.token

    def run(self, work):
        """`work(client)`; on a 401, renew once (when the token can be) and run it again."""
        try:
            return work(self.client())
        except HTTPError as e:
            if not (e.unauthorized and self.token.refreshable and not self.refreshed):
                raise
        self.refresh()
        return work(self.client())
