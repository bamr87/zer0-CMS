"""`vertex`: Gemini on Google Cloud's Vertex AI, through LiteLLM's `vertex_ai/` route.

Google's credentials, never a key typed into this platform: Application
Default Credentials — on Google Cloud the attached service account; on a
developer's machine `gcloud auth application-default login`, impersonating a
service account that holds only `roles/aiplatform.user`; in a container the
file `GOOGLE_APPLICATION_CREDENTIALS` names. A row's credential, when one is
set, is a service-account key (JSON), encrypted like every credential and sent
as LiteLLM's `vertex_credentials`. The project is the row's `project`, else
`VERTEXAI_PROJECT` or `GOOGLE_CLOUD_PROJECT`; the location `extra.location`,
else `VERTEXAI_LOCATION`, else `global` — Google's recommended endpoint, which
serves every current Gemini model. A location is a Google Cloud region
(`us-central1`), a multi-region (`us`, `eu`) or `global`, and nothing else:
a row's is checked when the row is saved, and the one in use before every
request (`LOCATION`). LiteLLM makes the endpoint's host of it, so the platform
holds it to that shape itself rather than leave it to the library — another
host would receive the deployment's Google credentials and the prompts.

The platform's agent definitions name Claude models. This adapter serves each
with the Gemini model of the same tier (`TIERS`; a row's `extra.model_map`, an
exact id to a Gemini id, comes first), a Gemini id as given, and any other
vendor's model with the row's default model. Costs are Google's list prices
for the global endpoint (`PRICES`, read from the Cloud Billing catalog for
Vertex AI on 2026-11-27; a price in the model catalog wins): LiteLLM's own cost
map may not know a model this new, and an unpriced call would slip past a
monthly budget. Thinking tokens are billed as output, as Google bills them.

Gemini reads a `$ref` key in a function response as a pointer to a file part
sent beside it, and refuses the request when none matches; a tool's result
that carries one — a JSON Schema from `content.get_schema` does — reaches it as
the result's text, whole, under one `content` key. And LiteLLM turns a schema
that allows any value (`{}`, as `content.propose_edit`'s `value` is) into an
object for Gemini, which then can send nothing else — not a meta field's
string, nor a list; every such schema, in a tool's input and in a structured
answer, goes as the union of JSON's types instead (`_typed`). LiteLLM is
imported lazily (`requirements-providers.txt`, with `google-auth`).
"""

import copy
import json
import os
import re
from dataclasses import replace
from decimal import Decimal

from .base import ModelInfo, NotConfigured, Provider, ProviderError
from .litellm import LiteLLMProvider

# Claude family → the Gemini model of the same tier. List prices per million tokens, in / out:
# Opus 5.5 $4 / $20 → Gemini 4 Argon $4 / $20; Sonnet 5.5 $2 / $10 → Gemini 3.8 Flash $1.50 / $7.50;
# Haiku 5.5 $0.10 / $0.50 → Gemini 3.5 Flash-Lite $0.30 / $2.50.
TIERS = (
    (re.compile(r"^(anthropic/)?claude-(opus|fable|mythos)"), "gemini-4-argon"),
    (re.compile(r"^(anthropic/)?claude-sonnet"), "gemini-3.8-flash"),
    (re.compile(r"^(anthropic/)?claude-haiku"), "gemini-3.5-flash-lite"),
)
CAPS = {"structured_output": True, "tools": True, "vision": True, "context": 1_000_000}
# Where Vertex AI serves a call: a region (`us-central1`, `northamerica-northeast1`), a multi-region or `global`.
# LiteLLM makes the host of it (`https://{location}-aiplatform.googleapis.com`), so a `/`, `.`, `:`, `@` or `#` is
# never let through: matched whole (`fullmatch`) before every request, and as the row's option's pattern on save.
LOCATION = re.compile(r"global|us|eu|[a-z]+(?:-[a-z]+)*[0-9]+")
PRICES = {  # the global endpoint's online prediction list prices, USD per million tokens (input, output)
    "gemini-4-argon": ("Gemini 4 Argon", "4", "20"),
    "gemini-4-carbon": ("Gemini 4 Carbon", "4", "20"),
    "gemini-4-neon": ("Gemini 4 Neon", "3", "15"),
    "gemini-4-hydrogen": ("Gemini 4 Hydrogen", "1.50", "7.50"),
    "gemini-3.8-flash": ("Gemini 3.8 Flash", "1.50", "7.50"),
    "gemini-3.5-flash-lite": ("Gemini 3.5 Flash-Lite", "0.30", "2.50"),
    "gemini-3.1-flash-lite": ("Gemini 3.1 Flash-Lite", "0.25", "1.50"),
}
# Any JSON value, as Gemini's schema can say it (an array's items: a scalar or an object).
ANY = {
    "anyOf": [
        {"type": "string"},
        {"type": "number"},
        {"type": "boolean"},
        {"type": "array", "items": {"anyOf": [{"type": "string"}, {"type": "number"}, {"type": "object"}]}},
        {"type": "object"},
    ]
}
SHAPE = {"type", "anyOf", "oneOf", "allOf", "$ref", "enum", "const", "properties", "items", "not"}


class VertexProvider(LiteLLMProvider):
    slug = "vertex"
    display_name = "Google Vertex AI (Gemini)"
    capabilities = frozenset({"complete", "stream", "structured", "tools", "models"})
    default_model = "gemini-3.8-flash"
    health_max_tokens = 1024  # Gemini counts its thinking inside the output budget: 16 tokens end before "OK"
    static_models = tuple(ModelInfo(i, name, CAPS, Decimal(a), Decimal(b)) for i, (name, a, b) in PRICES.items())
    options = {
        "location": {"type": "string", "minLength": 1, "maxLength": 40, "pattern": f"^(?:{LOCATION.pattern})$"},
        "model_map": {"type": "object", "additionalProperties": {"type": "string", "minLength": 1}},
    }

    def model_for(self, requested: str = "") -> str:
        default = self.settings.default_model or self.default_model
        model = requested or default
        mapped = (self.settings.extra.get("model_map") or {}).get(model)
        if mapped:
            return mapped.removeprefix("vertex_ai/")
        vendor, _, bare = model.partition("/")
        if vendor in ("vertex_ai", "google") and bare:
            return bare
        if model.startswith("gemini-"):
            return model
        return next((gemini for family, gemini in TIERS if family.match(model)), default)

    def _place(self) -> tuple[str, str]:
        project = (
            self.settings.project or os.environ.get("VERTEXAI_PROJECT") or os.environ.get("GOOGLE_CLOUD_PROJECT", "")
        )
        if not project:
            raise NotConfigured(
                "no Google Cloud project for Vertex AI: set the provider's project or VERTEXAI_PROJECT",
                provider=self.slug,
            )
        location = self.settings.extra.get("location") or os.environ.get("VERTEXAI_LOCATION") or "global"
        # A row saved past its validation, or the deployment's variable, is held to the same shape: it names the host.
        if not isinstance(location, str) or not LOCATION.fullmatch(location):
            raise NotConfigured(
                "the Vertex AI location is not a Google Cloud region (us-central1), a multi-region (us, eu) or "
                "global: set the provider's location or VERTEXAI_LOCATION to one",
                provider=self.slug,
            )
        return project, location

    def _request(self, model, system, messages, tools, schema, params) -> dict:
        project, location = self._place()
        # LiteLLM's request, without what means an OpenAI-style endpoint: Vertex takes its key, if any, as
        # `vertex_credentials`, and has no base URL or organization.
        openai_style = LiteLLMProvider(settings=replace(self.settings, credential="", base_url="", organization=""))
        tools = [{**t, "input_schema": _typed(t["input_schema"])} for t in tools or ()]
        schema = _typed(schema) if schema is not None else None  # the answer is still validated against the original
        kwargs = openai_style._request(model, system, _quoted(messages), tools, schema, params)
        kwargs.update(model=f"vertex_ai/{self.model_for(model)}", vertex_project=project, vertex_location=location)
        if self.settings.credential:
            kwargs["vertex_credentials"] = self.settings.credential  # a service-account key, never an API key
        return kwargs

    def complete(self, *, model, system, messages, tools=(), metadata=None, schema=None, params=None):
        completion = super().complete(
            model=model, system=system, messages=messages, tools=tools, metadata=metadata, schema=schema, params=params
        )
        served = completion.model.removeprefix("vertex_ai/")
        priced = self.cost(served, completion.tokens_in, completion.tokens_out)
        if priced or served in PRICES:
            completion.cost_usd = priced
        completion.model = served
        return completion

    def list_models(self) -> list[ModelInfo]:
        return list(self.static_models)

    def embed(self, texts: list[str], *, model: str = "") -> list[list[float]]:
        return Provider.embed(self, texts, model=model)

    def health(self) -> dict:
        try:
            return super().health()
        except ProviderError as e:
            if "reauth" in str(e).lower() or "invalid_grant" in str(e):
                raise ProviderError(
                    f"{e} — Google wants a fresh sign-in for these Application Default Credentials: run "
                    "`gcloud auth application-default login` again, as they were made",
                    provider=self.slug,
                ) from e
            raise


def _typed(schema):
    """`schema` with every subschema that allows any value spelled out as `ANY` (keeping its description)."""
    if isinstance(schema, list):
        return [_typed(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    if not SHAPE & schema.keys():
        return {**schema, **copy.deepcopy(ANY)}
    typed = {}
    for key, value in schema.items():
        if key in ("properties", "$defs", "definitions", "patternProperties") and isinstance(value, dict):
            typed[key] = {name: _typed(sub) for name, sub in value.items()}
        elif key in ("items", "not") and isinstance(value, dict):
            typed[key] = _typed(value)
        elif key in ("anyOf", "oneOf", "allOf", "prefixItems") and isinstance(value, list):
            typed[key] = [_typed(sub) for sub in value]
        else:
            typed[key] = value
    return typed


def _quoted(messages: list[dict]) -> list[dict]:
    """Each tool result holding a `$ref` key, as its text under one `content` key, so Gemini never reads the key as a
    pointer to a file part (LiteLLM sends a result that parses as a JSON object as the function response itself)."""
    return [
        {**m, "content": json.dumps({"content": m["content"]})}
        if m.get("role") == "tool" and isinstance(m.get("content"), str) and '"$ref"' in m["content"]
        else m
        for m in messages
    ]
