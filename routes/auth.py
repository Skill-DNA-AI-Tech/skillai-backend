import logging
from datetime import datetime, timedelta
import requests
from pymongo.errors import DuplicateKeyError

from fastapi import APIRouter, HTTPException, status, Depends, Request
from fastapi.concurrency import run_in_threadpool

from database import users_collection, otp_logs_collection, login_logs_collection, admins_collection
from schemas import (
    StudentRegister,
    StudentLogin,
    GoogleLoginRequest,
    ForgotPasswordRequest,
    ResetPasswordRequest,
    TokenResponse,
    UserResponse,
    MessageResponse,
    VerifyEmailRequest,
    ResendRegistrationOTPRequest,
    RegisterResponse
)
from auth_handler import (
    get_password_hash,
    verify_password,
    create_access_token,
    decode_access_token,
    extract_token_from_request,
    get_current_user
)
from email_handler import send_otp_email
from config import settings
from otp_utils import issue_otp, consume_otp, invalidate_latest_otp

router = APIRouter(prefix="/auth", tags=["Student Authentication"])
logger = logging.getLogger(__name__)

@router.post("/register", response_model=RegisterResponse)
async def register(payload: StudentRegister, request: Request):
    """
    Register a new student.
    Hashes password, saves user as unverified, generates verification OTP, and sends email.
    """
    email = payload.email.lower()
    
    # Check if this email is an admin
    is_admin = await admins_collection.find_one({"email": email})
    if is_admin:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This account is registered as an administrator. Please log in through the Admin Portal."
        )
    
    # Check if user already exists
    existing_user = await users_collection.find_one({"email": email})
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A user with this email address already exists."
        )

    # Hash the password and save with is_verified = False
    hashed_password = get_password_hash(payload.password)
    new_user = {
        "name": payload.name,
        "full_name": payload.name,
        "email": email,
        "hashed_password": hashed_password,
        "password": hashed_password,
        "google_id": None,
        "role": "student",
        "is_verified": False,
        "isTestUser": False,
        "isPreProductionUser": False,
        "created_at": datetime.utcnow()
    }
    
    result = await users_collection.insert_one(new_user)
    new_user["_id"] = result.inserted_id

    try:
        otp = await issue_otp(
            otp_logs_collection,
            email=email,
            purpose="email_verification",
            ip_address=request.client.host if request.client else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc))

    # Dispatch verification email via Resend
    email_sent = await send_otp_email(to_email=email, otp=otp, purpose="email_verification")
    if not email_sent:
        await invalidate_latest_otp(otp_logs_collection, email=email, purpose="email_verification", reason="delivery_failure")
        logger.error("Registration verification email delivery failed")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to send verification code email. Please check your email configuration or try again later."
        )

    return RegisterResponse(
        message="Registration successful. A verification code has been sent to your email.",
        requires_verification=True,
        email=email
    )

@router.post("/resend-registration-otp", response_model=MessageResponse)
async def resend_registration_otp(payload: ResendRegistrationOTPRequest, request: Request):
    email = payload.email.lower()
    user = await users_collection.find_one({"email": email})
    if not user or user.get("is_verified"):
        return MessageResponse(message="If the account is eligible, a verification code has been sent.")
    try:
        otp = await issue_otp(
            otp_logs_collection,
            email=email,
            purpose="email_verification",
            ip_address=request.client.host if request.client else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc))
    if not await send_otp_email(to_email=email, otp=otp, purpose="email_verification"):
        await invalidate_latest_otp(otp_logs_collection, email=email, purpose="email_verification", reason="delivery_failure")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Unable to send the verification code right now.")
    return MessageResponse(message="If the account is eligible, a verification code has been sent.")

@router.post("/login", response_model=TokenResponse)
async def login(payload: StudentLogin, request: Request):
    """
    Authenticate student via Email and Password.
    Returns JWT token upon successful credentials verification.
    """
    email = payload.email.lower()
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")

    admin_doc = await admins_collection.find_one({"email": email})
    if admin_doc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account requires administrator verification through the Admin Portal."
        )

    user = await users_collection.find_one({"email": email})

    password_hash = (user.get("hashed_password") or user.get("password")) if user else None
    if not user or not password_hash or not verify_password(payload.password, password_hash):
        # Log failure
        await login_logs_collection.insert_one({
            "email": email,
            "role": user.get("role", "student") if user else "unknown",
            "ip_address": ip_address,
            "user_agent": user_agent,
            "status": "failed",
            "created_at": datetime.utcnow()
        })
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password."
        )

    user_role = user.get("role", "student")
    isAdminAccount = user_role in ["MAIN_ADMIN", "ADMIN", "admin", "SUPER_ADMIN", "SUPPORT_TEAM"]
    if isAdminAccount:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account requires administrator verification through the Admin Portal."
        )

    if not user.get("is_verified", False) and not user.get("google_id"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your email address has not been verified yet. Please verify your email first."
        )

    # Generate JWT
    token_data = {
        "sub": email,
        "id": str(user["_id"]),
        "email": email,
        "role": user_role,
        "name": user.get("name", "User")
    }
    access_token = create_access_token(data=token_data)
    refresh_token = create_access_token(data={**token_data, "token_type": "refresh"}, expires_delta=timedelta(days=30))

    # Log success
    await login_logs_collection.insert_one({
        "email": email,
        "role": user_role,
        "ip_address": ip_address,
        "user_agent": user_agent,
        "status": "success",
        "created_at": datetime.utcnow()
    })

    user_response = UserResponse(
        id=str(user["_id"]),
        name=user.get("name", "User"),
        email=user["email"],
        role=user_role,
        isTestUser=bool(user.get("isTestUser", False)),
        isPreProductionUser=bool(user.get("isPreProductionUser", False)),
        created_at=user.get("created_at")
    )
    return TokenResponse(access_token=access_token, refreshToken=refresh_token, role=user_role, user=user_response)

@router.post("/verify-email", response_model=TokenResponse)
async def verify_email(payload: VerifyEmailRequest, request: Request):
    """
    Verify student email registration using the sent OTP code.
    Activates the account and issues a JWT token.
    """
    email = payload.email.lower()

    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")

    if not await consume_otp(otp_logs_collection, email=email, purpose="email_verification", otp=payload.otp):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The verification code is invalid, expired, or has already been used."
        )

    # Fetch user
    user = await users_collection.find_one({"email": email})
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User account not found."
        )

    # Mark user as verified
    await users_collection.update_one(
        {"email": email},
        {"$set": {"is_verified": True}}
    )

    # Generate JWT
    token_data = {
        "sub": email,
        "id": str(user["_id"]),
        "email": email,
        "role": "student",
        "name": user.get("name", "Student")
    }
    access_token = create_access_token(data=token_data)
    refresh_token = create_access_token(data={**token_data, "token_type": "refresh"}, expires_delta=timedelta(days=30))

    # Log successful verification login
    await login_logs_collection.insert_one({
        "email": email,
        "role": "student",
        "ip_address": ip_address,
        "user_agent": user_agent,
        "status": "success",
        "created_at": datetime.utcnow()
    })

    user_response = UserResponse(
        id=str(user["_id"]),
        name=user.get("name", "User"),
        email=user["email"],
        role=user.get("role", "student"),
        isTestUser=bool(user.get("isTestUser", False)),
        isPreProductionUser=bool(user.get("isPreProductionUser", False)),
        created_at=user.get("created_at")
    )
    return TokenResponse(access_token=access_token, refreshToken=refresh_token, role=user.get("role", "student"), user=user_response)

@router.post("/google", response_model=TokenResponse)
async def google_login(payload: GoogleLoginRequest, request: Request):
    """
    Authenticate student via Google OAuth ID token.
    Creates account automatically if user does not exist, then issues JWT.
    """
    id_token = payload.id_token.strip()
    if not id_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired Google login token.")
    if not settings.google_client_id:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Google sign-in is not configured on this server.")
    ip_address = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")

    try:
        from google.auth.transport import requests as google_requests
        from google.oauth2 import id_token as google_id_token
        token_info = await run_in_threadpool(google_id_token.verify_oauth2_token, id_token, google_requests.Request(), settings.google_client_id)
        if token_info.get("iss") not in {"accounts.google.com", "https://accounts.google.com"} or token_info.get("email_verified") is not True:
            raise ValueError("Google issuer or email verification failed")
    except Exception as e:
        logger.error(f"Exception during Google token verification: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired Google login token."
        )

    email_claim = token_info.get("email")
    google_id = token_info.get("sub")
    if not isinstance(email_claim, str) or not email_claim.strip() or not isinstance(google_id, str) or not google_id.strip():
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Google account claims are incomplete.")
    email = email_claim.strip().lower()
    name = token_info.get("name") if isinstance(token_info.get("name"), str) else email.split("@")[0]

    # Find or create user
    user = await users_collection.find_one({"email": email})
    admin_doc = await admins_collection.find_one({"email": email})
    
    if admin_doc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Google sign-in is available for student accounts only. Use the Admin Portal for administrator access.")
    existing_role = str(user.get("role", "student")).strip().upper() if user else "STUDENT"
    if user and existing_role not in {"STUDENT", "USER"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Google sign-in is available for student accounts only.")
    linked_user = await users_collection.find_one({"google_id": google_id})
    if linked_user and str(linked_user.get("email", "")).lower() != email:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This Google account is already linked to another user.")
    if not user:
        # Create user automatically
        user = {
            "name": name,
            "full_name": name,
            "email": email,
            "google_id": google_id,
            "hashed_password": None,
            "role": "student",
            "is_verified": True,
            "isTestUser": False,
            "isPreProductionUser": False,
            "created_at": datetime.utcnow()
        }
        try:
            result = await users_collection.insert_one(user)
            user["_id"] = result.inserted_id
            logger.info("Automatically registered Google user: %s", email)
        except DuplicateKeyError:
            # Another concurrent first login won the unique-email race.
            user = await users_collection.find_one({"email": email})
            if not user:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Unable to create the student account. Please try again.")
    else:
        # User exists; verify/link Google ID and ensure is_verified is True
        update_fields = {}
        if not user.get("google_id"):
            update_fields["google_id"] = google_id
            user["google_id"] = google_id
        if not user.get("is_verified", False):
            update_fields["is_verified"] = True
            user["is_verified"] = True
        
        if update_fields:
            await users_collection.update_one(
                {"_id": user["_id"]},
                {"$set": update_fields}
            )
            logger.info(f"Updated Google credentials/verification for user: {email}")

    user_role = user.get("role", "student")
    if str(user_role).strip().upper() not in {"STUDENT", "USER"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Google sign-in cannot grant administrator access.")
    existing_google_id = user.get("google_id")
    if existing_google_id and existing_google_id != google_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This student account is linked to a different Google account.")

    # Generate JWT
    token_data = {
        "sub": email,
        "id": str(user["_id"]),
        "email": email,
        "role": user_role,
        "name": user.get("name", name)
    }
    access_token = create_access_token(data=token_data)
    refresh_token = create_access_token(data={**token_data, "token_type": "refresh"}, expires_delta=timedelta(days=30))

    # Log success
    await login_logs_collection.insert_one({
        "email": email,
        "role": user_role,
        "ip_address": ip_address,
        "user_agent": user_agent,
        "status": "success",
        "created_at": datetime.utcnow()
    })

    user_response = UserResponse(
        id=str(user["_id"]),
        name=user.get("name", name),
        email=user["email"],
        role=user_role,
        isTestUser=bool(user.get("isTestUser", False)),
        isPreProductionUser=bool(user.get("isPreProductionUser", False)),
        created_at=user.get("created_at")
    )
    return TokenResponse(access_token=access_token, refreshToken=refresh_token, role=user_role, user=user_response)

@router.post("/forgot-password", response_model=MessageResponse)
async def forgot_password(payload: ForgotPasswordRequest, request: Request):
    """Issue a purpose-specific reset OTP without revealing whether an email exists."""
    email = payload.email.lower()
    generic_response = MessageResponse(message="If an eligible account exists, a password reset code has been sent.")
    try:
        user = await users_collection.find_one({"email": email})
        if user and str(user.get("role", "student")).upper() in {"STUDENT", "USER"}:
            try:
                otp = await issue_otp(
                    otp_logs_collection,
                    email=email,
                    purpose="reset_password",
                    ip_address=request.client.host if request.client else None,
                )
            except ValueError:
                return generic_response
            try:
                email_sent = await send_otp_email(to_email=email, otp=otp, purpose="reset_password")
            except Exception:
                email_sent = False
                logger.exception("Password reset email transport raised an unexpected error")
            if not email_sent:
                try:
                    await invalidate_latest_otp(
                        otp_logs_collection,
                        email=email,
                        purpose="reset_password",
                        reason="delivery_failure",
                    )
                except Exception:
                    logger.exception("Password reset OTP cleanup failed after delivery failure")
                logger.error("Password reset email delivery failed")
    except Exception:
        logger.exception("Password reset flow failed safely")
    return generic_response

@router.post("/reset-password", response_model=MessageResponse)
async def reset_password(payload: ResetPasswordRequest):
    """Consume a single-use reset OTP and update the existing student password."""
    email = payload.email.lower()
    user = await users_collection.find_one({"email": email})
    if not user or str(user.get("role", "student")).upper() not in {"STUDENT", "USER"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The reset request is invalid or expired.")
    if not await consume_otp(otp_logs_collection, email=email, purpose="reset_password", otp=payload.otp):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The verification code is invalid, expired, or has already been used.")

    hashed_password = get_password_hash(payload.new_password)
    update_result = await users_collection.update_one(
        {"email": email},
        {"$set": {"hashed_password": hashed_password, "password": hashed_password}},
    )
    if update_result.modified_count == 0:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Failed to update password. Please try again.")
    return MessageResponse(message="Your password has been successfully reset. You can now log in.")

@router.get("/me", response_model=UserResponse)
async def get_me(current_user: dict = Depends(get_current_user)):
    """
    Fetch information about the currently logged-in student.
    Uses JWT verification dependency.
    """
    email = current_user.get("sub")
    user = await users_collection.find_one({"email": email})
    if not user:
        admin_doc = await admins_collection.find_one({"email": email})
        if admin_doc:
            user = {
                "_id": admin_doc["_id"],
                "name": admin_doc.get("name") or admin_doc.get("full_name") or "Administrator",
                "email": admin_doc["email"],
                "role": admin_doc.get("role", "MAIN_ADMIN"),
                "isTestUser": False,
                "isPreProductionUser": False,
                "created_at": admin_doc.get("created_at")
            }
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found."
        )
        
    return UserResponse(
        id=str(user["_id"]),
        name=user.get("name", "User"),
        email=user["email"],
        role=user.get("role", "student"),
        isTestUser=bool(user.get("isTestUser", False)),
        isPreProductionUser=bool(user.get("isPreProductionUser", False)),
        created_at=user.get("created_at")
    )

@router.get("/current-user", response_model=UserResponse)
async def get_current_user_profile(current_user: dict = Depends(get_current_user)):
    """
    Session restoration endpoint: returns currently authenticated user profile.
    Guarantees reliable page refreshes without race conditions or premature redirect.
    """
    return await get_me(current_user=current_user)

@router.post("/refresh", response_model=TokenResponse)
async def refresh_session_token(request: Request):
    """
    Refreshes the access token for an active user session.
    Accepts Bearer token in Authorization header or refreshToken in JSON body.
    """
    token = extract_token_from_request(request)
    if not token:
        try:
            body = await request.json()
            token = body.get("refreshToken") or body.get("token")
        except Exception:
            token = None

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session refresh token required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_access_token(token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired or invalid refresh token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if payload.get("token_type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="A valid refresh token is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    email = (payload.get("sub") or payload.get("email") or "").lower()
    user = await users_collection.find_one({"email": email})
    if not user:
        admin_doc = await admins_collection.find_one({"email": email})
        if admin_doc:
            user = {
                "_id": admin_doc["_id"],
                "name": admin_doc.get("name") or admin_doc.get("full_name") or "Administrator",
                "email": admin_doc["email"],
                "role": admin_doc.get("role", "MAIN_ADMIN"),
                "isTestUser": False,
                "isPreProductionUser": False,
                "created_at": admin_doc.get("created_at")
            }

    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User account not found.")

    user_role = user.get("role", "student")
    token_data = {
        "sub": email,
        "id": str(user["_id"]),
        "email": email,
        "role": user_role,
        "name": user.get("name", "User")
    }
    new_access_token = create_access_token(data=token_data)
    new_refresh_token = create_access_token(data={**token_data, "token_type": "refresh"}, expires_delta=timedelta(days=30))

    user_response = UserResponse(
        id=str(user["_id"]),
        name=user.get("name", "User"),
        email=user["email"],
        role=user_role,
        isTestUser=bool(user.get("isTestUser", False)),
        isPreProductionUser=bool(user.get("isPreProductionUser", False)),
        created_at=user.get("created_at")
    )
    return TokenResponse(access_token=new_access_token, refreshToken=new_refresh_token, role=user_role, user=user_response)
