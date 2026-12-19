import json
import logging

from langchain_core.messages import AIMessage
from sqlalchemy import text

import ai.agent
from models.conversation import Conversation, ConversationMessage
from models.user_profile import UserProfile
from models.weekly_digest import WeeklyDigest
from scripts.secure_existing_data import run


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def add_conversation(db, cid, token):
    db.add(Conversation(id=cid, user_sync_token=token, title="t"))
    db.commit()


def stored_key(db, token):
    return db.execute(text("SELECT api_key FROM user_profile WHERE sync_token = :t"), {"t": token}).scalar()


class FakeModel:
    """Asks for one write tool, then records what it was sent."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.sent = []

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, messages):
        self.sent.append(messages)
        return self.responses.pop(0)


def tool_call(name, args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": "1", "type": "tool_call"}])


def test_cannot_delete_or_read_another_users_conversation(client, db, make_user):
    make_user("alice"), make_user("mallory")
    add_conversation(db, "c1", "alice")
    for response in (
        client.delete("/conversations/c1/delete?sync_token=mallory"),
        client.get("/conversations/c1?sync_token=mallory"),
        client.delete("/conversations/missing/delete?sync_token=mallory"),
    ):
        # Not 404: released apps treat any 404 as "account gone" and wipe themselves
        assert response.status_code == 403
    db.expire_all()
    assert db.get(Conversation, "c1")
    assert client.delete("/conversations/c1/delete?sync_token=alice").status_code == 200


def test_ask_agent_cannot_claim_a_conversation(client, db, make_user):
    make_user("alice"), make_user("mallory")
    add_conversation(db, "c1", "alice")
    for cid in ("c1", "made-up-id"):
        response = client.post("/ask-agent", json={"message": "hi", "sync_token": "mallory", "conversation_id": cid})
        assert response.status_code == 403
    db.expire_all()
    assert db.get(Conversation, "c1").user_sync_token == "alice"
    assert db.query(Conversation).count() == 1


def test_token_accepted_in_header_and_in_query(client, db, make_user):
    make_user("alice")
    for path in ("/conversations/", "/weekly-digests"):
        assert client.get(path, headers=bearer("alice")).status_code == 200
        assert client.get(f"{path}?sync_token=alice").status_code == 200
        assert client.get(path).status_code == 401


def test_sync_token_stays_away_from_the_ai_provider_and_logs(client, db, make_user, monkeypatch, capsys, caplog):
    token = "secret-token-123"
    make_user(token, ai_provider="Claude", api_key="sk-test", ai_enabled=True)
    add_conversation(db, "c1", token)
    # History written by the old code
    db.add(ConversationMessage(conversation_id="c1", role="function", tool_results=[
        {"name": "mark_rest_day", "response": {"user_sync_token": token, "date": "2026-01-01"}}
    ]))
    db.commit()
    model = FakeModel([tool_call("create_workout", {"duration": 60, "total_skips": 4321, "notes": "private note"})])
    monkeypatch.setattr(ai.agent, "get_llm", lambda user: model)

    with caplog.at_level(logging.INFO):
        body = client.post("/ask-agent", json={"message": "private question", "sync_token": token, "conversation_id": "c1"}).text

    assert '"total_skips": 4321' in body
    assert token not in body
    assert token not in str(model.sent)
    db.expire_all()
    new = db.query(ConversationMessage).order_by(ConversationMessage.id.desc()).first()
    assert token not in json.dumps(new.tool_results)
    output = capsys.readouterr().out + caplog.text
    for secret in (token, "private note", "private question", "4321", "sk-test"):
        assert secret not in output
    assert token not in client.get("/conversations/c1", headers=bearer(token)).text


def test_model_replies_are_not_logged(client, db, make_user, monkeypatch, capsys, caplog):
    make_user("alice", ai_provider="Claude", api_key="sk-test", ai_enabled=True)
    add_conversation(db, "c1", "alice")
    monkeypatch.setattr(ai.agent, "get_llm", lambda user: FakeModel([AIMessage(content="private reply")]))
    with caplog.at_level(logging.INFO):
        body = client.post("/ask-agent", json={"message": "hi", "sync_token": "alice", "conversation_id": "c1"}).text
    assert "private reply" in body
    assert "private reply" not in capsys.readouterr().out + caplog.text


def test_api_key_is_encrypted_at_rest_and_usable(client, db, make_user):
    make_user("alice")
    profile = {"sync_token": "alice", "name": "A", "ai_provider": "Claude", "api_key": "sk-live-abc"}
    assert client.post("/sync/user", json=profile).status_code == 200
    assert stored_key(db, "alice").startswith("enc:v1:")
    assert "sk-live-abc" not in stored_key(db, "alice")
    db.expire_all()
    assert db.query(UserProfile).one().api_key == "sk-live-abc"


def test_legacy_plain_text_key_still_works(db, make_user):
    make_user("alice")
    db.execute(text("UPDATE user_profile SET api_key = 'sk-old'"))
    db.commit()
    db.expire_all()
    assert db.query(UserProfile).one().api_key == "sk-old"


def test_delete_data_removes_weekly_digests_only_for_that_user(client, db, make_user):
    make_user("alice"), make_user("bob")
    db.add_all([WeeklyDigest(user_sync_token=t, digest="d") for t in ("alice", "bob")])
    db.commit()
    response = client.delete("/sync/delete-user-data", headers=bearer("alice"))
    assert response.json()["statistics"]["weekly_digests_deleted"] == 1
    assert [d.user_sync_token for d in db.query(WeeklyDigest)] == ["bob"]


def test_cleanup_script(db, make_user):
    make_user("alice")
    db.execute(text("UPDATE user_profile SET api_key = 'sk-old'"))
    add_conversation(db, "c1", "alice")
    db.add(ConversationMessage(conversation_id="c1", role="function", content="token alice", tool_results=[
        {"name": "x", "response": {"user_sync_token": "alice", "a": 1}}
    ]))
    db.add_all([WeeklyDigest(user_sync_token=t, digest="d") for t in ("alice", "gone")])
    db.commit()
    expected = {"api_keys_encrypted": 1, "messages_scrubbed": 1, "orphan_digests_deleted": 1}

    assert run(db, apply=False) == expected
    assert stored_key(db, "alice") == "sk-old"
    assert run(db, apply=True) == expected
    db.expire_all()
    assert stored_key(db, "alice").startswith("enc:v1:")
    message = db.query(ConversationMessage).one()
    assert message.tool_results == [{"name": "x", "response": {"a": 1}}]
    assert message.content == "token [redacted]"
    assert [d.user_sync_token for d in db.query(WeeklyDigest)] == ["alice"]
    assert run(db, apply=True) == dict.fromkeys(expected, 0)


def test_without_an_encryption_key_saving_still_works(db, make_user, monkeypatch):
    monkeypatch.delenv("API_KEY_ENCRYPTION_KEY")
    make_user("alice", api_key="sk-new")
    assert stored_key(db, "alice") == "sk-new"
