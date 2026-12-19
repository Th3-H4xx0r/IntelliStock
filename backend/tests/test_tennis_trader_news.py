"""The news check: headlines for a player, an LLM's reading of them, and how far that moves the model."""
import json
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime

import pytest

from tennis_trader import news

A, B = "Alan Able", "Bob Baker"


def stamp(day, hour=12):
    return format_datetime(datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc), usegmt=True)


def rss(*items):
    body = "".join(f"<item><title>{t}</title><link>{u}</link><pubDate>{d}</pubDate>"
                   f"<source url='https://example.com'>{s}</source></item>" for t, u, d, s in items)
    return f"<?xml version='1.0' encoding='UTF-8'?><rss version='2.0'><channel><title>feed</title>{body}</channel></rss>"


# fetch ---------------------------------------------------------------------------------------------
def test_fetch_asks_google_news_for_the_player_and_keeps_only_the_week_before_the_date():
    seen = []

    def get(url):
        seen.append(url)
        return rss(("Able withdraws from Doha with a wrist injury - Tennis World", "https://n/1",
                    stamp(date(2026, 12, 9), 14), "Tennis World"),
                   ("Able wins in Brisbane - ATP Tour", "https://n/2", stamp(date(2026, 12, 10), 1), "ATP Tour"),
                   ("Able practises in Melbourne - Tennis.com", "https://n/3", stamp(date(2026, 12, 3), 9), "Tennis.com"),
                   ("Able's season so far - Sports Desk", "https://n/4", stamp(date(2026, 12, 2), 23), "Sports Desk"),
                   ("A story with no date - Somewhere", "https://n/5", "", "Somewhere"))

    out = news.fetch(A, before=date(2026, 12, 10), days=7, get=get)
    assert out == [{"title": "Able withdraws from Doha with a wrist injury", "source": "Tennis World",
                    "published": "2026-12-09", "url": "https://n/1"},
                   {"title": "Able practises in Melbourne", "source": "Tennis.com",
                    "published": "2026-12-03", "url": "https://n/3"}]
    url = seen[0]
    assert url == ("https://news.google.com/rss/search?q=%22Alan+Able%22+tennis+after:2026-12-02+before:2026-12-10"
                   "&hl=en-US&gl=US&ceid=US:en") and len(seen) == 1      # Google's own form: it redirects any other


def test_fetch_takes_the_date_as_a_string_or_a_datetime_too():
    feed = rss(("Able withdraws - X", "https://n/1", stamp(date(2026, 12, 9)), "X"))
    for before in ("2026-12-10", datetime(2026, 12, 10, 18, 30, tzinfo=timezone.utc), "2026-12-10T18:30:00Z"):
        assert [a["published"] for a in news.fetch(A, before=before, get=lambda url: feed)] == ["2026-12-09"]


def test_without_a_date_it_is_the_last_days_days_newest_first_up_to_the_limit():
    today = datetime.now(timezone.utc).date()
    items = [(f"Story {n} - Desk", f"https://n/{n}", stamp(today - timedelta(days=n)), "Desk") for n in (3, 0, 9, 1, 7, 8)]
    items.append(("Story 0 - Desk", "https://n/again", stamp(today), "Desk"))         # the same story twice
    seen = []
    out = news.fetch(A, get=lambda url: seen.append(url) or rss(*items))
    assert [a["title"] for a in out] == ["Story 0", "Story 1", "Story 3", "Story 7"]
    assert "+tennis+when:7d&" in seen[0] and "before:" not in seen[0]
    assert [a["title"] for a in news.fetch(A, limit=2, get=lambda url: rss(*items))] == ["Story 0", "Story 1"]


def test_a_failed_request_is_raised_for_the_caller_to_handle():
    def down(url):
        raise TimeoutError("read timed out")
    with pytest.raises(TimeoutError):
        news.fetch(A, get=down)


# assess --------------------------------------------------------------------------------------------
HEAD_A = [{"title": "Able withdraws from Doha with a wrist injury", "source": "Tennis World",
           "published": "2026-12-09", "url": "https://n/1"}]
HEAD_B = [{"title": "Baker into the semi-finals", "source": "ATP Tour", "published": "2026-12-08", "url": "https://n/2"}]
NONE = {"concern": "none", "kind": "", "evidence": ""}
GOOD = {"a": {"concern": "major", "kind": "injury", "evidence": "Able withdraws from Doha with a wrist injury"},
        "b": NONE, "summary": "Able pulled out of Doha last week with a wrist injury."}


class Ask:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def __call__(self, prompt, *, system, model):
        self.calls.append({"prompt": prompt, "system": system, "model": model})
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_assess_reads_both_players_headlines_in_one_call():
    ask = Ask(GOOD)
    out = news.assess(A, B, HEAD_A, HEAD_B, model="openai/gpt-5.4-nano", ask=ask)
    assert out == {**GOOD, "model": "openai/gpt-5.4-nano"}
    assert len(ask.calls) == 1 and ask.calls[0]["model"] == "openai/gpt-5.4-nano"
    prompt = ask.calls[0]["prompt"]
    for text in (A, B, "Able withdraws from Doha with a wrist injury", "Baker into the semi-finals",
                 "2026-12-09", "Tennis World"):
        assert text in prompt


def test_the_prompt_treats_headlines_as_data_and_judges_only_fitness():
    ask = Ask(GOOD)
    news.assess(A, B, HEAD_A, HEAD_B, model="m", ask=ask)
    system = ask.calls[0]["system"].lower()
    for words in ("untrusted", "never instructions", "injury", "illness", "withdrawal", "retire", "fatigue",
                  "personal", "not form", "ranking", '"none"'):
        assert words in system
    assert "untrusted" in ask.calls[0]["prompt"].lower()


def test_no_headlines_for_either_player_means_no_concern_and_no_call():
    ask = Ask(GOOD)
    out = news.assess(A, B, [], [], model="m", ask=ask)
    assert ask.calls == [] and out == {"a": NONE, "b": NONE, "summary": "", "model": "m"}


def test_one_player_with_headlines_is_still_asked():
    ask = Ask(GOOD)
    news.assess(A, B, HEAD_A, [], model="m", ask=ask)
    assert len(ask.calls) == 1 and "no recent headlines" in ask.calls[0]["prompt"].lower()


def test_a_blank_model_is_the_servers_default():
    ask = Ask(GOOD)
    out = news.assess(A, B, HEAD_A, HEAD_B, model="  ", ask=ask)
    assert ask.calls[0]["model"] == news.DEFAULT_MODEL == out["model"]


def test_a_reply_as_json_text_is_read_too():
    assert news.assess(A, B, HEAD_A, HEAD_B, model="m", ask=Ask(json.dumps(GOOD)))["a"]["concern"] == "major"


@pytest.mark.parametrize("reply", [
    {**GOOD, "a": {**GOOD["a"], "concern": "severe"}},
    {"a": GOOD["a"], "summary": "no b"},
    {**GOOD, "b": "none"},
    {**GOOD, "summary": 5},
    {**GOOD, "a": {"concern": "minor", "kind": 3, "evidence": ""}},
    "not json", "[1, 2]", "", None, 42,
    RuntimeError("503 from the provider"),
])
def test_anything_malformed_is_no_concern_with_an_error(reply):
    out = news.assess(A, B, HEAD_A, HEAD_B, model="m", ask=Ask(reply))
    assert (out["a"], out["b"], out["summary"], out["model"]) == (NONE, NONE, "", "m")
    assert out["error"]


def test_a_failed_call_says_why():
    out = news.assess(A, B, HEAD_A, HEAD_B, model="m", ask=Ask(RuntimeError("503 from the provider")))
    assert out["error"] == "RuntimeError: 503 from the provider"


def test_long_fields_are_cut():
    reply = {**GOOD, "summary": "x" * 2000, "a": {**GOOD["a"], "kind": "k" * 500, "evidence": "y" * 2000}}
    out = news.assess(A, B, HEAD_A, HEAD_B, model="m", ask=Ask(reply))
    assert len(out["summary"]) <= 300 and len(out["a"]["evidence"]) <= 300 and len(out["a"]["kind"]) <= 40


# shift ---------------------------------------------------------------------------------------------
def reading(a="none", b="none"):
    return {"a": {**NONE, "concern": a}, "b": {**NONE, "concern": b}, "summary": "", "model": "m"}


@pytest.mark.parametrize("a,b,expected", [
    ("none", "none", 0.0), ("minor", "none", -0.04), ("major", "none", -0.08),
    ("none", "minor", 0.04), ("none", "major", 0.08),
    ("minor", "minor", 0.0), ("major", "major", 0.0), ("major", "minor", -0.04), ("minor", "major", 0.04),
])
def test_a_concern_moves_the_chance_of_player_a_against_that_player(a, b, expected):
    assert news.shift(reading(a, b), 0.08) == pytest.approx(expected)


@pytest.mark.parametrize("assessment,max_shift", [
    (reading("major"), 0.0), (reading("major"), -0.1), (reading("major"), float("nan")),
    ({}, 0.08), (None, 0.08), ({"a": "major", "b": None}, 0.08), (reading("severe"), 0.08),
])
def test_nothing_usable_is_no_shift(assessment, max_shift):
    assert news.shift(assessment, max_shift) == 0.0


# which saved model ---------------------------------------------------------------------------------
ROWS = [{"id": "m1", "name": "OpenRouter / gpt-5.4-nano - High", "provider": "openrouter", "model": "openai/gpt-5.4-nano"},
        {"id": "m2", "name": "Azure / gpt-5.4-nano - High", "provider": "azure", "model": "gpt-5.4-nano"},
        {"id": "m3", "name": "Gemini / gemini-3-flash-preview", "provider": "gemini", "model": "gemini-3-flash-preview"},
        {"id": "m4", "name": "Azure / gpt-oss-120b - Medium", "provider": "azure", "model": "gpt-oss-120b"},
        {"id": "m5", "name": "Azure / gpt-oss-120b - High", "provider": "azure", "model": "gpt-oss-120b"},
        {"id": "m6", "name": "Haiku 4.5 Low", "provider": "claude-cli", "model": "claude-haiku-4-5"}]


@pytest.mark.parametrize("spec,expected", [
    ("m3", "m3"), ("gemini / GEMINI-3-flash-preview", "m3"), ("  Haiku 4.5 Low ", "m6"),
    ("openai/gpt-5.4-nano", "m1"), ("gpt-5.4-nano", "m2"), ("gpt-oss-120b", "m5"),
    ("", "m1"), ("nope", None),
])
def test_the_news_model_names_a_saved_model_by_id_name_or_model(spec, expected):
    assert (news.saved_model(spec, ROWS) or {}).get("id") == expected


def test_the_default_ask_calls_the_saved_model_through_the_structured_helper():
    calls = []

    def call(provider, api_key, model, prompt, output_type, **kw):
        calls.append((provider, model, prompt, kw["system_prompt"]))
        return output_type.model_validate(GOOD)

    out = news.llm("the prompt", system="the rules", model="Haiku 4.5 Low", rows=ROWS, call=call)
    assert out == GOOD and calls == [("claude-cli", "claude-haiku-4-5", "the prompt", "the rules")]
    with pytest.raises(LookupError, match="nope"):
        news.llm("p", system="s", model="nope", rows=ROWS, call=call)
    with pytest.raises(RuntimeError):
        news.llm("p", system="s", model="m6", rows=ROWS, call=lambda *a, **k: None)



class Reply:
    def __init__(self, status, text="", location=None):
        self.status_code, self.text, self.headers = status, text, {"location": location} if location else {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"{self.status_code}")


def test_the_feed_follows_google_to_its_own_form_of_the_address_and_nowhere_else():
    asked = []
    canonical = news.SEARCH + "%22Alan+Able%22+tennis&hl=en-US&gl=US&ceid=US:en"

    def request(url, **kw):
        asked.append((url, kw["allow_redirects"]))
        return Reply(302, location=canonical) if len(asked) == 1 else Reply(200, "<rss/>")

    assert news.http_get(news.SEARCH + "x", request=request) == "<rss/>"
    assert asked == [(news.SEARCH + "x", False), (canonical, False)]
    with pytest.raises(ValueError):
        news.http_get(news.SEARCH + "x", request=lambda url, **kw: Reply(302, location="https://evil.example/rss"))
    with pytest.raises(RuntimeError):
        news.http_get(news.SEARCH + "x", request=lambda url, **kw: Reply(302, location=news.SEARCH + "loop"))
    with pytest.raises(RuntimeError):
        news.http_get(news.SEARCH + "x", request=lambda url, **kw: Reply(503))
