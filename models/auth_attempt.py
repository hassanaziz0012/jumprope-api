from sqlalchemy import Column, Integer, String, DateTime
from datetime import datetime, timezone
from .base import Base


class AuthAttempt(Base):
    """A failed sign-in or password-change attempt, used for rate limiting."""
    __tablename__ = "auth_attempt"

    id = Column(Integer, primary_key=True, autoincrement=True)
    # "email:<lowercased email>" or "ip:<address>"
    key = Column(String, nullable=False, index=True)
    created_at = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None), index=True)
