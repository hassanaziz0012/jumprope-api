"""One-off cleanup of rows written before the security fixes. Safe to re-run.

    DATABASE_URL=... API_KEY_ENCRYPTION_KEY=... python -m scripts.secure_existing_data [--apply]

Without --apply it only counts. With --apply it encrypts plain text API keys,
removes sync tokens from stored chat history, and deletes weekly digests left
behind by deleted accounts.
"""
import sys

from sqlalchemy import text

from database import SessionLocal
from models.conversation import Conversation, ConversationMessage
from models.user_profile import UserProfile
from models.weekly_digest import WeeklyDigest
from secure import ENCRYPTED_PREFIX, encrypt, scrub


def run(db, apply: bool) -> dict:
    counts = {"api_keys_encrypted": 0, "messages_scrubbed": 0, "orphan_digests_deleted": 0}

    # Raw SQL, so the stored value is seen rather than the decrypted one.
    rows = db.execute(text("SELECT id, api_key FROM user_profile WHERE api_key IS NOT NULL AND api_key <> ''")).all()
    for user_id, value in rows:
        if value.startswith(ENCRYPTED_PREFIX):
            continue
        counts["api_keys_encrypted"] += 1
        if apply:
            db.execute(
                text("UPDATE user_profile SET api_key = :value WHERE id = :id"),
                {"value": encrypt(value), "id": user_id},
            )

    messages = db.query(ConversationMessage, Conversation.user_sync_token).join(Conversation)
    for message, token in messages.yield_per(500):
        changed = False
        for field in ("content", "tool_calls", "tool_results"):
            old = getattr(message, field)
            new = scrub(old, token)
            if new != old:
                changed = True
                if apply:
                    setattr(message, field, new)
        counts["messages_scrubbed"] += changed

    orphans = db.query(WeeklyDigest).filter(
        ~WeeklyDigest.user_sync_token.in_(
            db.query(UserProfile.sync_token).filter(UserProfile.sync_token.isnot(None))
        )
    )
    counts["orphan_digests_deleted"] = orphans.count()
    if apply:
        orphans.delete(synchronize_session=False)
        db.commit()
    else:
        db.rollback()
    return counts


if __name__ == "__main__":
    applying = "--apply" in sys.argv
    with SessionLocal() as session:
        print("applied" if applying else "dry run", run(session, applying))
