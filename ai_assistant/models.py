from django.conf import settings
from django.db import models

from accounts.models import Organization
from interviews.models import Interview
from recruitment.models import (
    CandidatePersonalProfile,
    CandidateProfile,
    Job,
    JobApplication,
    ResumeDocument,
)


class AIArtifact(models.Model):
    """Saved grounded AI output with human review state and revision history."""

    class OutputType(models.TextChoices):
        RESUME_ANALYSIS = "resume_analysis", "AI Resume Analysis"
        CANDIDATE_OVERVIEW = "candidate_overview", "AI Candidate Overview"
        QUESTION_SUGGESTIONS = "question_suggestions", "AI Question Suggestions"
        FOLLOWUP_SUGGESTIONS = "followup_suggestions", "Adaptive Follow-Up Questions"
        INTERVIEW_SUMMARY = "interview_summary", "AI Interview Summary"
        FEEDBACK_DRAFT = "feedback_draft", "AI Feedback Draft"
        RESUME_SEARCH = "resume_search", "AI Natural-Language Search"
        RECRUITMENT_ASSISTANT = "recruitment_assistant", "AI Recruitment Assistant"

    class GenerationStatus(models.TextChoices):
        GENERATED = "generated", "AI Generated (Gemini)"
        FALLBACK = "fallback", "Deterministic Fallback (AI Unavailable)"
        FAILED = "failed", "Failed"

    class ReviewStatus(models.TextChoices):
        DRAFT = "draft", "AI Draft (Unreviewed)"
        HUMAN_EDITED = "human_edited", "Human Edited"
        APPROVED = "approved", "Reviewed / Confirmed"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ai_artifacts",
    )
    candidate_profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ai_artifacts",
    )
    personal_profile = models.ForeignKey(
        CandidatePersonalProfile,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ai_artifacts",
    )
    resume_document = models.ForeignKey(
        ResumeDocument,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_artifacts",
    )
    application = models.ForeignKey(
        JobApplication,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_artifacts",
    )
    interview = models.ForeignKey(
        Interview,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ai_artifacts",
    )
    job = models.ForeignKey(
        Job,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ai_artifacts",
    )
    output_type = models.CharField(max_length=40, choices=OutputType.choices)
    generation_status = models.CharField(
        max_length=20,
        choices=GenerationStatus.choices,
        default=GenerationStatus.GENERATED,
    )
    review_status = models.CharField(
        max_length=20,
        choices=ReviewStatus.choices,
        default=ReviewStatus.DRAFT,
    )
    model_identifier = models.CharField(max_length=80, blank=True)
    input_fingerprint = models.CharField(max_length=64, blank=True, db_index=True)
    structured_output = models.JSONField(default=dict, blank=True)
    human_edited_output = models.JSONField(default=dict, blank=True)
    source_references = models.JSONField(default=dict, blank=True)
    revision_history = models.JSONField(default=list, blank=True)
    error_message = models.TextField(blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="requested_ai_artifacts",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_ai_artifacts",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    generated_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-generated_at"]
        indexes = [
            models.Index(fields=["organization", "output_type", "generated_at"]),
            models.Index(
                fields=["organization", "candidate_profile", "output_type", "generated_at"]
            ),
            models.Index(
                fields=["organization", "interview", "output_type", "generated_at"]
            ),
        ]

    def __str__(self):
        return f"{self.get_output_type_display()} ({self.get_generation_status_display()})"


class AssistantChatMessage(models.Model):
    """Organization- and user-scoped HR Recruitment Assistant chat history."""

    class Role(models.TextChoices):
        USER = "user", "HR User"
        ASSISTANT = "assistant", "AI Recruitment Assistant"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="assistant_messages",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="assistant_messages",
    )
    role = models.CharField(max_length=20, choices=Role.choices)
    content = models.TextField()
    structured_payload = models.JSONField(default=dict, blank=True)
    model_identifier = models.CharField(max_length=80, blank=True)
    generation_status = models.CharField(
        max_length=20,
        choices=AIArtifact.GenerationStatus.choices,
        default=AIArtifact.GenerationStatus.GENERATED,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["organization", "user", "created_at"]),
        ]

    def __str__(self):
        return f"{self.role}: {self.content[:40]}"
