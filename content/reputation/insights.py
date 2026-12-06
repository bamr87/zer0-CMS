"""What a profile's reviews say, counted — no model involved: the rating and
its spread, how it moved month by month, how often and how fast the business
replies, what waits for a reply, the words customers use most, and (from the
`reputation` agent's per-review analysis, where there is one) the sentiment and
topics across them.

`summarize(rows, now=…)` is pure: it takes plain dicts (`Review` fields), so the
studio, the API, the export and the tests read one computation. A review that
is gone from Google is left out. A figure with nothing to count is `None`,
never zero — "no replies yet" is not "replies in zero hours".
"""

import re
from collections import Counter, defaultdict
from datetime import datetime
from statistics import median

WORD = re.compile(r"[a-zà-ÿ][a-zà-ÿ'’-]{3,}", re.I)
STOP = set(
    """
    about after again also always among another because been before being best both came come could didn does
    doing done down each even every from gave give going good great have having here into just know like made make
    many more most much must need never next only other over really said same should since some such sure take than
    that their them then there these they thing things think this those though through time told took very want
    were what when where which while will with would your yours ours ourselves were wasn weren isn aren hasn haven
    """.split()
)
WORDS_SHOWN = 15
TOPICS_SHOWN = 12


def _month(value: datetime | None) -> str | None:
    return value.strftime("%Y-%m") if value else None


def _round(value, places=2):
    return None if value is None else round(value, places)


def keywords(comments) -> list[dict]:
    """The words customers use most (four letters or more, common words left out), each counted once a review."""
    counts = Counter()
    for text in comments:
        counts.update({w.lower().strip("'’-") for w in WORD.findall(text or "")} - STOP)
    return [
        {"word": w, "count": c} for w, c in sorted(counts.items(), key=lambda i: (-i[1], i[0]))[:WORDS_SHOWN] if c > 1
    ]


def summarize(rows, *, now: datetime) -> dict:
    rows = [r for r in rows if not r.get("gone")]
    rated = [r for r in rows if r.get("rating")]
    replied = [r for r in rows if r.get("reply")]
    waits = [
        (r["replied"] - r["created"]).total_seconds() / 3600
        for r in replied
        if r.get("replied") and r.get("created") and r["replied"] >= r["created"]
    ]
    unanswered = [r for r in rows if not r.get("reply")]
    months = defaultdict(list)
    for r in rated:
        if month := _month(r.get("created")):
            months[month].append(r["rating"])
    analysed = [r for r in rows if r.get("analysis")]
    sentiment = Counter(r["analysis"].get("sentiment") for r in analysed if r["analysis"].get("sentiment"))
    topic_ratings = defaultdict(list)
    for r in analysed:
        for topic in {str(t).strip().lower() for t in r["analysis"].get("topics") or [] if str(t).strip()}:
            topic_ratings[topic].append(r.get("rating") or 0)
    topics = sorted(topic_ratings.items(), key=lambda i: (-len(i[1]), i[0]))[:TOPICS_SHOWN]
    oldest = min((r["created"] for r in unanswered if r.get("created")), default=None)
    return {
        "count": len(rows),
        "average": _round(sum(r["rating"] for r in rated) / len(rated)) if rated else None,
        "distribution": {str(n): sum(1 for r in rated if r["rating"] == n) for n in range(1, 6)},
        "replied": len(replied),
        "response_rate": _round(len(replied) / len(rows), 3) if rows else None,
        "median_reply_hours": _round(median(waits), 3) if waits else None,
        "unanswered": len(unanswered),
        "unanswered_negative": sum(1 for r in unanswered if 0 < (r.get("rating") or 0) <= 2),
        "oldest_unanswered_days": (now - oldest).days if oldest else None,
        "by_month": [
            {"month": m, "count": len(v), "average": _round(sum(v) / len(v))} for m, v in sorted(months.items())
        ],
        "analysed": len(analysed),
        "sentiment": {s: sentiment.get(s, 0) for s in ("positive", "neutral", "mixed", "negative")},
        "needs_attention": sum(1 for r in analysed if r["analysis"].get("needs_attention") and not r.get("reply")),
        "topics": [
            {"topic": t, "count": len(v), "average": _round(sum(v) / len(v)) if any(v) else None} for t, v in topics
        ],
        "keywords": keywords(r.get("comment") for r in rows),
    }
