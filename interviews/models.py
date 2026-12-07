from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django_mongodb_backend.fields import ArrayField

from accounts.models import Organization
from recruitment.models import CandidateProfile, Job, JobApplication


class InterviewTemplate(models.Model):
    """Reusable organization-scoped question set and evaluation criteria."""

    class RoundType(models.TextChoices):
        SCREENING = "screening", "Screening"
        TECHNICAL = "technical", "Technical"
        PROJECT_REVIEW = "project_review", "Project Review"
        CODING_DISCUSSION = "coding_discussion", "Coding Discussion"
        BEHAVIORAL = "behavioral", "Behavioral"
        PANEL_FINAL = "panel_final", "Panel Final"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="interview_templates",
    )
    name = models.CharField(max_length=150)
    round_type = models.CharField(
        max_length=30,
        choices=RoundType.choices,
        default=RoundType.TECHNICAL,
    )
    description = models.TextField(blank=True)
    evaluation_criteria = ArrayField(
        models.CharField(max_length=120), default=list, blank=True
    )
    # Ordered list of dicts: {id, order, category, difficulty, prompt, expected_points}
    questions = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_interview_templates",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["organization", "round_type", "created_at"]),
        ]

    def __str__(self):
        return f"{self.name} ({self.organization.name})"


class InterviewRound(models.Model):
    """Configured interview round definition for a job posting."""

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="interview_rounds",
    )
    job = models.ForeignKey(
        Job,
        on_delete=models.CASCADE,
        related_name="interview_rounds",
    )
    round_number = models.PositiveSmallIntegerField(default=1)
    name = models.CharField(max_length=120)
    default_duration_minutes = models.PositiveSmallIntegerField(default=45)
    template = models.ForeignKey(
        InterviewTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="job_rounds",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["round_number", "created_at"]
        indexes = [
            models.Index(fields=["organization", "job", "round_number"]),
        ]

    def __str__(self):
        return f"Round {self.round_number}: {self.name} ({self.job.title})"


class Interview(models.Model):
    """Human-led interview session supporting multiple rounds, panels, and video links."""

    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"
        IN_PROGRESS = "in_progress", "In Progress"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"
        RESCHEDULED = "rescheduled", "Rescheduled"
        NO_SHOW = "no_show", "No-Show"

    class MeetingProvider(models.TextChoices):
        NONE = "none", "Not Configured"
        DAILY = "daily", "Daily.co Private Room"
        MANUAL_HTTPS = "manual_https", "Manual HTTPS Link (External)"

    ACTIVE_STATUSES = {
        Status.SCHEDULED,
        Status.RESCHEDULED,
        Status.IN_PROGRESS,
    }

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="interviews",
    )
    application = models.ForeignKey(
        JobApplication,
        on_delete=models.CASCADE,
        related_name="interviews",
    )
    candidate_profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.CASCADE,
        related_name="interviews",
    )
    interview_round = models.ForeignKey(
        InterviewRound,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="interviews",
    )
    round_number = models.PositiveSmallIntegerField(default=1)
    title = models.CharField(max_length=180)
    round_name = models.CharField(max_length=120)
    template = models.ForeignKey(
        InterviewTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="interviews",
    )
    # Immutable snapshot of questions and criteria used in this interview
    question_snapshot = models.JSONField(default=list, blank=True)
    evaluation_criteria_snapshot = ArrayField(
        models.CharField(max_length=120), default=list, blank=True
    )
    scheduled_start = models.DateTimeField()
    scheduled_end = models.DateTimeField()
    duration_minutes = models.PositiveSmallIntegerField(default=45)
    timezone_name = models.CharField(max_length=64, default="UTC")
    instructions = models.TextField(blank=True)
    meeting_provider = models.CharField(
        max_length=25,
        choices=MeetingProvider.choices,
        default=MeetingProvider.NONE,
    )
    meeting_room_name = models.CharField(max_length=120, blank=True)
    meeting_room_url = models.URLField(blank=True)
    meeting_is_private = models.BooleanField(default=False)
    meeting_expires_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=25,
        choices=Status.choices,
        default=Status.SCHEDULED,
    )
    status_reason = models.TextField(blank=True)
    calendar_sequence = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_interviews",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["scheduled_start"]
        indexes = [
            models.Index(fields=["organization", "scheduled_start", "status"]),
            models.Index(fields=["organization", "application", "round_number"]),
            models.Index(fields=["candidate_profile", "scheduled_start"]),
        ]

    def is_within_join_window(self, now=None) -> bool:
        if self.status not in self.ACTIVE_STATUSES:
            return False
        if not self.meeting_room_url:
            return False
        now = now or timezone.now()
        before_mins = getattr(settings, "INTERVIEW_JOIN_WINDOW_BEFORE_MINUTES", 15)
        after_mins = getattr(settings, "INTERVIEW_JOIN_WINDOW_AFTER_MINUTES", 30)
        window_start = self.scheduled_start - timedelta(minutes=before_mins)
        window_end = self.scheduled_end + timedelta(minutes=after_mins)
        if self.meeting_expires_at and now > self.meeting_expires_at:
            return False
        return window_start <= now <= window_end

    def __str__(self):
        return f"{self.title} - {self.candidate_profile.full_name} ({self.get_status_display()})"


class InterviewAssignment(models.Model):
    """Panel assignment connecting an Interview and an organization Interviewer."""

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="interview_assignments",
    )
    interview = models.ForeignKey(
        Interview,
        on_delete=models.CASCADE,
        related_name="assignments",
    )
    interviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="interview_assignments",
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="assigned_interview_panels",
    )
    is_lead = models.BooleanField(default=False)
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_lead", "assigned_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["interview", "interviewer"],
                name="unique_interview_interviewer_assignment",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "interviewer", "assigned_at"]),
        ]

    def __str__(self):
        return f"{self.interviewer.full_name} -> {self.interview.title}"


class InterviewNote(models.Model):
    """Interviewer working notes, asked-question flags, and candidate answer summaries."""

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="interview_notes",
    )
    interview = models.ForeignKey(
        Interview,
        on_delete=models.CASCADE,
        related_name="notes",
    )
    interviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="interview_notes",
    )
    # List of dicts: {question_id, prompt, asked, candidate_answer}
    question_responses = models.JSONField(default=list, blank=True)
    observations = models.TextField(blank=True)
    is_draft = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["interview", "interviewer"],
                name="unique_interview_interviewer_note",
            ),
        ]

    def __str__(self):
        return f"Notes by {self.interviewer.full_name} ({self.interview.title})"


class InterviewEvaluation(models.Model):
    """Structured individual panelist evaluation with mandatory recommendation reason."""

    class Recommendation(models.TextChoices):
        SELECT = "select", "Select"
        REJECT = "reject", "Reject"
        HOLD = "hold", "Hold"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="interview_evaluations",
    )
    interview = models.ForeignKey(
        Interview,
        on_delete=models.CASCADE,
        related_name="evaluations",
    )
    interviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="interview_evaluations",
    )
    technical_understanding_score = models.PositiveSmallIntegerField(null=True, blank=True)
    problem_solving_score = models.PositiveSmallIntegerField(null=True, blank=True)
    communication_score = models.PositiveSmallIntegerField(null=True, blank=True)
    custom_criteria_scores = models.JSONField(default=dict, blank=True)
    strengths = models.TextField()
    areas_for_improvement = models.TextField(blank=True)
    recommendation = models.CharField(max_length=20, choices=Recommendation.choices)
    recommendation_reason = models.TextField()
    additional_comments = models.TextField(blank=True)
    revision_history = models.JSONField(default=list, blank=True)
    submitted_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-submitted_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["interview", "interviewer"],
                name="unique_interview_interviewer_evaluation",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "interview"]),
            models.Index(fields=["organization", "recommendation"]),
        ]

    def clean(self):
        super().clean()
        if not (self.recommendation_reason or "").strip():
            raise ValidationError(
                {"recommendation_reason": "A written reason is mandatory for every recommendation."}
            )
        if not (self.strengths or "").strip():
            raise ValidationError({"strengths": "Please summarize observed strengths."})

    def save(self, *args, **kwargs):
        self.recommendation_reason = (self.recommendation_reason or "").strip()
        self.strengths = (self.strengths or "").strip()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.interviewer.full_name}: {self.get_recommendation_display()} ({self.interview.title})"
