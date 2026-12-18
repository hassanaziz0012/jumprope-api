import pytest

from models.rest_day import RestDay


def sync(client, token, *dates):
    # Same body as app 3.0.x: rest days carry a date and no id
    return client.post("/sync/rest-days", json={
        "user": {"sync_token": token, "name": token},
        "data": [{"date": d} for d in dates],
    })


def rows(db):
    db.expire_all()
    return sorted((r.user_sync_token, r.date) for r in db.query(RestDay).all())


def test_two_users_can_rest_on_the_same_date(client, db, make_user):
    make_user("alice")
    make_user("bob")

    assert sync(client, "alice", "2026-01-01").status_code == 200
    assert sync(client, "bob", "2026-01-01").status_code == 200

    assert rows(db) == [("alice", "2026-01-01"), ("bob", "2026-01-01")]


def test_resync_and_repeated_dates_do_not_duplicate(client, db, make_user):
    make_user("alice")

    assert sync(client, "alice", "2026-01-01", "2026-01-01").status_code == 200
    assert sync(client, "alice", "2026-01-01", "2026-01-02").status_code == 200

    assert rows(db) == [("alice", "2026-01-01"), ("alice", "2026-01-02")]
