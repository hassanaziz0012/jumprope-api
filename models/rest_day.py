from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.sql import func
from .base import Base

class RestDay(Base):
    __tablename__ = "rest_days"
    __table_args__ = (
        UniqueConstraint("user_sync_token", "date", name="uq_rest_days_user_sync_token_date"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    sync_id = Column(String, nullable=True)
    user_sync_token = Column(String, ForeignKey("user_profile.sync_token", onupdate="CASCADE"), nullable=False)
    date = Column(String, nullable=False)
    created_at = Column(DateTime, server_default=func.now())
