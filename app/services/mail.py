"""Plain-text email. Bodies hold one-time links, so they are never logged."""
from __future__ import annotations

import logging
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage

from app.core.config import Settings

logger = logging.getLogger("app.mail")


@dataclass(frozen=True)
class Mail:
    to: str
    subject: str
    body: str


def link(settings: Settings, kind: str, token: str) -> str:
    """Built from APP_URL, never from the request's Host header. The token sits after #, so browsers do not
    send it to the server, proxies or other sites."""
    return f"{settings.app_url.rstrip('/')}/link#{kind}={token}"


class Mailer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def send(self, mail: Mail) -> bool:
        s = self.settings
        if not s.smtp_host:
            logger.warning("SMTP is not configured: '%s' was not sent.", mail.subject)
            return False
        try:
            message = EmailMessage()
            message["From"], message["To"], message["Subject"] = s.smtp_from, mail.to, mail.subject
            message.set_content(mail.body)
            tls = ssl.create_default_context()  # verifies the server certificate
            if s.smtp_security == "ssl":
                smtp = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=10, context=tls)
            else:
                smtp = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10)
            with smtp:
                if s.smtp_security == "starttls":
                    smtp.starttls(context=tls)
                if s.smtp_username:
                    smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
                smtp.send_message(message)
            return True
        except (OSError, smtplib.SMTPException, ValueError) as exc:
            logger.error("Could not send '%s': %s", mail.subject, type(exc).__name__)
            return False

    def send_all(self, mails: list[Mail]) -> None:
        for mail in mails:
            self.send(mail)
