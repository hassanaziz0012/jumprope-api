import json
import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
from typing import List, Optional
from database import get_db
from ai.agent import ask_agent, get_or_create_conversation, friendly_error, AVAILABLE_MODELS
from ai.functions import resolve_tz
from ai.prompts import WEEKLY_DIGEST_PROMPT
from models.user_profile import UserProfile
from models.weekly_digest import WeeklyDigest
from models.conversation import Conversation
from auth_token import get_sync_token
from utils import logger

router = APIRouter()

@router.get("/models/available")
async def get_available_models():
    return AVAILABLE_MODELS

class ToolDecision(BaseModel):
    tool_call_id: str
    approved: bool

class AskAgentRequest(BaseModel):
    message: str
    conversation_id: Optional[str] = None
    sync_token: str
    continue_conversation: Optional[bool] = False
    tool_decisions: Optional[List[ToolDecision]] = None
    timezone: Optional[str] = None

def sse(event: dict) -> str:
    return f"data: {json.dumps(event)}\n\n"

def day_start_utc(tz_name: Optional[str]) -> datetime:
    """Start of the user's current day, as a naive UTC datetime (how created_at is stored)."""
    now_local = datetime.now(resolve_tz(tz_name))
    start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    return start_local.astimezone(timezone.utc).replace(tzinfo=None)

def get_ai_user(db: Session, sync_token: str) -> UserProfile:
    user = db.query(UserProfile).filter(UserProfile.sync_token == sync_token).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if not user.ai_enabled:
        raise HTTPException(status_code=403, detail="AI is disabled for this account")
    return user

@router.post("/ask-agent")
async def ask_agent_endpoint(request: AskAgentRequest, db: Session = Depends(get_db)):
    logger.info("Received ask-agent request")
    user = get_ai_user(db, request.sync_token)

    if request.conversation_id:
        owned = db.query(Conversation.id).filter(
            Conversation.id == request.conversation_id,
            Conversation.user_sync_token == user.sync_token
        ).first()
        if not owned:
            raise HTTPException(status_code=403, detail="Conversation not found or unauthorized")
    else:
        daily_conversations_count = (
            db.query(Conversation)
            .filter(
                Conversation.user_sync_token == user.sync_token,
                Conversation.created_at >= day_start_utc(request.timezone)
            )
            .count()
        )
        if daily_conversations_count >= 3:
            raise HTTPException(status_code=429, detail="Daily conversation limit reached. You can only create 3 conversations per day.")

    decisions = [d.model_dump() for d in request.tool_decisions] if request.tool_decisions else None

    async def event_generator():
        try:
            if not request.conversation_id:
                yield sse({'type': 'status', 'message': 'Generating conversation...'})

            conversation = await get_or_create_conversation(request.message, user, request.conversation_id, db)
            yield sse({'type': 'conversation_id', 'id': conversation.id, 'title': conversation.title})

            async for event in ask_agent(
                message=request.message,
                user=user,
                conversation=conversation,
                db=db,
                continue_conversation=request.continue_conversation,
                tool_decisions=decisions,
                tz=request.timezone,
            ):
                yield sse(event)
        except Exception as e:
            logger.error(f"Error generating response: {type(e).__name__}")
            yield sse({'type': 'error', 'message': friendly_error(e)})

    return StreamingResponse(event_generator(), media_type="text/event-stream")

class GenerateWeeklyDigestRequest(BaseModel):
    sync_token: str
    timezone: Optional[str] = None

@router.post("/generate-weekly-digest")
async def generate_weekly_digest(request: GenerateWeeklyDigestRequest, db: Session = Depends(get_db)):
    logger.info("Received generate-weekly-digest request")
    user = get_ai_user(db, request.sync_token)

    # One digest per user per (user-local) day. Only successful digests are stored, so a failed
    # attempt does not use up the allowance.
    digests_today = db.query(WeeklyDigest).filter(
        WeeklyDigest.user_sync_token == user.sync_token,
        WeeklyDigest.created_at >= day_start_utc(request.timezone)
    ).count()
    if digests_today >= 1:
        raise HTTPException(status_code=429, detail="You can generate one digest per day.")

    async def event_generator():
        try:
            yield sse({'type': 'status', 'message': 'Generating digest...'})

            today = datetime.now(resolve_tz(request.timezone)).strftime("%Y-%m-%d")
            message = WEEKLY_DIGEST_PROMPT.replace("{{current_date}}", today)
            # Transient conversation: never persisted, so it can't appear in the chat list or
            # count toward the daily chat limit. Passing db=None skips message persistence.
            conversation = Conversation(id=str(uuid.uuid4()), title="Weekly Digest", user_sync_token=user.sync_token)

            final_response_text = ""
            async for event in ask_agent(
                message=message,
                user=user,
                conversation=conversation,
                db=None,
                continue_conversation=False,
                tz=request.timezone,
            ):
                if event["type"] == "final_response":
                    final_response_text = event.get("text", "")
                yield sse(event)

            if final_response_text:
                db.add(WeeklyDigest(user_sync_token=user.sync_token, digest=final_response_text))
                db.commit()
        except Exception as e:
            logger.error(f"Error generating response: {type(e).__name__}")
            yield sse({'type': 'error', 'message': friendly_error(e)})

    return StreamingResponse(event_generator(), media_type="text/event-stream")

@router.get("/weekly-digests")
async def get_weekly_digests(sync_token: str = Depends(get_sync_token), db: Session = Depends(get_db)):
    logger.info("Received get-weekly-digests request")
    
    # Verify user ownership and fetch digests
    digests = (
        db.query(WeeklyDigest.created_at, WeeklyDigest.digest)
        .filter(WeeklyDigest.user_sync_token == sync_token)
        .order_by(WeeklyDigest.created_at.desc())
        .all()
    )
    
    # Format response as a list of dictionaries
    return [{"created_at": d.created_at, "digest": d.digest} for d in digests]
