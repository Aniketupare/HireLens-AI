from django.conf import settings
from django.db import models

from accounts.models import Organization
from recruitment.models import CandidatePersonalProfile, CandidateProfile


class GitHubAnalysis(models.Model):
    """Advisory GitHub repository, code quality, and resume skill evidence record."""

    class AvailabilityStatus(models.TextChoices):
        ANALYZED = "analyzed", "Analyzed"
        NO_USERNAME = "no_username", "No GitHub Profile Provided"
        NOT_FOUND = "not_found", "GitHub Profile Not Found"
        NO_PUBLIC_REPOS = "no_public_repos", "No Public Repositories"
        RATE_LIMITED = "rate_limited", "GitHub API Rate Limited"
        ERROR = "error", "Analysis Unavailable"

    DEFAULT_NEUTRAL_NOTICE = (
        "Missing or limited public GitHub evidence must not be treated as dishonesty "
        "or lack of competence. Private, workplace, or academic projects may not be visible on GitHub."
    )

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="github_analyses",
    )
    candidate_profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="github_analyses",
    )
    personal_profile = models.ForeignKey(
        CandidatePersonalProfile,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="github_analyses",
    )
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="triggered_github_analyses",
    )
    github_username = models.CharField(max_length=100, blank=True)
    normalized_profile_url = models.URLField(blank=True)
    availability_status = models.CharField(
        max_length=25,
        choices=AvailabilityStatus.choices,
        default=AvailabilityStatus.NO_USERNAME,
    )
    status_message = models.TextField(blank=True)
    neutral_notice = models.CharField(
        max_length=320,
        default=DEFAULT_NEUTRAL_NOTICE,
    )
    profile_summary = models.JSONField(default=dict, blank=True)
    repositories = models.JSONField(default=list, blank=True)
    languages_distribution = models.JSONField(default=dict, blank=True)
    detected_technologies = models.JSONField(default=list, blank=True)
    code_quality_summary = models.JSONField(default=dict, blank=True)
    skill_verification = models.JSONField(default=list, blank=True)
    skill_coverage = models.JSONField(default=dict, blank=True)
    coverage_limitations = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["organization", "candidate_profile", "created_at"]),
            models.Index(fields=["personal_profile", "created_at"]),
            models.Index(fields=["github_username", "created_at"]),
        ]

    def __str__(self):
        target = self.github_username or "no-github"
        return f"GitHubAnalysis({target}: {self.availability_status})"
