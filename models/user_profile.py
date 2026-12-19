from sqlalchemy import Column, Integer, String, Boolean, DateTime, Index, text
from sqlalchemy.sql import func
from .base import Base
from secure import EncryptedString

class UserProfile(Base):
    __tablename__ = "user_profile"

    __table_args__ = (Index("ix_user_profile_email_lower", text("lower(email)"), unique=True),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    sync_id = Column(String, nullable=True)
    sync_token = Column(String, unique=True, index=True, nullable=True)
    name = Column(String, nullable=False)
    email = Column(String, nullable=True)
    image = Column(String, nullable=True)
    ai_enabled = Column(Boolean, default=False)
    api_key = Column(EncryptedString, nullable=True)
    ai_provider = Column(String, nullable=True)
    ai_model = Column(String, nullable=True)
    password_hash = Column(String, nullable=True)
    password_salt = Column(String, nullable=True)
    created_at = Column(DateTime, server_default=func.now())
