"""zer0 review: the deterministic tier of the pull-request content reviewer.
(ADR 0015, `pipelines.review.pullRequest`; docs/PIPELINES.md.)

The Python port of `scripts/content-review.rb`, which zer0-mistakes,
ai-world-view and year-of-ai each carried a copy of (zer0-mistakes' copy, the
newest, is the one ported). It scores a site's Markdown for front matter, SEO,
structure and terminology, using two files the site already has:

* `.github/config/content_review.yml` — scope (include/exclude globs), the
  `defaults:` thresholds and per-collection overrides, deep-merged per file;
* `.github/config/frontmatter_schema.yml` — each collection's `path_pattern`
  and `required` fields.

Every check, message, weight, verdict and output (the JSON, the Markdown
summary the workflow posts as a sticky comment, the stdout table, exit codes
0/1/2/3) is the Ruby script's, word for word, and tests/sites/test_review.py
holds it to output recorded from that script. What differs, and why:

* the site is an argument (`python -m sites.review SITE …`, run from
  content/), not the script's parent directory, so one copy reviews every site
  — the reusable `zer0-review.yml` runs it; `--files` paths, `--changed`'s
  git diff (`--relative`, so a site in a subdirectory sees its own paths) and
  the config defaults are all relative to SITE;
* globs match with wcmatch (GLOBSTAR, BRACE), the maintained library for
  Ruby's `File.fnmatch(…, FNM_PATHNAME | FNM_EXTGLOB)`; one known difference:
  a bare trailing `**` (`_site/**`) matches any depth here, one level in Ruby
  — it only ever appears in `exclude:`, where deeper is what it means;
* front matter that parses to something other than a mapping (a list, a bare
  string) is reported as not valid YAML, where Ruby indexed into it;
* the summary's sorts are stable (Ruby's `sort_by` is not), so ties keep the
  order the files and checks ran in.

It needs PyYAML and wcmatch and nothing from Django.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import yaml
from wcmatch import glob as wglob

SEVERITIES = ["error", "warning", "info"]
GLOB_FLAGS = wglob.GLOBSTAR | wglob.BRACE
# Ruby's \s, \w and \b are ASCII on UTF-8 strings; Python's are Unicode unless re.ASCII.
A = re.ASCII
RUBY_SPACE = " \t\r\n\f\v"
SUMMARY_EMPTY = "## 📝 Content Review\n\nNo in-scope content files changed.\n"


class UsageError(Exception):
    """Exit 2: bad arguments or nothing to review."""


class ConfigError(Exception):
    """Exit 3: a config file is missing or does not parse."""


def issue(severity: str, category: str, message: str) -> dict:
    return {"severity": severity, "category": category, "message": message}


def ruby_s(value) -> str:
    """Ruby's `to_s` for the values YAML gives: nil is "", true is "true"."""
    if value is None:
        return ""
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value)


def ruby_empty(value) -> bool:
    """`val.nil? || (val.respond_to?(:empty?) && val.empty?)`."""
    return value is None or (isinstance(value, (str, list, dict)) and len(value) == 0)


def to_i(value, default: int) -> int:
    """`(value || default).to_i` for the numbers a config holds."""
    if value is None or value is False:
        value = default
    try:
        return int(value)
    except (TypeError, ValueError):
        match = re.match(r"\s*[-+]?\d+", str(value))
        return int(match.group()) if match else 0


def or_default(value, default):
    """Ruby's `value || default`: only nil and false fall through."""
    return default if value is None or value is False else value


def load_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError, UnicodeDecodeError) as error:
        raise ConfigError(f"Failed to read {path}: {error}") from error
    return or_default(data, {})


def deep_merge(base, override):
    if override is None:
        return base
    if not (isinstance(base, dict) and isinstance(override, dict)):
        return override
    merged = dict(base)
    for key, value in override.items():
        merged[key] = deep_merge(merged[key], value) if key in merged else value
    return merged


def matches(pattern, path: str) -> bool:
    return isinstance(pattern, str) and wglob.globmatch(path, pattern, flags=GLOB_FLAGS)


class Reviewer:
    def __init__(self, config: dict, schema: dict):
        self.config = config if isinstance(config, dict) else {}
        self.schema = schema if isinstance(schema, dict) else {}
        self.defaults = or_default(self.config.get("defaults"), self.config)
        self.collections = or_default(self.config.get("collections"), {})
        self.default_fail_under = to_i(or_default(self.defaults.get("scoring"), {}).get("fail_under"), 70)

    # --- scope -----------------------------------------------------------
    def _scope(self, key: str) -> list:
        return or_default(or_default(self.config.get("scope"), {}).get(key), [])

    def in_scope(self, path: str) -> bool:
        if not path.endswith(".md"):
            return False
        included = any(matches(g, path) for g in self._scope("include"))
        return included and not any(matches(g, path) for g in self._scope("exclude"))

    def effective_config(self, collection):
        override = or_default(self.collections.get(collection), {}) if collection else {}
        return deep_merge(self.defaults, override)

    def detect_collection(self, path: str):
        collections = or_default(self.schema.get("collections"), {})
        # Specific collections before the generic top-level `pages` pattern.
        for name, spec in sorted(collections.items(), key=lambda item: 1 if item[0] == "pages" else 0):
            pattern = spec.get("path_pattern") if isinstance(spec, dict) else None
            if pattern and matches(pattern, path):
                return name
        return None

    # --- checks ----------------------------------------------------------
    def check_frontmatter(self, fm, collection) -> list:
        if fm is None:
            return [issue("error", "frontmatter", "No front matter block found")]
        if fm == PARSE_ERROR:
            return [issue("error", "frontmatter", "Front matter is not valid YAML")]
        issues = []
        spec = or_default(self.schema.get("collections"), {}).get(collection)
        required = or_default(spec.get("required"), []) if isinstance(spec, dict) else []
        for field in required:
            if ruby_empty(fm.get(field)):
                issues.append(issue("error", "frontmatter", f"Missing required field: `{field}`"))
        for field in ("categories", "tags"):
            if field in fm and isinstance(fm[field], str):
                issues.append(issue("warning", "frontmatter", f"`{field}` should be a YAML list, not a bare string"))
        return issues

    @staticmethod
    def check_seo(fm, seo: dict) -> list:
        issues = []
        if fm is None or fm == PARSE_ERROR:
            return issues
        title = ruby_s(fm.get("title"))
        if title:
            t = or_default(seo.get("title"), {})
            low, high = to_i(t.get("min_length"), 30), to_i(t.get("max_length"), 60)
            if len(title) < low:
                issues.append(issue("warning", "seo", f"Title is {len(title)} chars (aim for {low}–{high})"))
            elif len(title) > high:
                issues.append(
                    issue(
                        "warning", "seo", f"Title is {len(title)} chars — over {high}, will truncate in search results"
                    )
                )

        desc = ruby_s(fm.get("description"))
        d = or_default(seo.get("description"), {})
        dmin, dmax = to_i(d.get("min_length"), 120), to_i(d.get("max_length"), 160)
        if not desc:
            issues.append(issue("warning", "seo", "No meta description — add a 120–160 char `description`"))
        elif len(desc) < dmin:
            issues.append(issue("warning", "seo", f"Description is {len(desc)} chars (aim for {dmin}–{dmax})"))
        elif len(desc) > dmax:
            issues.append(issue("warning", "seo", f"Description is {len(desc)} chars — over {dmax}, will truncate"))

        kw = or_default(seo.get("keywords"), {})
        if kw.get("recommended") not in (None, False):
            keywords = fm.get("keywords")
            if keywords is None:
                issues.append(
                    issue("info", "seo", "No `keywords` — a 3–10 item list aids AI-engine optimization (AIEO)")
                )
            elif isinstance(keywords, list):
                kmin, kmax = to_i(kw.get("min"), 3), to_i(kw.get("max"), 10)
                if len(keywords) < kmin:
                    issues.append(issue("info", "seo", f"Only {len(keywords)} keyword(s) — aim for {kmin}–{kmax}"))
                if len(keywords) > kmax:
                    issues.append(issue("info", "seo", f"{len(keywords)} keywords — trim to {kmax} most relevant"))

        if seo.get("require_preview_image") not in (None, False):
            if not any(ruby_s(fm.get(k)) for k in ("preview", "image", "og_image")):
                issues.append(issue("info", "seo", "No preview/social image set"))
        return issues

    @staticmethod
    def check_quality(body: str, quality: dict) -> list:
        issues = []
        body = strip_liquid_raw(body)
        words = [w for w in re.split(f"[{RUBY_SPACE}]+", strip_code_fences(body)) if w]
        wc = len(words)
        min_wc, max_wc = to_i(quality.get("min_word_count"), 100), to_i(quality.get("max_word_count"), 3500)
        if wc < min_wc:
            issues.append(
                issue("warning", "quality", f"Only ~{wc} words — below the {min_wc}-word minimum (reads as a stub)")
            )
        elif wc > max_wc:
            issues.append(
                issue("info", "quality", f"~{wc} words — over {max_wc}; consider splitting into multiple pages")
            )

        unfenced = FENCE.sub("", body)
        headings = [len(m) for m in re.findall(r"^(#{1,6})\s+\S", unfenced, re.M | A)]
        min_h2 = to_i(quality.get("min_h2_headings"), 1)
        if sum(1 for level in headings if level >= 2) < min_h2:
            issues.append(
                issue("info", "quality", f"Fewer than {min_h2} H2 heading(s) — add sections for scannability")
            )
        max_skip = to_i(quality.get("max_heading_skip"), 1)
        for a, b in zip(headings, headings[1:], strict=False):
            if b - a > max_skip:
                issues.append(issue("warning", "quality", f"Heading level jumps from H{a} to H{b} — don't skip levels"))
                break

        if quality.get("require_code_fence_language") not in (None, False):
            # Only opening fences need a language; the matching closing fence is skipped.
            in_fence = False
            for line in body.split("\n"):
                match = re.match(r"\s*```(.*)$", line, A)
                if not match:
                    continue
                if in_fence:
                    in_fence = False
                else:
                    in_fence = True
                    if not match.group(1).strip(RUBY_SPACE + "\0"):
                        issues.append(
                            issue("info", "quality", "Code fence without a language (use ```bash, ```ruby, …)")
                        )

        if quality.get("require_image_alt_text") not in (None, False):
            for alt, src in re.findall(r"!\[(.*?)\]\(([^)]*)\)", body):
                if not alt.strip(RUBY_SPACE + "\0"):
                    issues.append(issue("warning", "accessibility", f"Image missing alt text: `{src}`"))

        if quality.get("flag_bare_urls") not in (None, False):
            # A link whose text is its URL, URLs inside <script>/<style>/<code>/<pre>
            # and in attributes are not bare. Strip markup to a fixpoint: each pass
            # shortens the string, so it terminates.
            prose = strip_code_fences(body)
            while True:
                before = prose
                prose = re.sub(r"<(script|style|code|pre)\b[^>]*>.*?</\1\s*>", " ", prose, flags=re.S | re.I | A)
                prose = re.sub(r"<[^<>]*>", " ", prose)
                if prose == before:
                    break
            bare = [u for u in re.findall(r"(?<![(\"<\[\]])\bhttps?://[^\s)>\]]+", prose, A) if "](" not in u]
            if bare:
                issues.append(issue("info", "quality", f"{len(bare)} bare URL(s) — wrap as [text](url)"))
        return issues

    @staticmethod
    def check_style(body: str, style: dict) -> list:
        issues = []
        prose = strip_code_fences(strip_liquid_raw(body))
        for wrong, right in or_default(style.get("terminology"), {}).items():
            wrong = ruby_s(wrong)
            if wrong and re.search(rf"\b{re.escape(wrong)}\b", prose, A):
                issues.append(issue("info", "style", f'Use "{ruby_s(right)}" instead of "{wrong}"'))
        return issues

    # --- one file --------------------------------------------------------
    def review(self, rel: str, text: str) -> dict:
        fm_text, body = split_front_matter(text)
        fm = parse_front_matter(fm_text)
        collection = self.detect_collection(rel)
        eff = self.effective_config(collection)
        scoring = or_default(eff.get("scoring"), {})
        weights = or_default(scoring.get("weights"), {"error": 15, "warning": 5, "info": 1})
        fail_under = to_i(scoring.get("fail_under"), self.default_fail_under)

        issues = self.check_frontmatter(fm, collection)
        issues += self.check_seo(fm, or_default(eff.get("seo"), {}))
        issues += self.check_quality(body, or_default(eff.get("quality"), {}))
        issues += self.check_style(body, or_default(eff.get("style"), {}))

        score = max(100 - sum(to_i(weights.get(i["severity"]), 0) for i in issues), 0)
        return {
            "file": rel,
            "collection": collection,
            "score": score,
            "fail_under": fail_under,
            "verdict": verdict(score, scoring),
            "instructions": or_default(eff.get("instructions"), []),
            "issues": issues,
        }


PARSE_ERROR = "__parse_error__"
FENCE = re.compile(r"^```.*?^```", re.M | re.S)


def split_front_matter(text: str):
    match = re.match(r"---\s*\n(.*?)\n---\s*\n?(.*)\Z", text, re.S | A)
    return (match.group(1), match.group(2)) if match else (None, text)


def parse_front_matter(fm_text):
    """{} when there is none (as in Ruby, so "No front matter block" never fires)."""
    if fm_text is None or not fm_text.strip(RUBY_SPACE + "\0"):
        return {}
    try:
        data = yaml.safe_load(fm_text)
    except yaml.YAMLError:
        return PARSE_ERROR
    data = or_default(data, {})
    return data if isinstance(data, dict) else PARSE_ERROR


def strip_code_fences(body: str) -> str:
    return re.sub(r"`[^`]*`", "", FENCE.sub("", body))


def strip_liquid_raw(body: str) -> str:
    """{% raw %} regions are literal display examples, not page structure."""
    return re.sub(r"\{%-?\s*raw\s*-?%\}.*?\{%-?\s*endraw\s*-?%\}", "", body, flags=re.S | A)


def verdict(score: int, scoring: dict) -> str:
    thresholds = or_default(scoring.get("thresholds"), {})
    if score >= to_i(thresholds.get("excellent"), 90):
        return "🟢 excellent"
    if score >= to_i(thresholds.get("acceptable"), 70):
        return "🟡 acceptable"
    return "🔴 needs work"


def average(results: list):
    """Ruby's `(sum / n.to_f).round(1)`: half away from zero, not to even."""
    if not results:
        return None
    mean = sum(r["score"] for r in results) / len(results)
    return float(Decimal(repr(mean)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def render_summary(results: list, avg, fail_under: int) -> str:
    lines = [
        "## 📝 AI Content Review — deterministic checks",
        "",
        f"Reviewed **{len(results)}** file(s) · average score **{ruby_s(avg)}/100** · pass threshold **{fail_under}** (per-collection).",
        "",
        "| File | Collection | Score | Verdict |",
        "| --- | --- | ---: | --- |",
    ]
    for r in sorted(results, key=lambda r: r["score"]):
        lines.append(f"| `{r['file']}` | {r['collection'] or '—'} | {r['score']}/{r['fail_under']} | {r['verdict']} |")
    lines.append("")
    emoji = {"error": "❌", "warning": "⚠️", "info": "ℹ️"}
    rank = {name: index for index, name in enumerate(SEVERITIES)}
    for r in results:
        if not r["issues"]:
            continue
        lines.append(
            f"<details><summary><code>{r['file']}</code> — {len(r['issues'])} item(s), score {r['score']}</summary>"
        )
        lines.append("")
        for i in sorted(r["issues"], key=lambda i: rank.get(i["severity"], 9)):
            lines.append(f"- {emoji.get(i['severity'], '•')} **{i['category']}** — {i['message']}")
        lines += ["", "</details>", ""]
    lines += [
        "---",
        "_Deterministic tier (frontmatter + SEO + structure). The Claude Code",
        "content-reviewer agent covers tone, clarity, and accuracy separately._",
    ]
    return "\n".join(lines) + "\n"


def to_json(data) -> str:
    """Ruby's JSON.pretty_generate: two-space indent, UTF-8 as is, no trailing newline."""
    return json.dumps(data, indent=2, ensure_ascii=False, default=json_value)


def json_value(value):
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    raise TypeError(f"not JSON serializable: {type(value).__name__}")


def git_changed_files(site: Path, base: str) -> list:
    def git(*args) -> str:
        done = subprocess.run(["git", *args], cwd=site, capture_output=True, text=True, check=False)
        return done.stdout if done.returncode == 0 else ""

    ref = git("merge-base", base, "HEAD").strip() or base
    return [
        line.strip()
        for line in git("diff", "--name-only", "--relative", "--diff-filter=ACMR", ref, "HEAD").split("\n")
        if line.strip()
    ]


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="python -m sites.review", description=__doc__.split("\n")[0])
    parser.add_argument("site", help="the site's root (the directory with .github/config/)")
    parser.add_argument("--files", help="files to review, relative to SITE (space/newline separated)")
    parser.add_argument("--changed", action="store_true", help="review files changed vs --base")
    parser.add_argument(
        "--base", default=os.environ.get("CONTENT_REVIEW_BASE") or "origin/main", help="base git ref for --changed"
    )
    parser.add_argument("--config", help="content_review.yml (default: SITE/.github/config/content_review.yml)")
    parser.add_argument("--schema", help="frontmatter_schema.yml (default: SITE/.github/config/frontmatter_schema.yml)")
    parser.add_argument("--json", help="write JSON results")
    parser.add_argument("--summary", help="write a Markdown summary (the PR comment)")
    parser.add_argument("--strict", action="store_true", help="exit 1 when a file scores below its threshold")
    parser.add_argument("--quiet", action="store_true", help="no stdout table")
    try:
        return parser.parse_args(argv)
    except SystemExit as stop:
        if stop.code in (0, None):
            raise
        raise UsageError("invalid arguments") from None


def run(argv=None, out=sys.stdout) -> int:
    args = parse_args(argv)
    site = Path(args.site)
    if not site.is_dir():
        raise UsageError(f"Site not found: {site}")
    config_path = Path(args.config) if args.config else site / ".github/config/content_review.yml"
    schema_path = Path(args.schema) if args.schema else site / ".github/config/frontmatter_schema.yml"
    if not config_path.exists():
        raise ConfigError(f"Config not found: {config_path}")
    reviewer = Reviewer(load_yaml(config_path), load_yaml(schema_path) if schema_path.exists() else {})

    if args.files is not None:
        raw = [f for f in re.split(r"\s+", args.files) if f]
    elif args.changed:
        raw = git_changed_files(site, args.base)
    else:
        raise UsageError("Nothing to review: pass --files or --changed.")
    files = list(dict.fromkeys(f for f in raw if reviewer.in_scope(f) and (site / f).is_file()))

    if not files:
        print("No in-scope content files to review.", file=out)
        if args.json:
            Path(args.json).write_text(to_json({"files": [], "average_score": None}), encoding="utf-8")
        if args.summary:
            Path(args.summary).write_text(SUMMARY_EMPTY, encoding="utf-8")
        return 0

    results = [reviewer.review(rel, (site / rel).read_text(encoding="utf-8")) for rel in files]
    avg = average(results)
    failing = [r for r in results if r["score"] < r["fail_under"]]

    if args.json:
        payload = {"files": results, "average_score": avg, "default_fail_under": reviewer.default_fail_under}
        Path(args.json).write_text(to_json(payload), encoding="utf-8")
    if args.summary:
        Path(args.summary).write_text(render_summary(results, avg, reviewer.default_fail_under), encoding="utf-8")
    if not args.quiet:
        for r in sorted(results, key=lambda r: r["score"]):
            print(f"{r['verdict'].ljust(14)} {str(r['score']).rjust(3)}  {r['file']}", file=out)
            for i in r["issues"]:
                print(f"    [{i['severity']}] {i['category']}: {i['message']}", file=out)
        print("", file=out)
        print(
            f"Average: {ruby_s(avg)}/100  ({len(results)} file(s), default threshold {reviewer.default_fail_under})",
            file=out,
        )
        if failing:
            print(f"Failing: {', '.join(r['file'] for r in failing)}", file=out)
    return 1 if args.strict and failing else 0


def main(argv=None) -> int:
    try:
        return run(argv)
    except UsageError as error:
        print(f"Error: {error}" if "invalid" in str(error) else str(error), file=sys.stderr)
        return 2
    except ConfigError as error:
        print(str(error), file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
