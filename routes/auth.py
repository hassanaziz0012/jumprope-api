import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session
from database import get_db
from models.user_profile import UserProfile
from models.weekly_digest import WeeklyDigest
from models.auth_attempt import AuthAttempt
from schemas import SignUpRequest, SignInRequest, ChangePasswordRequest, AuthResponse, ChangePasswordResponse
from utils import logger

router = APIRouter()

ATTEMPT_WINDOW = timedelta(minutes=15)
MAX_FAILED_PER_EMAIL = 10
MAX_FAILED_PER_IP = 30
TOO_MANY = "Too many attempts. Try again later."


def client_ip(request: Request) -> str:
    """Caller IP: Vercel's forwarded headers first, then the socket address."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded.strip():
        return forwarded.split(",")[0].strip()
    real = request.headers.get("x-real-ip", "").strip()
    if real:
        return real
    return request.client.host if request.client else "unknown"


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def check_rate_limit(db: Session, email: str, ip: str) -> None:
    """Raises 429 when this email or IP has too many recent failed attempts."""
    since = _now() - ATTEMPT_WINDOW
    db.query(AuthAttempt).filter(AuthAttempt.created_at < since).delete(synchronize_session=False)
    db.commit()
    for key, limit in ((f"email:{email}", MAX_FAILED_PER_EMAIL), (f"ip:{ip}", MAX_FAILED_PER_IP)):
        count = db.query(AuthAttempt).filter(AuthAttempt.key == key, AuthAttempt.created_at >= since).count()
        if count >= limit:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=TOO_MANY)


def record_failure(db: Session, email: str, ip: str) -> None:
    db.add(AuthAttempt(key=f"email:{email}"))
    db.add(AuthAttempt(key=f"ip:{ip}"))
    db.commit()


def clear_email_failures(db: Session, email: str) -> None:
    db.query(AuthAttempt).filter(AuthAttempt.key == f"email:{email}").delete(synchronize_session=False)
    db.commit()

def hash_password(password: str, salt_hex: str = None) -> tuple[str, str]:
    """
    Hashes password using scrypt with a unique 16-byte salt per user.
    Returns (hash_hex, salt_hex).
    """
    if not salt_hex:
        salt_bytes = secrets.token_bytes(16)
        salt_hex = salt_bytes.hex()
    else:
        salt_bytes = bytes.fromhex(salt_hex)
        
    key = hashlib.scrypt(
        password.encode('utf-8'),
        salt=salt_bytes,
        n=16384,
        r=8,
        p=1,
        dklen=32
    )
    return key.hex(), salt_hex

def verify_password(password: str, stored_hash_hex: str, stored_salt_hex: str) -> bool:
    """
    Verifies a raw password against stored scrypt hash and salt in constant time.
    """
    if not stored_hash_hex or not stored_salt_hex:
        return False
    computed_hash_hex, _ = hash_password(password, stored_salt_hex)
    return hmac.compare_digest(computed_hash_hex, stored_hash_hex)

@router.post("/signup", response_model=AuthResponse)
def sign_up(request: SignUpRequest, db: Session = Depends(get_db)):
    email_clean = request.email.strip().lower()
    if not email_clean:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email address is required."
        )

    if len(request.password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 8 characters long."
        )

    # Check if account already exists with this email
    existing_user = db.query(UserProfile).filter(UserProfile.email == email_clean).first()
    if existing_user:
        logger.info("Sign up failed: email already registered.")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An account with this email address already exists. Please sign in instead."
        )

    # Hash password with a fresh random salt
    pwd_hash, pwd_salt = hash_password(request.password)
    # Always server-generated; a token sent by old app versions is ignored
    sync_token = str(uuid.uuid4())

    new_user = UserProfile(
        name=request.name.strip(),
        email=email_clean,
        password_hash=pwd_hash,
        password_salt=pwd_salt,
        sync_token=sync_token,
        ai_enabled=request.ai_enabled or False,
    )

    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    logger.info(f"User signed up successfully: user {new_user.id}")

    return AuthResponse(
        status="success",
        sync_token=new_user.sync_token,
        name=new_user.name,
        email=new_user.email,
        ai_enabled=new_user.ai_enabled,
    )

@router.post("/signin", response_model=AuthResponse)
def sign_in(request: SignInRequest, http_request: Request, db: Session = Depends(get_db)):
    email_clean = request.email.strip().lower()
    if not email_clean or not request.password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email and password are required."
        )

    ip = client_ip(http_request)
    check_rate_limit(db, email_clean, ip)

    user = db.query(UserProfile).filter(UserProfile.email == email_clean).first()
    if not user or not user.password_hash or not user.password_salt:
        record_failure(db, email_clean, ip)
        logger.info("Sign in attempt failed: unknown account.")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password."
        )

    if not verify_password(request.password, user.password_hash, user.password_salt):
        record_failure(db, email_clean, ip)
        logger.info(f"Sign in attempt failed (invalid password) for user {user.id}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password."
        )

    clear_email_failures(db, email_clean)
    logger.info(f"User signed in successfully: user {user.id}")

    return AuthResponse(
        status="success",
        sync_token=user.sync_token,
        name=user.name,
        email=user.email,
        ai_enabled=user.ai_enabled or False,
    )

@router.post("/change-password", response_model=ChangePasswordResponse)
def change_password(request: ChangePasswordRequest, http_request: Request, db: Session = Depends(get_db)):
    email_clean = request.email.strip().lower()
    if not email_clean or not request.current_password or not request.new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email, current password, and new password are required."
        )

    if len(request.new_password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be at least 8 characters long."
        )

    ip = client_ip(http_request)
    check_rate_limit(db, email_clean, ip)

    user = db.query(UserProfile).filter(UserProfile.email == email_clean).first()
    if not user:
        record_failure(db, email_clean, ip)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User account not found."
        )

    if not user.password_hash or not user.password_salt:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No password configured for this user account."
        )

    if not verify_password(request.current_password, user.password_hash, user.password_salt):
        record_failure(db, email_clean, ip)
        logger.info(f"Password change failed (incorrect current password) for user {user.id}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect current password."
        )

    new_hash, new_salt = hash_password(request.new_password)
    user.password_hash = new_hash
    user.password_salt = new_salt
    # Rotating the token signs out every other device (and invalidates any leaked token)
    old_token = user.sync_token
    user.sync_token = str(uuid.uuid4())
    # Child tables with a foreign key follow via ON UPDATE CASCADE; weekly_digest has none
    db.query(WeeklyDigest).filter(WeeklyDigest.user_sync_token == old_token).update(
        {"user_sync_token": user.sync_token}, synchronize_session=False
    )

    db.commit()
    clear_email_failures(db, email_clean)
    logger.info(f"Password updated successfully for user {user.id}")

    return ChangePasswordResponse(
        status="success",
        message="Password updated successfully.",
        sync_token=user.sync_token,
    )

