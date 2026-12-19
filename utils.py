import hashlib
from sqlalchemy.orm import Session
from models.user_profile import UserProfile
import logging

import sys

def setup_logger():
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)
    # These log request URLs at INFO
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    
    # Configure standard console logging to stdout
    if not any(isinstance(h, logging.StreamHandler) for h in logger.handlers):
        handler = logging.StreamHandler(sys.stdout)
        formatter = logging.Formatter('[%(asctime)s] %(levelname)s in %(module)s: %(message)s')
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        
    return logger

logger = setup_logger()

from fastapi import HTTPException

# The only profile fields /sync/* may write. Email, password and sync_token are
# account credentials and never change through sync.
SYNCABLE_PROFILE_FIELDS = ("name", "image", "ai_enabled", "api_key", "ai_provider", "ai_model")

def sync_user_profile(db: Session, user_data):
    user = db.query(UserProfile).filter(UserProfile.sync_token == user_data.sync_token).first()
    if not user:
        raise HTTPException(status_code=404, detail="User account not found")
    # Only fields the client actually sent, so a data sync without api_key doesn't wipe it
    sent = user_data.model_fields_set
    for key in SYNCABLE_PROFILE_FIELDS:
        if key in sent:
            setattr(user, key, getattr(user_data, key))
    db.commit()
    db.refresh(user)
    return user

def get_obj_hash(sync_token: str, local_id: int | str) -> str:
    hash_input = f"{sync_token}{local_id}"
    return hashlib.sha256(hash_input.encode('utf-8')).hexdigest()

def upsert_record(db: Session, model, user, data):
    """Creates or updates one synced workout/goal/chart.

    Identity is the client `uuid` when sent. Rows synced earlier by an app that had no
    uuid are matched by the legacy hash(sync_token + local id) and get the uuid attached.
    Old app versions (no uuid) use the legacy hash alone.
    """
    values = data.model_dump()
    local_id = values.pop('id', None)
    uuid_value = values.pop('uuid', None)
    legacy_hash = get_obj_hash(user.sync_token, local_id)

    row = None
    if uuid_value:
        row = db.query(model).filter(model.uuid == uuid_value).first()
        if row is not None and row.user_sync_token != user.sync_token:
            return None  # uuid belongs to another account; never touch it
        if row is None:
            row = db.query(model).filter(
                model.sync_id == legacy_hash,
                model.user_sync_token == user.sync_token,
                model.uuid.is_(None),
            ).first()
            if row is not None:
                row.uuid = uuid_value
    else:
        row = db.query(model).filter(
            model.sync_id == legacy_hash, model.user_sync_token == user.sync_token
        ).first()

    if row is not None:
        for key, value in values.items():
            setattr(row, key, value)
        return row

    # New uuid rows get a uuid-based sync_id so they can't collide with another install's local ids
    sync_id = f"uuid:{uuid_value}" if uuid_value else legacy_hash
    row = model(**values, user_sync_token=user.sync_token, sync_id=sync_id, uuid=uuid_value)
    db.add(row)
    db.flush()
    return row
