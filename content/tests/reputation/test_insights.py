"""What the reviews say, counted (`reputation/insights.py`): the average and
its spread, replies and how fast they came, what waits, months, the agent's
sentiment and topics, and the words customers use — `None` where there is
nothing to count, and a review gone from Google left out."""

from datetime import UTC, datetime, timedelta

from reputation.insights import keywords, summarize

NOW = datetime(2026, 11, 26, tzinfo=UTC)


def row(rating, *, days_ago=10, reply_after_hours=None, comment="", analysis=None, gone=False):
    created = NOW - timedelta(days=days_ago)
    replied = created + timedelta(hours=reply_after_hours) if reply_after_hours is not None else None
    return {
        "rating": rating,
        "comment": comment,
        "created": created,
        "reply": "Thanks" if replied else "",
        "replied": replied,
        "gone": gone,
        "analysis": analysis or {},
    }


def test_nothing_to_count_is_none_not_zero():
    empty = summarize([], now=NOW)
    assert empty["count"] == 0 and empty["average"] is None
    assert empty["response_rate"] is None and empty["median_reply_hours"] is None
    assert empty["oldest_unanswered_days"] is None and empty["by_month"] == []


def test_ratings_replies_and_waits_are_counted():
    rows = [
        row(5, days_ago=40, reply_after_hours=2, analysis={"sentiment": "positive", "topics": ["Speed", "price"]}),
        row(4, days_ago=35, reply_after_hours=10, analysis={"sentiment": "positive", "topics": ["speed"]}),
        row(2, days_ago=5, analysis={"sentiment": "negative", "topics": ["communication"], "needs_attention": True}),
        row(1, days_ago=3),
        row(5, days_ago=1, gone=True),
    ]
    got = summarize(rows, now=NOW)
    assert got["count"] == 4 and got["average"] == 3.0
    assert got["distribution"] == {"1": 1, "2": 1, "3": 0, "4": 1, "5": 1}
    assert got["replied"] == 2 and got["response_rate"] == 0.5 and got["median_reply_hours"] == 6.0
    assert got["unanswered"] == 2 and got["unanswered_negative"] == 2 and got["oldest_unanswered_days"] == 5
    assert got["sentiment"] == {"positive": 2, "neutral": 0, "mixed": 0, "negative": 1}
    assert got["needs_attention"] == 1
    assert got["topics"][0] == {"topic": "speed", "count": 2, "average": 4.5}
    assert [m["month"] for m in got["by_month"]] == ["2026-10", "2026-11"]


def test_keywords_count_each_review_once_and_skip_common_words():
    words = keywords(["Fast fast service, very fast", "Fast and friendly service", "Friendly people", "Slow"])
    assert words[0] == {"word": "fast", "count": 2}
    assert {"word": "service", "count": 2} in words and {"word": "friendly", "count": 2} in words
    assert all(w["word"] not in ("very", "slow") for w in words)
