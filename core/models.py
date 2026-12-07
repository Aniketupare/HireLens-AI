from django.conf import settings
from django.db import models

from accounts.models import Organization


class TimeStampedModel(models.Model):
    """Abstract base model adding created_at and updated_at timestamps."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Notification(models.Model):
    """Database-backed in-app notification for workspace and candidate events."""

    class Category(models.TextChoices):
        INTERVIEW_SCHEDULED = "interview_scheduled", "Interview Scheduled"
        INTERVIEWER_ASSIGNED = "interviewer_assigned", "Interviewer Assigned"
        INTERVIEW_RESCHEDULED = "interview_rescheduled", "Interview Rescheduled"
        INTERVIEW_CANCELLED = "interview_cancelled", "Interview Cancelled"
        EVALUATION_PENDING = "evaluation_pending", "Evaluation Pending"
        EVALUATION_SUBMITTED = "evaluation_submitted", "Evaluation Submitted"
        GENERAL = "general", "General"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="notifications",
    )
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    category = models.CharField(
        max_length=35,
        choices=Category.choices,
        default=Category.GENERAL,
    )
    title = models.CharField(max_length=180)
    message = models.TextField()
    action_url = models.CharField(max_length=300, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["recipient", "is_read", "created_at"]),
        ]

    def __str__(self):
        return f"{self.title} -> {self.recipient.email}"
