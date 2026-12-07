from django.conf import settings
from django.core.mail import send_mail

from .models import Notification


def create_notification(
    *,
    recipient,
    category: str,
    title: str,
    message: str,
    organization=None,
    action_url: str = "",
    send_email_alert: bool = False,
):
    """Create an in-app notification and optionally dispatch an email via Django backend."""
    if recipient is None:
        return None
    notification = Notification.objects.create(
        organization=organization,
        recipient=recipient,
        category=category,
        title=title[:180],
        message=message,
        action_url=action_url[:300],
    )
    if send_email_alert and getattr(recipient, "email", ""):
        send_mail(
            subject=f"[HireLens AI] {title}",
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[recipient.email],
            fail_silently=True,
        )
    return notification
