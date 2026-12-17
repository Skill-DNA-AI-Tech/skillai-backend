import logging
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException, status, Depends, Request

from database import admins_collection, users_collection, otp_logs_collection, login_logs_collection
from schemas import (
    AdminLoginRequest,
    AdminVerifyOTPRequest,
    AdminLoginResponse,
    AdminTokenResponse,
    AdminResponse
)
from auth_handler import (
    verify_password,
    create_access_token,
    get_current_admin
)
from config import settings
from email_handler import send_otp_email
from otp_utils import issue_otp, consume_otp, invalidate_latest_otp

router = APIRouter(prefix="/auth/admin", tags=["Admin Authentication"])
logger = logging.getLogger(__name__)

async def _issue_admin_tokens(admin: dict, email: str, ip_address: str | None, user_agent: str | None) -> AdminTokenResponse:
    admin_role = admin.get("role") or "ADMIN"
    token_data = {
        "sub": email,
        "id": str(admin["_id"]),
        "email": email,
        "role": str(admin_role).strip().upper(),
        "name": admin.get("name") or admin.get("full_name") or email.split("@")[0]
    }
    access_token = create_access_token(data=token_data)
    refresh_token = create_access_token(data={**token_data, "token_type": "refresh"}, expires_delta=timedelta(days=30))

    await login_logs_collection.insert_one({
        "email": email,
        "role": admin_role,
        "ip_address": ip_address,
        "user_agent": user_agent,
        "status": "success",
        "created_at": datetime.utcnow()
    })

    admin_response = AdminResponse(
        id=str(admin["_id"]),
        email=admin["email"],
        role=admin_role,
        created_at=admin.get("created_at") or datetime.utcnow()
    )
    logger.info("Admin verified successfully. JWT issued for %s with role %s", email, admin_role)
    return AdminTokenResponse(access_token=access_token, refreshToken=refresh_token, admin=admin_response)

@router.post("/login", response_model=AdminLoginResponse)
async def admin_password_login(payload: AdminLoginRequest, request: Request):
    """
    Step 1 of Admin Login:
    Validate email and password. If correct, generate and send OTP via Resend.
    """
    email = payload.email.lower()
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")

    admin = await admins_collection.find_one({"email": email})
    if not admin:
        admin = await users_collection.find_one({"email": email, "role": {"$in": ["MAIN_ADMIN", "ADMIN", "admin", "SUPER_ADMIN", "SUPPORT_TEAM"]}})
    
    password_hash = admin.get("hashed_password") or admin.get("password") if admin else None
    if not admin or not password_hash or not verify_password(payload.password, password_hash):
        # Log failure
        await login_logs_collection.insert_one({
            "email": email,
            "role": "admin",
            "ip_address": ip_address,
            "user_agent": user_agent,
            "status": "failed",
            "created_at": datetime.utcnow()
        })
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect admin credentials."
        )

    if not settings.admin_login_require_otp:
        token_response = await _issue_admin_tokens(admin, email, ip_address, user_agent)
        logger.warning("Admin OTP bypass is enabled for testing; direct admin login issued for %s", email)
        return AdminLoginResponse(
            message="Credentials verified. Direct admin login is enabled for testing.",
            requires_otp=False,
            email=email,
            access_token=token_response.access_token,
            refreshToken=token_response.refreshToken,
            admin=token_response.admin,
        )

    try:
        otp = await issue_otp(
            otp_logs_collection,
            email=email,
            purpose="admin_login",
            ip_address=ip_address,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc))

    # Dispatch OTP email via Resend
    email_sent = await send_otp_email(to_email=email, otp=otp, purpose="admin_login")
    if not email_sent:
        await invalidate_latest_otp(otp_logs_collection, email=email, purpose="admin_login", reason="delivery_failure")
        logger.error("Admin login OTP email delivery failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to send admin verification code email. Please check your email configuration or contact support."
        )

    logger.info(f"Admin login step 1 success. OTP sent to {email}")
    return AdminLoginResponse(
        message="Credentials verified. Security verification code sent to your email.",
        requires_otp=True,
        email=email
    )

@router.post("/verify", response_model=AdminTokenResponse)
async def admin_otp_verify(payload: AdminVerifyOTPRequest, request: Request):
    """
    Step 2 of Admin Login:
    Verify the sent OTP. If correct, issue final JWT token.
    """
    email = payload.email.lower()
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")

    if not await consume_otp(otp_logs_collection, email=email, purpose="admin_login", otp=payload.otp):
        # Log failure
        await login_logs_collection.insert_one({
            "email": email,
            "role": "admin",
            "ip_address": ip_address,
            "user_agent": user_agent,
            "status": "failed",
            "created_at": datetime.utcnow()
        })
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The verification code is invalid, expired, or has already been used."
        )

    # Fetch admin details from admins or users collection
    admin = await admins_collection.find_one({"email": email})
    if not admin:
        from database import users_collection
        admin = await users_collection.find_one({"email": email, "role": {"$in": ["MAIN_ADMIN", "ADMIN", "admin", "SUPER_ADMIN", "SUPPORT_TEAM"]}})
    if not admin:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Admin account not found."
        )

    return await _issue_admin_tokens(admin, email, ip_address, user_agent)

@router.get("/me", response_model=AdminResponse)
async def get_admin_me(current_admin: dict = Depends(get_current_admin)):
    """
    Fetch information about the currently logged-in admin.
    Uses JWT verification dependency.
    """
    email = current_admin.get("email") or current_admin.get("sub")
    admin = await admins_collection.find_one({"email": email})
    if not admin:
        from database import users_collection
        admin = await users_collection.find_one({"email": email, "role": {"$in": ["MAIN_ADMIN", "ADMIN", "admin", "SUPER_ADMIN", "SUPPORT_TEAM"]}})
    if not admin:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Admin not found."
        )
        
    admin_role = admin.get("role") or current_admin.get("role") or "ADMIN"
    return AdminResponse(
        id=str(admin["_id"]),
        email=admin["email"],
        role=admin_role,
        created_at=admin.get("created_at") or datetime.utcnow()
    )
