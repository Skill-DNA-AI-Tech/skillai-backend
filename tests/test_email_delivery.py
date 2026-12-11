from unittest.mock import MagicMock

import email_handler
from config import settings


def configure_smtp(monkeypatch, *, use_tls=True, username="smtp-user", password="smtp-password", port=587):
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_port", port)
    monkeypatch.setattr(settings, "smtp_username", username)
    monkeypatch.setattr(settings, "smtp_password", password)
    monkeypatch.setattr(settings, "smtp_from_email", "no-reply@example.com")
    monkeypatch.setattr(settings, "smtp_use_tls", use_tls)


def test_smtp_delivery_uses_tls_and_authentication(monkeypatch):
    configure_smtp(monkeypatch)
    smtp_connection = MagicMock()
    smtp = MagicMock()
    smtp.return_value.__enter__.return_value = smtp_connection
    monkeypatch.setattr(email_handler.smtplib, "SMTP", smtp)

    assert email_handler._send_email_sync("student@example.com", "Subject", "<p>HTML</p>", "Text") is True
    smtp_connection.starttls.assert_called_once()
    smtp_connection.login.assert_called_once_with("smtp-user", "smtp-password")
    smtp_connection.send_message.assert_called_once()


def test_smtp_delivery_can_disable_tls(monkeypatch):
    configure_smtp(monkeypatch, use_tls=False, username="", password="")
    smtp_connection = MagicMock()
    smtp = MagicMock()
    smtp.return_value.__enter__.return_value = smtp_connection
    monkeypatch.setattr(email_handler.smtplib, "SMTP", smtp)

    assert email_handler._send_email_sync("student@example.com", "Subject", "<p>HTML</p>", "Text") is True
    smtp.assert_called_once()
    smtp_connection.starttls.assert_not_called()
    smtp_connection.send_message.assert_called_once()


def test_smtp_delivery_uses_ssl_on_gmail_port_465(monkeypatch):
    configure_smtp(monkeypatch, port=465)
    smtp_connection = MagicMock()
    smtp_ssl = MagicMock()
    smtp_ssl.return_value.__enter__.return_value = smtp_connection
    monkeypatch.setattr(email_handler.smtplib, "SMTP_SSL", smtp_ssl)

    assert email_handler._send_email_sync("student@example.com", "Subject", "<p>HTML</p>", "Text") is True
    smtp_ssl.assert_called_once_with("smtp.example.com", 465, timeout=15)
    smtp_connection.starttls.assert_not_called()
    smtp_connection.login.assert_called_once_with("smtp-user", "smtp-password")


def test_smtp_authentication_failure_returns_false(monkeypatch):
    configure_smtp(monkeypatch)
    smtp_connection = MagicMock()
    smtp_connection.login.side_effect = email_handler.smtplib.SMTPAuthenticationError(535, b"rejected")
    smtp = MagicMock()
    smtp.return_value.__enter__.return_value = smtp_connection
    monkeypatch.setattr(email_handler.smtplib, "SMTP", smtp)

    assert email_handler._send_email_sync("student@example.com", "Subject", "<p>HTML</p>", "Text") is False


def test_smtp_unavailable_returns_false_without_silent_success(monkeypatch):
    configure_smtp(monkeypatch)
    monkeypatch.setattr(email_handler.smtplib, "SMTP", MagicMock(side_effect=OSError("connection refused")))

    assert email_handler._send_email_sync("student@example.com", "Subject", "<p>HTML</p>", "Text") is False


def test_smtp_network_failure_category_includes_safe_exception_class(monkeypatch):
    configure_smtp(monkeypatch)
    monkeypatch.setattr(email_handler.smtplib, "SMTP", MagicMock(side_effect=ConnectionRefusedError("connection refused")))

    assert email_handler._send_smtp("student@example.com", "Subject", "<p>HTML</p>", "Text")[1] == "network_error_ConnectionRefusedError"


def test_smtp_missing_configuration_returns_false(monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "")
    monkeypatch.setattr(settings, "smtp_from_email", "")
    smtp = MagicMock()
    monkeypatch.setattr(email_handler.smtplib, "SMTP", smtp)

    assert email_handler._send_email_sync("student@example.com", "Subject", "<p>HTML</p>", "Text") is False
    smtp.assert_not_called()


def test_gmail_relay_delivery_uses_https_when_configured(monkeypatch):
    monkeypatch.setattr(settings, "gmail_relay_url", "https://script.google.com/macros/s/test/exec")
    monkeypatch.setattr(settings, "gmail_relay_secret", "relay-secret")
    response = MagicMock(status_code=200)
    response.json.return_value = {"ok": True}
    post = MagicMock(return_value=response)
    monkeypatch.setattr(email_handler.requests, "post", post)

    assert email_handler._send_email_sync("student@example.com", "Subject", "<p>HTML</p>", "Text") is True
    post.assert_called_once()
    assert post.call_args.kwargs["json"]["secret"] == "relay-secret"
    assert post.call_args.kwargs["json"]["to"] == "student@example.com"


def test_gmail_relay_authentication_failure_is_safe(monkeypatch):
    monkeypatch.setattr(settings, "gmail_relay_url", "https://script.google.com/macros/s/test/exec")
    monkeypatch.setattr(settings, "gmail_relay_secret", "relay-secret")
    response = MagicMock(status_code=401)
    monkeypatch.setattr(email_handler.requests, "post", MagicMock(return_value=response))

    assert email_handler._send_gmail_relay("student@example.com", "Subject", "<p>HTML</p>", "Text") == (
        False,
        "relay_authentication_failed",
    )
