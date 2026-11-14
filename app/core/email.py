"""Outgoing mail. The backend is chosen by settings.EMAIL_BACKEND (see app/core/config.py)."""
import asyncio
import logging
import smtplib
from email.message import EmailMessage

from fastapi import status

from app.core.config import settings
from app.core.errors import AppError

logger = logging.getLogger(__name__)


class EmailSendError(Exception):
    """The mail server refused the message or could not be reached."""


def ensure_available() -> None:
    """Call before any work that ends in sending mail, so a missing setup fails the same way for everyone."""
    if settings.EMAIL_BACKEND == "disabled":
        raise AppError(
            "Email delivery is not configured",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="email_unavailable",
        )


def _send_smtp(message: EmailMessage) -> None:
    with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as smtp:
        if settings.SMTP_STARTTLS:
            smtp.starttls()
        if settings.SMTP_USERNAME:
            smtp.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
        smtp.send_message(message)


async def send_email(to: str, subject: str, body: str) -> None:
    if settings.EMAIL_BACKEND == "console":
        # Local development only: the body carries one-time codes.
        logger.warning("Email to %s | %s\n%s", to, subject, body)
        return
    ensure_available()
    message = EmailMessage()
    message["From"] = settings.EMAIL_FROM
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    try:
        await asyncio.to_thread(_send_smtp, message)
    except (OSError, smtplib.SMTPException) as e:
        raise EmailSendError(str(e)) from e
