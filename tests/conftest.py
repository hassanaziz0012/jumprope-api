import os
import sys

from cryptography.fernet import Fernet

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
# Set before the app is imported. load_dotenv() does not override these.
os.environ["DATABASE_URL"] = "sqlite:////tmp/jumprope-test-%d.db" % os.getpid()
os.environ["API_KEY_ENCRYPTION_KEY"] = Fernet.generate_key().decode()

import pytest
from fastapi.testclient import TestClient

from app import app
from database import SessionLocal, engine
from models.base import Base
import models.chart, models.conversation, models.goal, models.rest_day  # noqa: E401,F401
import models.user_profile, models.weekly_digest, models.workout, models.auth_attempt  # noqa: E401,F401


@pytest.fixture
def db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture
def client(db):
    return TestClient(app)


@pytest.fixture
def make_user(db):
    def make(token, **fields):
        user = models.user_profile.UserProfile(sync_token=token, name=token, **fields)
        db.add(user)
        db.commit()
        return user

    return make
