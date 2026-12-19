from models.goal import Goal
from models.user_profile import UserProfile
from models.workout import Workout

W = {"date": "2026-01-01T10:00:00", "duration": 60, "total_skips": 100}


def signup(client, email="a@x.com", pw="password1", **extra):
    r = client.post("/auth/signup", json={"name": "A", "email": email, "password": pw, **extra})
    assert r.status_code == 200, r.text
    return r.json()["sync_token"]


def post(client, path, token, data, **user):
    return client.post(f"/sync/{path}", json={"user": {"sync_token": token, "name": "A", **user}, "data": data})


def test_signup_ignores_client_token(client):
    assert signup(client, sync_token="weak") != "weak"


def test_sync_never_overwrites_email_or_token(client, db):
    token = signup(client)
    assert post(client, "workouts", token, [], email="evil@x.com").status_code == 200
    assert client.post("/sync/user", json={"sync_token": token, "name": "New", "email": None}).status_code == 200
    db.expire_all()
    u = db.query(UserProfile).one()
    assert u.email == "a@x.com" and u.name == "New"


def test_data_sync_without_api_key_keeps_key(client, db):
    token = signup(client)
    client.post("/sync/user", json={"sync_token": token, "name": "A", "api_key": "sk-1"})
    post(client, "workouts", token, [])
    db.expire_all()
    assert db.query(UserProfile).one().api_key == "sk-1"


def test_duplicate_email_case_rejected(client):
    signup(client)
    r = client.post("/auth/signup", json={"name": "B", "email": "A@X.com", "password": "password1"})
    assert r.status_code == 400


def test_uuid_identity_two_installs_do_not_overwrite(client, db):
    token = signup(client)
    post(client, "workouts", token, [{**W, "id": 1, "uuid": "u-old"}])
    post(client, "workouts", token, [{**W, "id": 1, "uuid": "u-new", "duration": 99}])
    db.expire_all()
    assert sorted(w.duration for w in db.query(Workout)) == [60, 99]
    # Re-sync updates in place
    post(client, "workouts", token, [{**W, "id": 1, "uuid": "u-old", "duration": 61}])
    db.expire_all()
    assert sorted(w.duration for w in db.query(Workout)) == [61, 99]


def test_legacy_row_gets_uuid_attached(client, db):
    token = signup(client)
    post(client, "workouts", token, [{**W, "id": 7}])  # old app, no uuid
    post(client, "workouts", token, [{**W, "id": 7, "uuid": "u-1", "duration": 70}])
    db.expire_all()
    rows = db.query(Workout).all()
    assert len(rows) == 1 and rows[0].uuid == "u-1" and rows[0].duration == 70


def test_goals_uuid_and_other_users_uuid_untouched(client, db):
    t1, t2 = signup(client), signup(client, "b@x.com")
    post(client, "goals", t1, [{"id": 1, "uuid": "g-1", "daily_skips": 5}])
    post(client, "goals", t2, [{"id": 1, "uuid": "g-1", "daily_skips": 9}])
    db.expire_all()
    g = db.query(Goal).one()
    assert g.user_sync_token == t1 and g.daily_skips == 5


def test_delete_by_uuid(client, db):
    token = signup(client)
    post(client, "workouts", token, [{**W, "id": 1, "uuid": "u-1"}, {**W, "id": 1, "uuid": "u-2"}])
    r = client.post("/sync/deletions", json={"workout_uuids": ["u-1"]}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    db.expire_all()
    assert [w.uuid for w in db.query(Workout)] == ["u-2"]


def test_change_password_rotates_token(client, db):
    token = signup(client)
    r = client.post("/auth/change-password", json={"email": "a@x.com", "current_password": "password1", "new_password": "password2"})
    assert r.status_code == 200
    new = r.json()["sync_token"]
    assert new != token
    r = client.post("/auth/signin", json={"email": "a@x.com", "password": "password2"})
    assert r.json()["sync_token"] == new
    assert post(client, "workouts", token, []).status_code == 404


def test_signin_rate_limited_per_email(client):
    signup(client)
    bad = {"email": "a@x.com", "password": "nope"}
    for _ in range(10):
        assert client.post("/auth/signin", json=bad).status_code == 401
    r = client.post("/auth/signin", json=bad)
    assert r.status_code == 429 and r.json()["detail"] == "Too many attempts. Try again later."
    # Even the right password is blocked while limited
    assert client.post("/auth/signin", json={"email": "a@x.com", "password": "password1"}).status_code == 429


def test_signin_rate_limited_per_ip(client):
    h = {"X-Forwarded-For": "9.9.9.9, 1.1.1.1"}
    for i in range(30):
        assert client.post("/auth/signin", json={"email": f"u{i}@x.com", "password": "x"}, headers=h).status_code == 401
    assert client.post("/auth/signin", json={"email": "z@x.com", "password": "x"}, headers=h).status_code == 429
    other = {"X-Forwarded-For": "8.8.8.8"}
    assert client.post("/auth/signin", json={"email": "z@x.com", "password": "x"}, headers=other).status_code == 401


def test_change_password_rate_limited(client):
    signup(client)
    body = {"email": "a@x.com", "current_password": "bad", "new_password": "password2"}
    for _ in range(10):
        assert client.post("/auth/change-password", json=body).status_code == 401
    assert client.post("/auth/change-password", json=body).status_code == 429
