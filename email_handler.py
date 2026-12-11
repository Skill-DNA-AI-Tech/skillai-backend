import logging
import smtplib
from email.message import EmailMessage
from email.utils import formataddr

import requests
from fastapi.concurrency import run_in_threadpool

from config import settings

logger = logging.getLogger(__name__)


def _smtp_configuration_error() -> str | None:
    if not settings.smtp_host or not settings.smtp_from_email:
        return "not_configured"
    if bool(settings.smtp_username) != bool(settings.smtp_password):
        return "incomplete_credentials"
    if settings.smtp_port <= 0 or settings.smtp_port > 65535:
        return "invalid_port"
    return None


def _send_smtp(to_email: str, subject: str, html_content: str, text_content: str) -> tuple[bool, str]:
    configuration_error = _smtp_configuration_error()
    if configuration_error:
        return False, configuration_error

    try:
        message = EmailMessage()
        message["From"] = formataddr((settings.smtp_from_name, settings.smtp_from_email))
        message["To"] = to_email
        message["Subject"] = subject
        message.set_content(text_content)
        message.add_alternative(html_content, subtype="html")

        smtp_factory = smtplib.SMTP_SSL if settings.smtp_port == 465 else smtplib.SMTP
        with smtp_factory(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
            smtp.ehlo()
            if settings.smtp_use_tls and settings.smtp_port != 465:
                smtp.starttls()
                smtp.ehlo()
            if settings.smtp_username:
                smtp.login(settings.smtp_username, settings.smtp_password)
            smtp.send_message(message)
        return True, "sent"
    except smtplib.SMTPAuthenticationError:
        return False, "authentication_failed"
    except smtplib.SMTPServerDisconnected:
        return False, "server_disconnected"
    except smtplib.SMTPConnectError:
        return False, "connection_failed"
    except smtplib.SMTPRecipientsRefused:
        return False, "recipient_rejected"
    except smtplib.SMTPSenderRefused:
        return False, "sender_rejected"
    except smtplib.SMTPDataError:
        return False, "message_rejected"
    except TimeoutError as exc:
        return False, f"timeout_{type(exc).__name__}"
    except smtplib.SMTPException:
        return False, "smtp_error"
    except OSError as exc:
        return False, f"network_error_{type(exc).__name__}"


def _send_gmail_relay(to_email: str, subject: str, html_content: str, text_content: str) -> tuple[bool, str]:
    if not settings.gmail_relay_url or not settings.gmail_relay_secret:
        return False, "relay_not_configured"
    payload = {
        "secret": settings.gmail_relay_secret,
        "to": to_email,
        "subject": subject,
        "text": text_content,
        "html": html_content,
        "from_name": settings.smtp_from_name,
    }
    try:
        response = requests.post(
            settings.gmail_relay_url,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=settings.gmail_relay_timeout_seconds,
        )
        if response.status_code == 401 or response.status_code == 403:
            return False, "relay_authentication_failed"
        if 400 <= response.status_code < 500:
            return False, f"relay_client_error_{response.status_code}"
        if response.status_code >= 500:
            return False, f"relay_server_error_{response.status_code}"
        try:
            result = response.json()
        except ValueError:
            return False, "relay_invalid_response"
        return (True, "sent") if result.get("ok") is True else (False, "relay_rejected")
    except requests.Timeout:
        return False, "relay_timeout"
    except requests.RequestException as exc:
        return False, f"relay_network_error_{type(exc).__name__}"


def _send_email_sync(to_email: str, subject: str, html_content: str, text_content: str) -> bool:
    if settings.gmail_relay_url or settings.gmail_relay_secret:
        sent, category = _send_gmail_relay(to_email, subject, html_content, text_content)
        provider = "gmail_relay"
    else:
        sent, category = _send_smtp(to_email, subject, html_content, text_content)
        provider = "smtp"
    if sent:
        logger.info("OTP email delivered provider=%s", provider)
        return True
    logger.error("OTP email delivery failed provider=%s category=%s", provider, category)
    return False


async def send_otp_email(to_email: str, otp: str, purpose: str) -> bool:
    if purpose == "reset_password":
        title_text = "Password Reset Request"
        instruction_text = "You requested to reset your password. Use the verification code below to proceed."
    elif purpose == "admin_login":
        title_text = "Admin Secure Login"
        instruction_text = "A login attempt was made for your Admin account. Use this code to complete authentication."
    elif purpose == "email_verification":
        title_text = "Email Verification"
        instruction_text = "Thank you for joining SkillDNA Tech AI. Use this code to complete registration."
    else:
        title_text = "Security Verification"
        instruction_text = "Use the verification code below to verify your identity."

    expiry = settings.otp_expiry_minutes
    text_content = (
        f"SkillDNA Tech AI - {title_text}\n\n{instruction_text}\n\n"
        f"Your verification code is: {otp}\n\n"
        f"This code expires in {expiry} minutes. Never share it with anyone."
    )
    html_content = f"""<!doctype html><html><body style="margin:0;padding:24px;background:#0f172a;color:#f8fafc;font-family:Arial,sans-serif">
    <table role="presentation" width="100%"><tr><td align="center"><table role="presentation" width="100%" style="max-width:520px;background:#1e293b;border:1px solid #334155;border-radius:16px;padding:32px">
    <tr><td><h1 style="margin:0 0 24px;color:#38bdf8;font-size:24px">SkillDNA Tech AI</h1>
    <h2 style="color:#fff;font-size:20px">{title_text}</h2><p style="color:#cbd5e1;line-height:1.6">{instruction_text}</p>
    <p style="background:#0f172a;border:1px solid #475569;border-radius:12px;padding:18px;text-align:center;font:800 32px Courier,monospace;letter-spacing:6px;color:#38bdf8">{otp}</p>
    <p style="color:#94a3b8;font-size:13px">This code is valid for <strong>{expiry} minutes</strong>.</p>
    <p style="color:#94a3b8;font-size:13px">Never share this code. If you did not request it, ignore this email.</p>
    <p style="color:#64748b;font-size:12px;text-align:center;margin-top:28px">© 2026 SkillDNA Tech AI</p></td></tr></table></td></tr></table></body></html>"""
    subject = f"SkillDNA Tech AI - {title_text} Verification"
    return await run_in_threadpool(_send_email_sync, to_email, subject, html_content, text_content)
