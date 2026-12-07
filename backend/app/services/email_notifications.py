import logging
import smtplib
import socket
from email.message import EmailMessage

from app.core.config import settings

logger = logging.getLogger(__name__)


class EmailNotConfigured(RuntimeError):
    pass


class EmailDeliveryError(RuntimeError):
    pass


class EmailDeliveryRejected(EmailDeliveryError):
    pass


class EmailNotSent(EmailDeliveryError):
    """Failed before the message was handed over (connection, TLS or login): nothing was sent, so a retry is safe."""


def email_enabled() -> bool:
    """Whether send_email can deliver anything (SMTP configured, or the development console backend)."""
    if settings.email_backend == "console":
        return True
    return bool(settings.smtp_host and settings.smtp_from_email)


def send_email(
    *,
    recipient: str,
    subject: str,
    body: str,
    message_id: str,
    attachments: list[tuple[str, bytes, str]] | None = None,
) -> None:
    if settings.email_backend == "console":
        if any(ch in recipient for ch in "\r\n"):
            raise EmailNotSent("The recipient address is invalid, so nothing was sent.")
        # Development only: the message (and any one-time link in it) goes to the log instead of a mailbox.
        logger.warning(
            "EMAIL (console backend, not sent)\nTo: %s\nSubject: %s\n\n%s%s",
            recipient, " ".join(subject.split()), body,
            f"\n[{len(attachments)} attachment(s) not shown]" if attachments else "",
        )
        return
    if not settings.smtp_host or not settings.smtp_from_email:
        raise EmailNotConfigured("Email sending is disabled. Configure SMTP_HOST and SMTP_FROM_EMAIL.")
    message = EmailMessage()
    # Header values can't contain line breaks (an applicant's name goes into subjects). Collapse them instead of
    # failing mid-send, which also rules out header injection.
    subject = " ".join(subject.split())
    if any(ch in recipient for ch in "\r\n"):
        raise EmailNotSent("The recipient address is invalid, so nothing was sent.")
    message["Subject"] = subject
    message["From"] = settings.smtp_from_email
    message["To"] = recipient
    message["Message-ID"] = message_id
    message.set_content(body)
    for filename, content, content_type in attachments or []:
        maintype, _, subtype = (content_type or "application/octet-stream").partition("/")
        message.add_attachment(content, maintype=maintype or "application", subtype=subtype or "octet-stream", filename=filename)

    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
            try:
                smtp.ehlo()
                if settings.smtp_starttls:
                    smtp.starttls()
                    smtp.ehlo()
                if settings.smtp_username:
                    smtp.login(settings.smtp_username, settings.smtp_password or "")
            except (smtplib.SMTPException, OSError) as exc:
                raise EmailNotSent("Could not connect or sign in to the email server, so nothing was sent.") from exc
            refused = smtp.send_message(message)
    except EmailDeliveryError:
        raise
    except smtplib.SMTPConnectError as exc:
        raise EmailNotSent("Could not connect to the email server, so nothing was sent.") from exc
    except (smtplib.SMTPException, OSError) as exc:
        if isinstance(exc, (ConnectionRefusedError, socket.gaierror)):
            raise EmailNotSent("Could not reach the email server, so nothing was sent.") from exc
        raise EmailDeliveryError("The SMTP provider did not confirm the delivery outcome.") from exc
    if refused:
        raise EmailDeliveryRejected("The SMTP provider rejected the recipient.")
