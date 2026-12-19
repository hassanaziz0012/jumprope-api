from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from database import get_db

from models.user_profile import UserProfile
from models.workout import Workout
from models.goal import Goal
from models.rest_day import RestDay
from models.chart import Chart
from models.conversation import Conversation, ConversationMessage

from schemas import (
    SyncWorkoutsRequest,
    SyncGoalsRequest,
    SyncRestDaysRequest,
    SyncChartsRequest,
    SyncDeletionsRequest,
    UserProfileSchema
)
from models.weekly_digest import WeeklyDigest
from auth_token import get_sync_token
from utils import sync_user_profile, logger, get_obj_hash, upsert_record

router = APIRouter()

@router.post("/workouts")
def sync_workouts(request: SyncWorkoutsRequest, db: Session = Depends(get_db)):
    logger.info("Received sync workouts request")
    user = sync_user_profile(db, request.user)
    
    for item in request.data:
        upsert_record(db, Workout, user, item)

    db.commit()
    
    return {"status": "success"}

@router.post("/goals")
def sync_goals(request: SyncGoalsRequest, db: Session = Depends(get_db)):
    logger.info("Received sync goals request")
    user = sync_user_profile(db, request.user)
    
    for item in request.data:
        upsert_record(db, Goal, user, item)

    db.commit()
    
    return {"status": "success"}

@router.post("/rest-days")
def sync_rest_days(request: SyncRestDaysRequest, db: Session = Depends(get_db)):
    logger.info("Received sync rest-days request")
    user = sync_user_profile(db, request.user)
    
    # The app sends rest days as dates with no id, so a user's date is the identity
    dates = {rd_data.date for rd_data in request.data}
    existing = {
        row.date for row in db.query(RestDay.date).filter(
            RestDay.user_sync_token == user.sync_token,
            RestDay.date.in_(dates)
        )
    }
    for date in sorted(dates - existing):
        db.add(RestDay(date=date, user_sync_token=user.sync_token, sync_id=get_obj_hash(user.sync_token, date)))

    db.commit()
    
    return {"status": "success"}

@router.post("/charts")
def sync_charts(request: SyncChartsRequest, db: Session = Depends(get_db)):
    logger.info("Received sync charts request")
    user = sync_user_profile(db, request.user)
    
    for item in request.data:
        upsert_record(db, Chart, user, item)

    db.commit()
    
    return {"status": "success"}

@router.post("/user")
def sync_user(request: UserProfileSchema, db: Session = Depends(get_db)):
    logger.info("Received sync user request")
    user = sync_user_profile(db, request)
    return {"status": "success"}

@router.post("/deletions")
def sync_deletions(
    request: SyncDeletionsRequest,
    sync_token: str = Depends(get_sync_token),
    db: Session = Depends(get_db),
):
    """Removes the server copies of records deleted on the phone. Safe to repeat."""
    logger.info("Received sync deletions request")
    if not db.query(UserProfile.id).filter(UserProfile.sync_token == sync_token).first():
        raise HTTPException(status_code=404, detail="User account not found")

    def by_ids_or_uuids(model, local_ids, uuids):
        hashes = [get_obj_hash(sync_token, i) for i in local_ids]
        return model.sync_id.in_(hashes) | model.uuid.in_(uuids)

    # The owner filter is what stops one account deleting another's rows
    for model, condition in (
        (Workout, by_ids_or_uuids(Workout, request.workouts, request.workout_uuids)),
        (Chart, by_ids_or_uuids(Chart, request.charts, request.chart_uuids)),
        (RestDay, RestDay.date.in_(request.rest_days)),
    ):
        db.query(model).filter(
            model.user_sync_token == sync_token, condition
        ).delete(synchronize_session=False)

    db.commit()

    return {"status": "success"}

@router.delete("/delete-user-data")
def delete_user_data(sync_token: str = Depends(get_sync_token), db: Session = Depends(get_db)):
    logger.info("Received delete user data request")
    user = db.query(UserProfile).filter(UserProfile.sync_token == sync_token).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
        
    stats = {
        "workouts_deleted": 0,
        "rest_days_deleted": 0,
        "goals_deleted": 0,
        "charts_deleted": 0,
        "conversation_messages_deleted": 0,
        "conversations_deleted": 0,
        "weekly_digests_deleted": 0,
        "user_profile_deleted": 0
    }
    
    stats["workouts_deleted"] = db.query(Workout).filter(Workout.user_sync_token == user.sync_token).delete()
    stats["rest_days_deleted"] = db.query(RestDay).filter(RestDay.user_sync_token == user.sync_token).delete()
    stats["goals_deleted"] = db.query(Goal).filter(Goal.user_sync_token == user.sync_token).delete()
    stats["charts_deleted"] = db.query(Chart).filter(Chart.user_sync_token == user.sync_token).delete()
    
    stats["weekly_digests_deleted"] = db.query(WeeklyDigest).filter(WeeklyDigest.user_sync_token == user.sync_token).delete()
    
    conversation_ids = [c.id for c in db.query(Conversation).filter(Conversation.user_sync_token == user.sync_token).all()]
    if conversation_ids:
        stats["conversation_messages_deleted"] = db.query(ConversationMessage).filter(ConversationMessage.conversation_id.in_(conversation_ids)).delete(synchronize_session=False)
        
    stats["conversations_deleted"] = db.query(Conversation).filter(Conversation.user_sync_token == user.sync_token).delete()
    stats["user_profile_deleted"] = db.query(UserProfile).filter(UserProfile.id == user.id).delete()
    
    db.commit()
    
    return {
        "status": "success",
        "message": "User data successfully deleted",
        "statistics": stats
    }
