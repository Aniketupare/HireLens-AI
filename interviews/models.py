from datetime import timedelta
import hashlib
import json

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
    strengths = models.TextField(blank=True)
    areas_for_improvement = models.TextField(blank=True)
    assessment_evidence = models.TextField(blank=True)
    recommendation = models.CharField(
        max_length=20, choices=Recommendation.choices, blank=True
    )
    recommendation_reason = models.TextField(blank=True)
    additional_comments = models.TextField(blank=True)
    is_draft = models.BooleanField(default=False)
    revision_history = models.JSONField(default=list, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-submitted_at", "-updated_at"]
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
        if not self.is_draft:
            if not (self.recommendation or "").strip():
                raise ValidationError(
                    {"recommendation": "Select, Reject, or Hold recommendation is required."}
                )
            if not (self.recommendation_reason or "").strip():
                raise ValidationError(
                    {"recommendation_reason": "A written reason is mandatory for every recommendation."}
                )
            if not (self.strengths or "").strip():
                raise ValidationError({"strengths": "Please summarize observed strengths."})

    def save(self, *args, **kwargs):
        self.recommendation_reason = (self.recommendation_reason or "").strip()
        self.strengths = (self.strengths or "").strip()
        self.assessment_evidence = (self.assessment_evidence or "").strip()
        if not self.is_draft and self.submitted_at is None:
            self.submitted_at = timezone.now()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        label = "Draft" if self.is_draft else self.get_recommendation_display()
        return f"{self.interviewer.full_name}: {label} ({self.interview.title})"


class ClarificationThread(models.Model):
    """Confidential HR / Senior HR clarification request and assigned interviewer reply."""

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        ANSWERED = "answered", "Answered"
        RESOLVED = "resolved", "Resolved"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="clarification_threads",
    )
    application = models.ForeignKey(
        JobApplication,
        on_delete=models.CASCADE,
        related_name="clarification_threads",
    )
    interview = models.ForeignKey(
        Interview,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="clarification_threads",
    )
    evaluation = models.ForeignKey(
        InterviewEvaluation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="clarification_threads",
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="requested_clarifications",
    )
    target_interviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_clarifications",
    )
    question = models.TextField()
    # Chronological list of {author_id, author_name, author_role, body, created_at}
    replies = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="resolved_clarifications",
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["organization", "application", "status"]),
            models.Index(fields=["organization", "target_interviewer", "status"]),
        ]

    def __str__(self):
        return f"Clarification on {self.application.candidate_profile.full_name} ({self.get_status_display()})"


class CandidateFeedback(models.Model):
    """Human-verified candidate feedback with strict approval-version gate before publication."""

    class SourceType(models.TextChoices):
        AI_ASSISTED = "ai_assisted", "AI Draft Verified by Humans"
        MANUAL = "manual", "Manual Human Feedback"

    class WorkflowStatus(models.TextChoices):
        DRAFT = "draft", "Draft"
        INTERVIEWER_REVIEWED = "interviewer_reviewed", "Interviewer Reviewed"
        HR_REVIEWED = "hr_reviewed", "HR Reviewed (Awaiting Senior HR Approval)"
        RETURNED = "returned_for_correction", "Returned for Correction"
        APPROVED = "approved", "Approved by Senior HR"
        PUBLISHED = "published", "Published to Candidate"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="candidate_feedbacks",
    )
    application = models.OneToOneField(
        JobApplication,
        on_delete=models.CASCADE,
        related_name="candidate_feedback",
    )
    interview = models.ForeignKey(
        Interview,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="candidate_feedbacks",
    )
    source_artifact = models.ForeignKey(
        "ai_assistant.AIArtifact",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="linked_feedbacks",
    )
    source_type = models.CharField(
        max_length=25,
        choices=SourceType.choices,
        default=SourceType.MANUAL,
    )
    workflow_status = models.CharField(
        max_length=30,
        choices=WorkflowStatus.choices,
        default=WorkflowStatus.DRAFT,
    )
    outcome_label = models.CharField(max_length=50, blank=True)
    interview_round_label = models.CharField(max_length=120, blank=True)
    strengths = models.TextField(blank=True)
    areas_for_improvement = models.TextField(blank=True)
    assessment_gaps = models.TextField(blank=True)
    outcome_explanation = models.TextField()
    actionable_suggestions = models.TextField(blank=True)
    version_number = models.PositiveIntegerField(default=1)
    approved_version_number = models.PositiveIntegerField(null=True, blank=True)
    approved_content_hash = models.CharField(max_length=64, blank=True)
    is_published = models.BooleanField(default=False)
    return_reason = models.TextField(blank=True)
    original_ai_snapshot = models.JSONField(default=dict, blank=True)
    revision_history = models.JSONField(default=list, blank=True)
    interviewer_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="interviewer_reviewed_feedbacks",
    )
    interviewer_reviewed_at = models.DateTimeField(null=True, blank=True)
    hr_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="hr_reviewed_feedbacks",
    )
    hr_reviewed_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_feedbacks",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="published_feedbacks",
    )
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["organization", "workflow_status", "updated_at"]),
            models.Index(fields=["organization", "is_published"]),
        ]

    def compute_content_hash(self) -> str:
        payload = {
            "outcome_label": (self.outcome_label or "").strip(),
            "interview_round_label": (self.interview_round_label or "").strip(),
            "strengths": (self.strengths or "").strip(),
            "areas_for_improvement": (self.areas_for_improvement or "").strip(),
            "assessment_gaps": (self.assessment_gaps or "").strip(),
            "outcome_explanation": (self.outcome_explanation or "").strip(),
            "actionable_suggestions": (self.actionable_suggestions or "").strip(),
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()

    def is_exact_approved_version(self) -> bool:
        return bool(
            self.workflow_status in {self.WorkflowStatus.APPROVED, self.WorkflowStatus.PUBLISHED}
            and self.approved_by_id
            and self.approved_version_number == self.version_number
            and self.approved_content_hash == self.compute_content_hash()
        )

    def invalidate_approval(self):
        self.approved_by = None
        self.approved_at = None
        self.approved_version_number = None
        self.approved_content_hash = ""
        self.is_published = False

    def __str__(self):
        return f"Feedback for {self.application.candidate_profile.full_name} ({self.get_workflow_status_display()})"


class HiringDecision(models.Model):
    """Final human-led hiring decision with mandatory reason and Senior HR approval gate."""

    class Decision(models.TextChoices):
        SELECTED = "selected", "Selected"
        REJECTED = "rejected", "Rejected"
        ON_HOLD = "on_hold", "On Hold"

    class WorkflowStatus(models.TextChoices):
        PROPOSED = "proposed", "Proposed (Awaiting Senior HR Approval)"
        APPROVED = "approved", "Approved Final Decision"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="hiring_decisions",
    )
    candidate_profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.CASCADE,
        related_name="hiring_decisions",
    )
    application = models.OneToOneField(
        JobApplication,
        on_delete=models.CASCADE,
        related_name="hiring_decision",
    )
    relevant_interview_ids = models.JSONField(default=list, blank=True)
    panel_recommendations_snapshot = models.JSONField(default=list, blank=True)
    decision = models.CharField(max_length=20, choices=Decision.choices)
    decision_reason = models.TextField()
    overrides_panel = models.BooleanField(default=False)
    status = models.CharField(
        max_length=20,
        choices=WorkflowStatus.choices,
        default=WorkflowStatus.PROPOSED,
    )
    proposed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="proposed_hiring_decisions",
    )
    proposed_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_hiring_decisions",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    associated_feedback = models.OneToOneField(
        CandidateFeedback,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="hiring_decision",
    )
    revision_history = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["organization", "status", "updated_at"]),
            models.Index(fields=["organization", "decision", "approved_at"]),
        ]

    def clean(self):
        super().clean()
        if not (self.decision_reason or "").strip():
            raise ValidationError(
                {"decision_reason": "A mandatory written reason is required for every hiring decision."}
            )
        if self.status == self.WorkflowStatus.APPROVED and not self.approved_by_id:
            raise ValidationError("Approved decisions must record the approving Senior HR user.")

    def save(self, *args, **kwargs):
        self.decision_reason = (self.decision_reason or "").strip()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.candidate_profile.full_name}: {self.get_decision_display()} ({self.get_status_display()})"


class CandidateAppeal(models.Model):
    """Human review appeal submitted by a candidate for their own rejected application."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        UNDER_REVIEW = "under_review", "Under Review"
        RESOLVED = "resolved", "Resolved"

    class ResolutionOutcome(models.TextChoices):
        UPHELD = "upheld", "Original Decision Upheld"
        REVISED = "revised", "Decision Revised"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="candidate_appeals",
    )
    candidate_profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.CASCADE,
        related_name="appeals",
    )
    application = models.ForeignKey(
        JobApplication,
        on_delete=models.CASCADE,
        related_name="appeals",
    )
    hiring_decision = models.ForeignKey(
        HiringDecision,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="appeals",
    )
    appeal_reason = models.TextField()
    submitted_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    resolution_outcome = models.CharField(
        max_length=20, choices=ResolutionOutcome.choices, blank=True
    )
    revised_decision = models.CharField(
        max_length=20, choices=HiringDecision.Decision.choices, blank=True
    )
    hr_response = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_appeals",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-submitted_at"]
        indexes = [
            models.Index(fields=["organization", "application", "status"]),
            models.Index(fields=["organization", "status", "submitted_at"]),
        ]

    def __str__(self):
        return f"Appeal by {self.candidate_profile.full_name} ({self.get_status_display()})"
