from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from config import settings
from main import app
import routes.auth as auth_routes


client = TestClient(app)


def test_google_login_fails_honestly_when_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "")
    response = client.post("/api/auth/google", json={"id_token": "not-a-token"})
    assert response.status_code == 503
    assert "not configured" in response.json()["detail"]


def configure_google(monkeypatch, token_info):
    monkeypatch.setattr(settings, "google_client_id", "google-client-id")
    monkeypatch.setattr(
        "google.oauth2.id_token.verify_oauth2_token",
        lambda *_args, **_kwargs: token_info,
    )


def patch_collections(monkeypatch, users_find_one, admins_find_one=None, linked_find_one=None):
    users = AsyncMock()
    users.find_one = AsyncMock(side_effect=[users_find_one, linked_find_one])
    users.insert_one = AsyncMock(return_value=SimpleNamespace(inserted_id="new-user-id"))
    users.update_one = AsyncMock()
    admins = AsyncMock()
    admins.find_one = AsyncMock(return_value=admins_find_one)
    login_logs = AsyncMock()
    login_logs.insert_one = AsyncMock()
    monkeypatch.setattr(auth_routes, "users_collection", users)
    monkeypatch.setattr(auth_routes, "admins_collection", admins)
    monkeypatch.setattr(auth_routes, "login_logs_collection", login_logs)
    return users


def test_google_login_rejects_invalid_token(monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "google-client-id")

    def reject(*_args, **_kwargs):
        raise ValueError("expired")

    monkeypatch.setattr("google.oauth2.id_token.verify_oauth2_token", reject)
    response = client.post("/api/auth/google", json={"id_token": "expired-token"})
    assert response.status_code == 401
    assert "Invalid or expired" in response.json()["detail"]


def test_google_login_rejects_missing_email_or_subject(monkeypatch):
    configure_google(monkeypatch, {"iss": "https://accounts.google.com", "email_verified": True})
    response = client.post("/api/auth/google", json={"id_token": "valid-shaped-token"})
    assert response.status_code == 401
    assert "claims are incomplete" in response.json()["detail"]


def test_google_login_creates_verified_student(monkeypatch):
    configure_google(
        monkeypatch,
        {
            "iss": "https://accounts.google.com",
            "email_verified": True,
            "email": "New.Student@example.com",
            "sub": "google-sub-1",
            "name": "New Student",
        },
    )
    users = patch_collections(monkeypatch, None, None, None)
    response = client.post("/api/auth/google", json={"id_token": "valid-token"})

    assert response.status_code == 200
    assert response.json()["user"]["role"] == "student"
    inserted = users.insert_one.await_args.args[0]
    assert inserted["email"] == "new.student@example.com"
    assert inserted["google_id"] == "google-sub-1"
    assert inserted["is_verified"] is True


def test_google_login_links_existing_student(monkeypatch):
    configure_google(
        monkeypatch,
        {
            "iss": "accounts.google.com",
            "email_verified": True,
            "email": "existing@example.com",
            "sub": "google-sub-2",
        },
    )
    user = {"_id": "student-id", "email": "existing@example.com", "role": "student", "is_verified": False}
    users = patch_collections(monkeypatch, user, None, None)
    response = client.post("/api/auth/google", json={"id_token": "valid-token"})

    assert response.status_code == 200
    users.update_one.assert_awaited_once()
    assert users.update_one.await_args.args[1]["$set"] == {"google_id": "google-sub-2", "is_verified": True}


def test_google_login_rejects_admin_account(monkeypatch):
    configure_google(
        monkeypatch,
        {
            "iss": "https://accounts.google.com",
            "email_verified": True,
            "email": "admin@example.com",
            "sub": "google-sub-admin",
        },
    )
    patch_collections(monkeypatch, None, {"email": "admin@example.com", "role": "MAIN_ADMIN"}, None)
    response = client.post("/api/auth/google", json={"id_token": "valid-token"})
    assert response.status_code == 403
    assert "student accounts only" in response.json()["detail"]


def test_google_login_rejects_elevated_user_role(monkeypatch):
    configure_google(
        monkeypatch,
        {
            "iss": "https://accounts.google.com",
            "email_verified": True,
            "email": "support@example.com",
            "sub": "google-sub-support",
        },
    )
    patch_collections(monkeypatch, {"_id": "support-id", "email": "support@example.com", "role": "SUPPORT_TEAM"}, None, None)
    response = client.post("/api/auth/google", json={"id_token": "valid-token"})
    assert response.status_code == 403
    assert "student accounts only" in response.json()["detail"]
