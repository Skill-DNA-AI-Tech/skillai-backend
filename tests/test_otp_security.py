from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from config import settings
from otp_utils import consume_otp, hash_otp, issue_otp


@pytest.mark.asyncio
async def test_issue_otp_stores_hash_and_invalidates_previous_code(monkeypatch):
    collection = AsyncMock()
    collection.find_one = AsyncMock(return_value=None)
    collection.update_many = AsyncMock()
    collection.insert_one = AsyncMock()
    monkeypatch.setattr(settings, "otp_expiry_minutes", 5)

    otp = await issue_otp(collection, email="student@example.com", purpose="email_verification")

    assert len(otp) == 6 and otp.isdigit()
    inserted = collection.insert_one.await_args.args[0]
    assert inserted["otp_hash"] == hash_otp(otp)
    assert inserted["otp_hash"] != otp
    assert inserted["purpose"] == "email_verification"
    assert inserted["expires_at"] > inserted["created_at"]
    collection.update_many.assert_awaited_once()


@pytest.mark.asyncio
async def test_issue_otp_enforces_resend_cooldown(monkeypatch):
    collection = AsyncMock()
    collection.find_one = AsyncMock(return_value={"created_at": datetime.utcnow() - timedelta(seconds=10)})
    monkeypatch.setattr(settings, "otp_resend_cooldown_seconds", 60)

    with pytest.raises(ValueError, match="cooldown"):
        await issue_otp(collection, email="student@example.com", purpose="reset_password")
    collection.insert_one.assert_not_awaited()


@pytest.mark.asyncio
async def test_consume_otp_counts_bad_attempt_and_does_not_consume(monkeypatch):
    collection = AsyncMock()
    collection.find_one = AsyncMock(return_value={
        "_id": "otp-1",
        "otp_hash": hash_otp("123456"),
        "expires_at": datetime.utcnow() + timedelta(minutes=5),
        "attempt_count": 0,
        "verified": False,
    })
    collection.update_one = AsyncMock()
    monkeypatch.setattr(settings, "otp_max_attempts", 5)

    assert await consume_otp(collection, email="student@example.com", purpose="admin_login", otp="000000") is False
    collection.update_one.assert_awaited_once()
    assert collection.update_one.await_args.args[1] == {"$inc": {"attempt_count": 1}}


@pytest.mark.asyncio
async def test_consume_otp_atomically_marks_valid_code_once():
    collection = AsyncMock()
    collection.find_one = AsyncMock(return_value={
        "_id": "otp-1",
        "otp_hash": hash_otp("123456"),
        "expires_at": datetime.utcnow() + timedelta(minutes=5),
        "attempt_count": 0,
        "verified": False,
    })
    collection.update_one = AsyncMock(return_value=SimpleNamespace(modified_count=1))

    assert await consume_otp(collection, email="student@example.com", purpose="email_verification", otp="123456") is True
    atomic_filter = collection.update_one.await_args.args[0]
    assert atomic_filter["verified"] is False
    assert atomic_filter["attempt_count"]["$lt"] == settings.otp_max_attempts
    assert collection.update_one.await_args.args[1]["$set"]["verified"] is True
