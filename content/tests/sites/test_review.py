"""zer0 review in Python (sites/review.py) against the Ruby reviewer it replaces.

tests/fixtures/review/ holds what zer0-mistakes' `scripts/content-review.rb`
(at 5f483f8a, Ruby 3.3.6) wrote over tests/fixtures/review-site/ — its JSON,
its Markdown summary and its stdout table, for the files in FILES, and the
empty-run artifacts. The port must reproduce them exactly, except two things
compared loosely on purpose: Ruby's JSON generator writes an empty array over
two lines (so the JSON is compared parsed), and Ruby's unstable `sort_by`
shuffles a file's items of one severity in the summary (so each run of items
is compared sorted; the port keeps the order the checks ran in).
The other tests cover the exit codes, `--changed`, and the one glob difference
the module's docstring records.
"""

import io
import json
import subprocess
from pathlib import Path

import pytest

from sites import review

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
SITE = FIXTURES / "review-site"
RECORDED = FIXTURES / "review"
FILES = " ".join(
    [
        "pages/_posts/2026/2026-01-02-clean-post.md",
        "pages/_posts/2026/2026-01-03-messy-post.md",
        "pages/_notes/bad-yaml.md",
        "pages/_notes/no-front-matter.md",
        "pages/_docs/long-doc.md",
        "pages/_docs/README.md",
        "pages/about-x.md",
        "pages/missing.md",
        "notes.txt",
    ]
)


def items_sorted(summary: str) -> list:
    """The summary's lines, each run of `- ` item lines sorted."""
    lines, run_of_items = [], []
    for line in [*summary.split("\n"), ""]:
        if line.startswith("- "):
            run_of_items.append(line)
            continue
        lines += sorted(run_of_items) + [line]
        run_of_items = []
    return lines


def run(*argv):
    out = io.StringIO()
    status = review.run([str(SITE), *argv], out=out)
    return status, out.getvalue()


def test_it_reproduces_the_ruby_reviewer_output(tmp_path):
    status, stdout = run("--files", FILES, "--json", str(tmp_path / "r.json"), "--summary", str(tmp_path / "r.md"))
    assert status == 0
    assert json.loads((tmp_path / "r.json").read_text()) == json.loads((RECORDED / "ruby-review.json").read_text())
    assert items_sorted((tmp_path / "r.md").read_text()) == items_sorted((RECORDED / "ruby-summary.txt").read_text())
    assert stdout == (RECORDED / "ruby-stdout.txt").read_text()


def test_an_empty_run_writes_the_ruby_artifacts(tmp_path):
    status, stdout = run(
        "--files",
        "pages/_docs/README.md notes.txt",
        "--json",
        str(tmp_path / "e.json"),
        "--summary",
        str(tmp_path / "e.md"),
    )
    assert status == 0
    assert stdout == "No in-scope content files to review.\n"
    assert json.loads((tmp_path / "e.json").read_text()) == json.loads((RECORDED / "ruby-empty.json").read_text())
    assert (tmp_path / "e.md").read_text() == (RECORDED / "ruby-empty-summary.txt").read_text()


def test_the_exit_codes_are_the_ruby_scripts():
    assert run("--files", "pages/about-x.md", "--strict", "--quiet") == (1, "")
    assert run("--files", "pages/about-x.md", "--quiet") == (0, "")
    assert review.main([str(SITE)]) == 2
    assert review.main([str(SITE), "--config", str(SITE / "nope.yml"), "--files", "x.md"]) == 3


def test_changed_reviews_what_the_branch_changed(tmp_path):
    site = tmp_path / "site"
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(site)]
    (site / ".github/config").mkdir(parents=True)
    for name in ("content_review.yml", "frontmatter_schema.yml"):
        (site / ".github/config" / name).write_bytes((SITE / ".github/config" / name).read_bytes())
    (site / "pages").mkdir()
    (site / "pages/old.md").write_text("---\ntitle: old\n---\nold\n")
    subprocess.run(["git", "init", "-q", "-b", "main", str(site)], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "base"], check=True)
    (site / "pages/new.md").write_text((SITE / "pages/about-x.md").read_text())
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "change"], check=True)

    out = io.StringIO()
    assert (
        review.run([str(site), "--changed", "--base", "HEAD~1", "--json", str(tmp_path / "c.json"), "--quiet"], out=out)
        == 0
    )
    assert [r["file"] for r in json.loads((tmp_path / "c.json").read_text())["files"]] == ["pages/new.md"]


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("pages/_posts/**/*.md", "pages/_posts/x.md", True),
        ("pages/_posts/**/*.md", "pages/_posts/a/b/x.md", True),
        ("pages/*.md", "pages/a/x.md", False),
        ("**/README.md", "README.md", True),
        ("pages/_posts/**/*.md", "pages/_posts/.hidden.md", False),
        ("{a,b}/*.md", "b/x.md", True),
        # The recorded difference: Ruby's bare trailing `**` matches one level.
        ("_site/**", "_site/x/y", True),
    ],
)
def test_globs_match_as_ruby_fnmatch_does(pattern, path, expected):
    assert review.matches(pattern, path) is expected


def test_average_rounds_half_away_from_zero():
    assert review.average([{"score": 85}, {"score": 85}, {"score": 85}, {"score": 86}]) == 85.3
    assert review.average([]) is None
