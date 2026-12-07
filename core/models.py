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
        CLARIFICATION_REQUESTED = "clarification_requested", "Clarification Requested"
        CLARIFICATION_ANSWERED = "clarification_answered", "Clarification Answered"
        FEEDBACK_READY_FOR_REVIEW = "feedback_ready_for_review", "Feedback Ready for Review"
        FEEDBACK_RETURNED = "feedback_returned", "Feedback Returned for Correction"
        DECISION_PROPOSED = "decision_proposed", "Decision Proposed"
        DECISION_APPROVED = "decision_approved", "Hiring Decision Approved"
        FEEDBACK_PUBLISHED = "feedback_published", "Candidate Feedback Published"
        APPEAL_SUBMITTED = "appeal_submitted", "Candidate Appeal Submitted"
        APPEAL_RESOLVED = "appeal_resolved", "Candidate Appeal Resolved"
        OFFER_APPROVED = "offer_approved", "Offer Approved"
        OFFER_ISSUED = "offer_issued", "Offer Issued"
        OFFER_RESPONDED = "offer_responded", "Offer Responded"
        ONBOARDING_UPDATED = "onboarding_updated", "Onboarding Updated"
        JOINING_DOCUMENT_REVIEWED = "joining_document_reviewed", "Joining Document Reviewed"
        JOINING_CONFIRMED = "joining_confirmed", "Candidate Joining Confirmed"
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
