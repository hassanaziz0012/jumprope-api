import json
from datetime import datetime, timedelta

import pytest
from langchain_core.messages import AIMessage

import ai.agent as agent
from ai.agent import AVAILABLE_MODELS, DEFAULT_MODELS, resolve_model, load_chat_history_for_langchain
from models.conversation import Conversation, ConversationMessage
from models.weekly_digest import WeeklyDigest
from models.workout import Workout


def test_defaults_are_in_available_models():
    assert set(DEFAULT_MODELS) == set(AVAILABLE_MODELS)
    for provider, default in DEFAULT_MODELS.items():
        assert default in AVAILABLE_MODELS[provider]


def test_resolve_model_passes_through_and_maps_legacy():
    assert resolve_model("claude", "claude-opus-5-5") == "claude-opus-5-5"
    assert resolve_model("claude", "claude-3-7-sonnet-latest") == DEFAULT_MODELS["claude"]
    assert resolve_model("gemini", None) == DEFAULT_MODELS["gemini"]


class FakeModel:
    def __init__(self, responses):
        self.responses = list(responses)
        self.seen = []

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, messages):
        self.seen.append(messages)
        return self.responses.pop(0)


def patch_llm(monkeypatch, responses):
    fake = FakeModel(responses)
    monkeypatch.setattr(agent, "get_llm", lambda user: fake)
    return fake


def ai_user(make_user, token="tok", **kw):
    return make_user(token, ai_enabled=True, ai_provider="claude", api_key="k", **kw)


def sse_events(resp):
    return [json.loads(l[6:]) for l in resp.text.split("\n\n") if l.startswith("data: ")]


def test_ai_disabled_returns_403(client, make_user):
    make_user("off", ai_enabled=False)
    for path in ("/ask-agent", "/generate-weekly-digest"):
        r = client.post(path, json={"message": "hi", "sync_token": "off"})
        assert r.status_code == 403
        assert r.json()["detail"] == "AI is disabled for this account"


def test_history_pairs_duplicate_tool_calls_by_id(db, make_user):
    ai_user(make_user)
    conv = Conversation(user_sync_token="tok", title="t")
    db.add(conv)
    db.commit()
    now = datetime.now()
    rows = [
        ConversationMessage(conversation_id=conv.id, role="user", content="hi", created_at=now),
        ConversationMessage(conversation_id=conv.id, role="model", created_at=now + timedelta(seconds=1), tool_calls=[
            {"id": "a", "name": "get_workout_details", "args": {"workout_id": "1"}},
            {"id": "b", "name": "get_workout_details", "args": {"workout_id": "2"}}]),
        ConversationMessage(conversation_id=conv.id, role="function", created_at=now + timedelta(seconds=2), tool_results=[
            {"tool_call_id": "a", "name": "get_workout_details", "response": {"x": 1}},
            {"tool_call_id": "b", "name": "get_workout_details", "response": {"x": 2}}]),
        # legacy rows without ids
        ConversationMessage(conversation_id=conv.id, role="model", created_at=now + timedelta(seconds=3), tool_calls=[
            {"name": "get_goals", "args": {}}, {"name": "get_goals", "args": {}}]),
        ConversationMessage(conversation_id=conv.id, role="function", created_at=now + timedelta(seconds=4), tool_results=[
            {"name": "get_goals", "response": 1}, {"name": "get_goals", "response": 2}]),
    ]
    db.add_all(rows)
    db.commit()
    msgs = load_chat_history_for_langchain(conv, db)
    assert [m.tool_call_id for m in msgs if m.type == "tool"][:2] == ["a", "b"]
    legacy_ids = [m.tool_call_id for m in msgs if m.type == "tool"][2:]
    assert len(set(legacy_ids)) == 2
    call_ids = [tc["id"] for tc in msgs[-3].tool_calls]
    assert legacy_ids == call_ids


def test_write_tool_pending_then_decision_applied(client, db, make_user, monkeypatch):
    ai_user(make_user)
    call = AIMessage(content="", tool_calls=[{"name": "mark_rest_day", "args": {"date": "2026-12-19"}, "id": "call_1", "type": "tool_call"}])
    fake = patch_llm(monkeypatch, [AIMessage(content="Title"), call, AIMessage(content="Noted.")])

    r = client.post("/ask-agent", json={"message": "rest today", "sync_token": "tok"})
    events = sse_events(r)
    tc = next(e for e in events if e["type"] == "tool_call")
    tr = next(e for e in events if e["type"] == "tool_result")
    assert tc["tool_call_id"] == tr["tool_call_id"] == "call_1"
    assert tr["result"]["status"] == "pending_approval" and tr["result"]["date"] == "2026-12-19"
    conv_id = next(e for e in events if e["type"] == "conversation_id")["id"]
    assert events[-1]["type"] == "close"

    r = client.post("/ask-agent", json={
        "message": "", "sync_token": "tok", "conversation_id": conv_id, "continue_conversation": True,
        "tool_decisions": [{"tool_call_id": "call_1", "approved": False}]})
    assert sse_events(r)[-1] == {"type": "final_response", "text": "Noted."}
    tool_msg = [m for m in fake.seen[-1] if m.type == "tool"][0]
    assert json.loads(tool_msg.content)["status"] == "rejected"


def test_error_message_is_friendly(client, make_user, monkeypatch):
    ai_user(make_user)

    class Boom:
        def bind_tools(self, t):
            return self

        async def ainvoke(self, m):
            raise RuntimeError("secret internal sk-12345 detail")

    monkeypatch.setattr(agent, "get_llm", lambda u: Boom())
    r = client.post("/ask-agent", json={"message": "hi", "sync_token": "tok"})
    err = next(e for e in sse_events(r) if e["type"] == "error")
    assert "sk-12345" not in err["message"]


def test_digest_one_per_day_and_no_junk_conversation(client, db, make_user, monkeypatch):
    ai_user(make_user)
    patch_llm(monkeypatch, [AIMessage(content="Great week")])
    r = client.post("/generate-weekly-digest", json={"sync_token": "tok", "timezone": "America/New_York"})
    assert sse_events(r)[-1]["type"] == "final_response"
    assert db.query(Conversation).count() == 0
    assert db.query(WeeklyDigest).count() == 1
    r = client.post("/generate-weekly-digest", json={"sync_token": "tok"})
    assert r.status_code == 429
    assert r.json()["detail"] == "You can generate one digest per day."


def test_failed_digest_does_not_consume_allowance(client, db, make_user, monkeypatch):
    ai_user(make_user)

    class Boom:
        def bind_tools(self, t):
            return self

        async def ainvoke(self, m):
            raise RuntimeError("down")

    monkeypatch.setattr(agent, "get_llm", lambda u: Boom())
    client.post("/generate-weekly-digest", json={"sync_token": "tok"})
    assert db.query(Conversation).count() == 0
    assert db.query(WeeklyDigest).count() == 0
    patch_llm(monkeypatch, [AIMessage(content="ok")])
    r = client.post("/generate-weekly-digest", json={"sync_token": "tok"})
    assert r.status_code == 200


def test_goal_progress_units(db, make_user, monkeypatch):
    from ai import functions
    from models.goal import Goal
    ai_user(make_user)
    now = datetime.now()
    db.add(Workout(user_sync_token="tok", sync_id="w1", date=now, duration=1800, total_skips=100, avg_skips_per_minute=120, trips=0))
    db.add(Goal(user_sync_token="tok", sync_id="g1", weekly_duration=60, skip_rate_goal=150))
    db.commit()
    out = functions.get_goals("tok", "UTC")["goals"][0]
    assert out["weekly_duration"]["current"] == 30.0
    assert out["weekly_duration"]["progress_percentage"] == 50
    assert out["skip_rate_goal"]["current"] == 120


def test_chart_7d_returns_seven_days(db, make_user):
    from ai import functions
    ai_user(make_user)
    today = functions.local_today("UTC")
    for i in range(10):
        db.add(Workout(user_sync_token="tok", sync_id=f"w{i}", date=datetime.combine(today - timedelta(days=i), datetime.min.time()), duration=60, total_skips=10, trips=0))
    db.commit()
    out = functions.get_chart_data("tok", "totalSkips", "bar", "7d", "UTC")
    assert len(out["data"]) == 7
