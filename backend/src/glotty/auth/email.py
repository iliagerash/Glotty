"""
Transactional email: verification and password-reset links. Sent through
Resend's API, or printed to the console in development (GLOTTY_EMAIL_BACKEND).
There is no silent fallback: an unset or unknown backend fails.
"""

from collections.abc import Callable
from dataclasses import dataclass

import httpx

from glotty.config import settings


@dataclass(frozen=True)
class Email:
    to: str
    subject: str
    text: str


# Tests replace this to capture messages.
Sender = Callable[[Email], None]


def send(email: Email) -> None:
    s = settings()
    if s.email_backend == "console":
        print(f"\n--- email to {email.to}: {email.subject}\n{email.text}\n---")
        return
    if s.email_backend != "resend":
        raise RuntimeError('GLOTTY_EMAIL_BACKEND must be "resend" or "console"')
    if not s.resend_api_key or not s.email_from:
        raise RuntimeError("RESEND_API_KEY and GLOTTY_EMAIL_FROM must be set to send email")
    res = httpx.post(
        "https://api.resend.com/emails",
        headers={"Authorization": f"Bearer {s.resend_api_key}"},
        json={"from": s.email_from, "to": [email.to], "subject": email.subject, "text": email.text},
        timeout=30,
    )
    if res.status_code >= 300:
        raise RuntimeError(f"Resend answered HTTP {res.status_code}: {res.text[:300]}")


def verification_email(to: str, token: str) -> Email:
    link = f"{settings().web_url}/verify-email?token={token}"
    return Email(
        to, "Confirm your email for Glotty", f"Confirm your email address:\n\n{link}\n\nThe link is valid for 24 hours."
    )


def reset_email(to: str, token: str) -> Email:
    link = f"{settings().web_url}/reset-password?token={token}"
    return Email(
        to,
        "Reset your Glotty password",
        f"Someone asked to reset your password. If it was you, choose a new one here:\n\n{link}\n\n"
        "The link is valid for one hour and works once. If it wasn't you, ignore this email.",
    )
