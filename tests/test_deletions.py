from models.chart import Chart
from models.rest_day import RestDay
from models.workout import Workout


def user(token):
    return {"sync_token": token, "name": token}


def upload(client, token):
    # Same bodies as app 3.0.x
    workout = {"id": 1, "date": "2026-01-01T10:00:00", "duration": 60, "total_skips": 100}
    chart = {"id": 1, "metric": "trips", "time_range": "7d", "type": "bar"}
    for path, data in (
        ("workouts", [workout, {**workout, "id": 2}]),
        ("charts", [chart]),
        ("rest-days", [{"date": "2026-01-02"}]),
    ):
        assert client.post(f"/sync/{path}", json={"user": user(token), "data": data}).status_code == 200


def delete(client, token, **body):
    return client.post("/sync/deletions", json=body, headers={"Authorization": f"Bearer {token}"})


def counts(db, token):
    db.expire_all()
    return tuple(db.query(m).filter(m.user_sync_token == token).count() for m in (Workout, Chart, RestDay))


def test_deletes_only_the_callers_records(client, db, make_user):
    make_user("alice"), make_user("bob")
    upload(client, "alice"), upload(client, "bob")

    # Both users have the same local ids and rest day date
    response = delete(client, "alice", workouts=[1], charts=[1], rest_days=["2026-01-02"])

    assert response.status_code == 200
    assert counts(db, "alice") == (1, 0, 0)
    assert counts(db, "bob") == (2, 1, 1)


def test_repeating_and_unknown_records_are_fine(client, db, make_user):
    make_user("alice")
    upload(client, "alice")

    for _ in range(2):
        assert delete(client, "alice", workouts=[1, 99], rest_days=["1999-01-01"]).status_code == 200
    assert delete(client, "alice").status_code == 200

    assert counts(db, "alice") == (1, 1, 1)


def test_deleted_rest_day_can_be_created_again(client, db, make_user):
    make_user("alice")
    upload(client, "alice")

    delete(client, "alice", rest_days=["2026-01-02"])
    upload(client, "alice")

    assert counts(db, "alice") == (2, 1, 1)


def test_needs_a_known_account(client, db, make_user):
    make_user("alice")
    upload(client, "alice")

    assert client.post("/sync/deletions", json={"workouts": [1]}).status_code == 401
    assert delete(client, "nobody", workouts=[1]).status_code == 404
    assert counts(db, "alice") == (2, 1, 1)
