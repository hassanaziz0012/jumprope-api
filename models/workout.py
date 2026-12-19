from sqlalchemy import UniqueConstraint, Column, Integer, String, Float, DateTime, ForeignKey
from sqlalchemy.sql import func
from .base import Base

class Workout(Base):
    __tablename__ = "workout"

    __table_args__ = (UniqueConstraint("uuid", name="uq_workout_uuid"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    sync_id = Column(String, nullable=True, index=True)
    uuid = Column(String, nullable=True)
    user_sync_token = Column(String, ForeignKey("user_profile.sync_token", onupdate="CASCADE"), nullable=False)
    date = Column(DateTime, nullable=False, server_default=func.now())
    duration = Column(Integer, nullable=False)
    total_skips = Column(Integer, nullable=False)
    avg_skips_per_minute = Column(Float, nullable=True)
    trips = Column(Integer, nullable=False, default=0)
    calories = Column(Float, nullable=True)
    heart_rate_avg = Column(Integer, nullable=True)
    heart_rate_max = Column(Integer, nullable=True)
    notes = Column(String, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
