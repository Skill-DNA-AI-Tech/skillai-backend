import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from typing import Any, Optional

from config import settings


def utcnow() -> datetime:
    return datetime.utcnow()


def generate_otp() -> str:
    return f"{secrets.randbelow(900000) + 100000:06d}"


def hash_otp(otp: str) -> str:
    return hashlib.sha256(otp.encode("utf-8")).hexdigest()


def _same_hash(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def expiry_time() -> datetime:
    return utcnow() + timedelta(minutes=settings.otp_expiry_minutes)


def cooldown_active(record: Optional[dict[str, Any]], now: Optional[datetime] = None) -> bool:
    if not record or not record.get("created_at"):
        return False
    now = now or utcnow()
    created_at = record["created_at"]
    return (now - created_at).total_seconds() < settings.otp_resend_cooldown_seconds


async def issue_otp(collection: Any, *, email: str, purpose: str, ip_address: Optional[str] = None) -> str:
    now = utcnow()
    latest = await collection.find_one({"email": email, "purpose": purpose}, sort=[("created_at", -1)])
    latest_for_ip = None
    if ip_address:
        latest_for_ip = await collection.find_one({"request_ip": ip_address, "purpose": purpose}, sort=[("created_at", -1)])
    if cooldown_active(latest, now) or cooldown_active(latest_for_ip, now):
        raise ValueError("OTP resend cooldown is active. Please wait before requesting another code.")

    # Invalidate every earlier code for this purpose before issuing a new one.
    await collection.update_many(
        {"email": email, "purpose": purpose, "verified": False},
        {"$set": {"verified": True, "invalidated_at": now}},
    )
    otp = generate_otp()
    await collection.insert_one({
        "email": email,
        "otp_hash": hash_otp(otp),
        "purpose": purpose,
        "expires_at": expiry_time(),
        "attempt_count": 0,
        "verified": False,
        "created_at": now,
        "last_sent_at": now,
        "request_ip": ip_address,
    })
    return otp


async def consume_otp(collection: Any, *, email: str, purpose: str, otp: str) -> bool:
    now = utcnow()
    record = await collection.find_one(
        {"email": email, "purpose": purpose, "verified": False},
        sort=[("created_at", -1)],
    )
    if not record or record.get("expires_at") <= now:
        return False
    if int(record.get("attempt_count", 0)) >= settings.otp_max_attempts:
        return False

    if not _same_hash(record.get("otp_hash", ""), hash_otp(otp)):
        await collection.update_one(
            {"_id": record["_id"], "verified": False},
            {"$inc": {"attempt_count": 1}},
        )
        return False

    result = await collection.update_one(
        {
            "_id": record["_id"],
            "verified": False,
            "expires_at": {"$gt": now},
            "attempt_count": {"$lt": settings.otp_max_attempts},
        },
        {"$set": {"verified": True, "verified_at": now}},
    )
    return bool(getattr(result, "modified_count", 0))


async def invalidate_latest_otp(collection: Any, *, email: str, purpose: str, reason: str) -> None:
    """Disable the newest active OTP when delivery fails before the user can receive it."""
    latest = await collection.find_one(
        {"email": email, "purpose": purpose, "verified": False},
        sort=[("created_at", -1)],
    )
    if latest:
        await collection.update_one(
            {"_id": latest["_id"], "verified": False},
            {"$set": {"verified": True, "invalidated_at": utcnow(), "invalidated_reason": reason}},
        )
