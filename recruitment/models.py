import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.utils import timezone
from django_mongodb_backend.fields import ArrayField

from accounts.models import Organization, UserManager


def get_protected_storage():
    """Return non-public storage for private resumes outside MEDIA_ROOT."""
    return FileSystemStorage(location=settings.PROTECTED_UPLOADS_ROOT)


def resume_upload_path(instance, filename):
    """Generate a collision-free, non-executable storage path for uploaded resumes."""
    ext = Path(filename).suffix.lower()
    if ext not in {".pdf", ".docx"}:
        ext = ".bin"
    scope = str(instance.organization_id) if instance.organization_id else f"user_{instance.uploaded_by_id or 'anon'}"
    return f"resumes/{scope}/{uuid.uuid4().hex}{ext}"


class Job(models.Model):
    """Organization-scoped job posting."""

    class EmploymentType(models.TextChoices):
        FULL_TIME = "full_time", "Full-time"
        PART_TIME = "part_time", "Part-time"
        CONTRACT = "contract", "Contract"
        INTERNSHIP = "internship", "Internship"

    class WorkMode(models.TextChoices):
        REMOTE = "remote", "Remote"
        HYBRID = "hybrid", "Hybrid"
        ONSITE = "onsite", "Onsite"

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"
        CLOSED = "closed", "Closed"

    class ExtractionSource(models.TextChoices):
        DETERMINISTIC = "deterministic", "Deterministic Parser"
        AI_GEMINI = "ai_gemini", "AI Structured Extraction (Gemini)"
        FALLBACK_DETERMINISTIC = "fallback_deterministic", "Deterministic Fallback (AI Unavailable)"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="jobs",
    )
    title = models.CharField(max_length=180)
    department = models.CharField(max_length=100)
    employment_type = models.CharField(
        max_length=20,
        choices=EmploymentType.choices,
        default=EmploymentType.FULL_TIME,
    )
    work_mode = models.CharField(
        max_length=20,
        choices=WorkMode.choices,
        default=WorkMode.ONSITE,
    )
    location = models.CharField(max_length=120)
    description = models.TextField()
    responsibilities = models.TextField()
    required_skills = ArrayField(models.CharField(max_length=80), default=list, blank=True)
    preferred_skills = ArrayField(models.CharField(max_length=80), default=list, blank=True)
    min_experience_years = models.PositiveSmallIntegerField(default=0)
    education_requirements = models.CharField(max_length=200, blank=True)
    salary_range = models.CharField(max_length=100, blank=True)
    vacancies = models.PositiveSmallIntegerField(default=1)
    application_deadline = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.DRAFT,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_jobs",
    )
    published_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["organization", "status", "created_at"]),
            models.Index(fields=["status", "published_at"]),
        ]

    @property
    def is_deadline_passed(self) -> bool:
        if not self.application_deadline:
            return False
        return timezone.localdate() > self.application_deadline

    def accepts_applications(self) -> bool:
        return (
            self.status == self.Status.PUBLISHED
            and self.organization.is_active
            and not self.is_deadline_passed
        )

    def publish(self):
        self.status = self.Status.PUBLISHED
        if not self.published_at:
            self.published_at = timezone.now()
        self.closed_at = None

    def close(self):
        self.status = self.Status.CLOSED
        self.closed_at = timezone.now()

    def __str__(self):
        return f"{self.title} ({self.organization.name})"


class CandidatePersonalProfile(models.Model):
    """Self-managed profile for registered candidate users prior to/across applications."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="candidate_personal_profile",
    )
    location = models.CharField(max_length=120, blank=True)
    professional_summary = models.TextField(blank=True)
    education = models.JSONField(default=list, blank=True)
    experience = models.JSONField(default=list, blank=True)
    technical_skills = ArrayField(models.CharField(max_length=80), default=list, blank=True)
    projects = models.JSONField(default=list, blank=True)
    github_url = models.URLField(blank=True)
    linkedin_url = models.URLField(blank=True)
    portfolio_url = models.URLField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def completion_percentage(self) -> int:
        checks = [
            bool(self.user.full_name),
            bool(self.user.phone),
            bool(self.location),
            bool(self.professional_summary),
            bool(self.technical_skills),
            bool(self.experience),
            bool(self.education),
            bool(self.projects or self.github_url or self.linkedin_url or self.portfolio_url),
        ]
        return int(round((sum(checks) / len(checks)) * 100))

    def __str__(self):
        return f"Personal Profile: {self.user.email}"


class CandidateProfile(models.Model):
    """Organization-scoped candidate record; never merged across organizations."""

    class Source(models.TextChoices):
        CANDIDATE_PORTAL = "candidate_portal", "Candidate Portal"
        HR_IMPORT = "hr_import", "HR Bulk/Resume Import"
        HR_MANUAL = "hr_manual", "HR Manual Entry"

    class ExtractionSource(models.TextChoices):
        DETERMINISTIC = "deterministic", "Deterministic Parser"
        AI_GEMINI = "ai_gemini", "AI Structured Extraction (Gemini)"
        FALLBACK_DETERMINISTIC = "fallback_deterministic", "Deterministic Fallback (AI Unavailable)"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="candidate_profiles",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="org_candidate_profiles",
    )
    full_name = models.CharField(max_length=150)
    email = models.EmailField(max_length=254, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    location = models.CharField(max_length=120, blank=True)
    professional_summary = models.TextField(blank=True)
    education = models.JSONField(default=list, blank=True)
    experience = models.JSONField(default=list, blank=True)
    technical_skills = ArrayField(models.CharField(max_length=80), default=list, blank=True)
    projects = models.JSONField(default=list, blank=True)
    github_url = models.URLField(blank=True)
    linkedin_url = models.URLField(blank=True)
    portfolio_url = models.URLField(blank=True)
    source = models.CharField(
        max_length=30,
        choices=Source.choices,
        default=Source.CANDIDATE_PORTAL,
    )
    needs_manual_confirmation = models.BooleanField(default=False)
    fields_requiring_confirmation = ArrayField(
        models.CharField(max_length=64), default=list, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["organization", "email"]),
            models.Index(fields=["organization", "updated_at"]),
            models.Index(fields=["organization", "user"]),
        ]

    def clean(self):
        super().clean()
        normalized = UserManager.normalize_email(self.email)
        self.email = normalized
        if normalized and self.organization_id:
            exists = (
                CandidateProfile.objects.filter(
                    organization=self.organization, email=normalized
                )
                .exclude(pk=self.pk)
                .exists()
            )
            if exists:
                raise ValidationError(
                    "A candidate profile with this email already exists in your organization."
                )

    def save(self, *args, **kwargs):
        self.email = UserManager.normalize_email(self.email)
        self.full_name = (self.full_name or "").strip()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.full_name or 'Unconfirmed Candidate'} ({self.organization.name})"


class ResumeDocument(models.Model):
    """Versioned resume file stored in protected storage with extracted text & metadata."""

    class FileType(models.TextChoices):
        PDF = "pdf", "PDF"
        DOCX = "docx", "DOCX"

    class ProcessingStatus(models.TextChoices):
        PROCESSED = "processed", "Processed"
        NEEDS_REVIEW = "needs_review", "Processed (Needs Confirmation)"
        FAILED = "failed", "Failed"

    class ExtractionSource(models.TextChoices):
        DETERMINISTIC = "deterministic", "Deterministic Parser"
        AI_GEMINI = "ai_gemini", "AI Structured Extraction (Gemini)"
        FALLBACK_DETERMINISTIC = "fallback_deterministic", "Deterministic Fallback (AI Unavailable)"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="resumes",
    )
    candidate_profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="resumes",
    )
    personal_profile = models.ForeignKey(
        CandidatePersonalProfile,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="resumes",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_resumes",
    )
    version_number = models.PositiveIntegerField(default=1)
    is_current = models.BooleanField(default=True)
    file = models.FileField(storage=get_protected_storage, upload_to=resume_upload_path)
    original_filename = models.CharField(max_length=255)
    file_type = models.CharField(max_length=10, choices=FileType.choices)
    file_size_bytes = models.PositiveIntegerField(default=0)
    file_hash = models.CharField(max_length=64, db_index=True)
    extracted_text = models.TextField(blank=True)
    parsed_data = models.JSONField(default=dict, blank=True)
    fields_requiring_confirmation = ArrayField(
        models.CharField(max_length=64), default=list, blank=True
    )
    processing_status = models.CharField(
        max_length=20,
        choices=ProcessingStatus.choices,
        default=ProcessingStatus.PROCESSED,
    )
    extraction_source = models.CharField(
        max_length=30,
        choices=ExtractionSource.choices,
        default=ExtractionSource.DETERMINISTIC,
    )
    processing_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version_number", "-created_at"]
        indexes = [
            models.Index(fields=["organization", "candidate_profile", "version_number"]),
            models.Index(fields=["organization", "file_hash"]),
            models.Index(fields=["personal_profile", "version_number"]),
        ]

    def __str__(self):
        return f"{self.original_filename} (v{self.version_number})"


class JobApplication(models.Model):
    """ATS application linking a Job and an organization-scoped CandidateProfile."""

    class Status(models.TextChoices):
        APPLIED = "applied", "Applied"
        UNDER_REVIEW = "under_review", "Under Review"
        SHORTLISTED = "shortlisted", "Shortlisted"
        INTERVIEW_SCHEDULED = "interview_scheduled", "Interview Scheduled"
        INTERVIEW_COMPLETED = "interview_completed", "Interview Completed"
        DECISION_PENDING = "decision_pending", "Decision Pending"
        SELECTED = "selected", "Selected"
        REJECTED = "rejected", "Rejected"
        OFFERED = "offered", "Offered"
        HIRED = "hired", "Hired"
        WITHDRAWN = "withdrawn", "Withdrawn"

    # HR pre-decision pipeline transitions (final selection and rejection require Senior HR decision approval)
    PHASE3_HR_TRANSITIONS = {
        Status.APPLIED: {Status.UNDER_REVIEW, Status.SHORTLISTED, Status.DECISION_PENDING},
        Status.UNDER_REVIEW: {Status.APPLIED, Status.SHORTLISTED, Status.DECISION_PENDING},
        Status.SHORTLISTED: {Status.UNDER_REVIEW, Status.DECISION_PENDING},
        Status.INTERVIEW_COMPLETED: {Status.SHORTLISTED, Status.DECISION_PENDING},
    }

    PHASE3_CANDIDATE_WITHDRAWABLE = {
        Status.APPLIED,
        Status.UNDER_REVIEW,
        Status.SHORTLISTED,
        Status.INTERVIEW_SCHEDULED,
        Status.INTERVIEW_COMPLETED,
        Status.DECISION_PENDING,
    }

    class ExtractionSource(models.TextChoices):
        DETERMINISTIC = "deterministic", "Deterministic Parser"
        AI_GEMINI = "ai_gemini", "AI Structured Extraction (Gemini)"
        FALLBACK_DETERMINISTIC = "fallback_deterministic", "Deterministic Fallback (AI Unavailable)"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="applications",
    )
    job = models.ForeignKey(
        Job,
        on_delete=models.CASCADE,
        related_name="applications",
    )
    candidate_profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.CASCADE,
        related_name="applications",
    )
    resume_document = models.ForeignKey(
        ResumeDocument,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="applications",
    )
    status = models.CharField(
        max_length=30,
        choices=Status.choices,
        default=Status.APPLIED,
    )
    cover_note = models.TextField(blank=True)
    matched_skills = ArrayField(models.CharField(max_length=80), default=list, blank=True)
    missing_required_skills = ArrayField(
        models.CharField(max_length=80), default=list, blank=True
    )
    skill_match_percent = models.FloatField(default=0.0)
    is_shortlisted = models.BooleanField(default=False)
    applied_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-applied_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["job", "candidate_profile"],
                name="unique_job_candidate_application",
            ),
        ]
        indexes = [
            models.Index(fields=["organization", "status", "applied_at"]),
            models.Index(fields=["organization", "job", "status"]),
            models.Index(fields=["organization", "candidate_profile", "applied_at"]),
        ]

    def can_hr_transition_to(self, new_status: str) -> bool:
        return new_status in self.PHASE3_HR_TRANSITIONS.get(self.status, set())

    def can_candidate_withdraw(self) -> bool:
        return self.status in self.PHASE3_CANDIDATE_WITHDRAWABLE

    def __str__(self):
        return f"{self.candidate_profile.full_name} -> {self.job.title} ({self.status})"


class InternalNote(models.Model):
    """Confidential HR / Senior HR internal notes; never exposed to candidates."""

    class ExtractionSource(models.TextChoices):
        DETERMINISTIC = "deterministic", "Deterministic Parser"
        AI_GEMINI = "ai_gemini", "AI Structured Extraction (Gemini)"
        FALLBACK_DETERMINISTIC = "fallback_deterministic", "Deterministic Fallback (AI Unavailable)"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="internal_notes",
    )
    candidate_profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.CASCADE,
        related_name="internal_notes",
    )
    application = models.ForeignKey(
        JobApplication,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="internal_notes",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="authored_internal_notes",
    )
    author_name = models.CharField(max_length=150)
    content = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["organization", "candidate_profile", "created_at"]),
        ]

    def __str__(self):
        return f"Note on {self.candidate_profile.full_name} by {self.author_name}"


class CandidateTimelineQuerySet(models.QuerySet):
    """Enforce immutability against bulk updates and accidental deletions."""

    def update(self, **kwargs):
        raise ValidationError(
            "CandidateTimelineEvent records are immutable and cannot be bulk-updated."
        )

    def delete(self):
        raise ValidationError(
            "Direct deletion of CandidateTimelineEvent records is blocked; use authorized erasure."
        )

    def authorized_erase(self):
        """Explicitly erase selected timeline records under authorized data-erasure workflows."""
        return super().delete()


class CandidateTimelineManager(models.Manager):
    def get_queryset(self):
        return CandidateTimelineQuerySet(self.model, using=self._db)


class CandidateTimelineEvent(models.Model):
    """Immutable, append-only candidate recruitment history timeline."""

    class EventType(models.TextChoices):
        # Phase 3 events
        CANDIDATE_IMPORTED = "candidate_imported", "Candidate Imported"
        CANDIDATE_APPLIED = "candidate_applied", "Candidate Applied"
        RESUME_UPLOADED = "resume_uploaded", "Resume Uploaded"
        RESUME_UPDATED = "resume_updated", "Resume Updated"
        APPLICATION_REVIEWED = "application_reviewed", "Application Reviewed"
        CANDIDATE_SHORTLISTED = "candidate_shortlisted", "Candidate Shortlisted"
        APPLICATION_STATUS_CHANGED = "application_status_changed", "Application Status Changed"
        INTERNAL_NOTE_ADDED = "internal_note_added", "Internal Note Added"
        # Reserved future-phase event types (Phases 4-8)
        GITHUB_ANALYZED = "github_analyzed", "GitHub Analyzed"
        INTERVIEW_SCHEDULED = "interview_scheduled", "Interview Scheduled"
        INTERVIEWERS_ASSIGNED = "interviewers_assigned", "Interviewers Assigned"
        MEETING_ROOM_CREATED = "meeting_room_created", "Meeting Room Created"
        INTERVIEW_RESCHEDULED = "interview_rescheduled", "Interview Rescheduled"
        INTERVIEW_CANCELLED = "interview_cancelled", "Interview Cancelled"
        INTERVIEW_STARTED = "interview_started", "Interview Started"
        INTERVIEW_COMPLETED = "interview_completed", "Interview Completed"
        INTERVIEW_ROUND_COMPLETED = "interview_round_completed", "Interview Round Completed"
        EVALUATION_SUBMITTED = "evaluation_submitted", "Evaluation Submitted"
        EVALUATION_REVISED = "evaluation_revised", "Evaluation Revised"
        RECOMMENDATION_SUBMITTED = "recommendation_submitted", "Interviewer Recommendation Submitted"
        CLARIFICATION_REQUESTED = "clarification_requested", "Clarification Requested"
        CLARIFICATION_ANSWERED = "clarification_answered", "Clarification Answered"
        CLARIFICATION_RESOLVED = "clarification_resolved", "Clarification Resolved"
        AI_OVERVIEW_GENERATED = "ai_overview_generated", "AI Overview Generated"
        AI_SUMMARY_GENERATED = "ai_summary_generated", "AI Interview Summary Generated"
        AI_FEEDBACK_DRAFTED = "ai_feedback_drafted", "AI Feedback Drafted"
        FEEDBACK_GENERATED = "feedback_generated", "Feedback Draft Generated"
        FEEDBACK_EDITED = "feedback_edited", "Feedback Edited"
        FEEDBACK_REVIEWED = "feedback_reviewed", "Feedback Reviewed"
        FEEDBACK_RETURNED = "feedback_returned", "Feedback Returned for Correction"
        FEEDBACK_APPROVED = "feedback_approved", "Feedback Approved"
        FEEDBACK_PUBLISHED = "feedback_published", "Candidate Feedback Published"
        FINAL_DECISION_PROPOSED = "final_decision_proposed", "Final Decision Proposed"
        FINAL_DECISION_APPROVED = "final_decision_approved", "Final Decision Approved"
        FINAL_DECISION_MADE = "final_decision_made", "Final Decision Made"
        CANDIDATE_APPEAL_SUBMITTED = "candidate_appeal_submitted", "Candidate Appeal Submitted"
        APPEAL_REVIEWED = "appeal_reviewed", "Appeal Reviewed"
        DECISION_REVISED = "decision_revised", "Decision Revised"
        TALENT_POOL_ADDED = "talent_pool_added", "Added to Talent Pool"
        TALENT_POOL_ARCHIVED = "talent_pool_archived", "Archived from Talent Pool"
        OFFER_DRAFTED = "offer_drafted", "Offer Drafted"
        OFFER_APPROVED = "offer_approved", "Offer Approved"
        OFFER_ISSUED = "offer_issued", "Offer Issued"
        OFFER_ACCEPTED = "offer_accepted", "Offer Accepted"
        OFFER_DECLINED = "offer_declined", "Offer Declined"
        OFFER_WITHDRAWN_OR_EXPIRED = "offer_withdrawn_or_expired", "Offer Withdrawn or Expired"
        ONBOARDING_INITIATED = "onboarding_initiated", "Onboarding Initiated"
        JOINING_DOCUMENT_SUBMITTED = "joining_document_submitted", "Joining Document Submitted"
        JOINING_DOCUMENT_REVIEWED = "joining_document_reviewed", "Joining Document Reviewed"
        CHECKLIST_ITEM_COMPLETED = "checklist_item_completed", "Checklist Item Completed"
        JOINING_DATE_UPDATED = "joining_date_updated", "Joining Date Updated"
        CANDIDATE_JOINING_CONFIRMED = "candidate_joining_confirmed", "Candidate Joining Confirmed"
        ONBOARDING_COMPLETED = "onboarding_completed", "Onboarding Completed"
        ONBOARDING_UPDATED = "onboarding_updated", "Onboarding Updated"

    class ExtractionSource(models.TextChoices):
        DETERMINISTIC = "deterministic", "Deterministic Parser"
        AI_GEMINI = "ai_gemini", "AI Structured Extraction (Gemini)"
        FALLBACK_DETERMINISTIC = "fallback_deterministic", "Deterministic Fallback (AI Unavailable)"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="timeline_events",
    )
    candidate_profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.CASCADE,
        related_name="timeline_events",
    )
    application = models.ForeignKey(
        JobApplication,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="timeline_events",
    )
    event_type = models.CharField(max_length=64, choices=EventType.choices)
    event_title = models.CharField(max_length=200)
    event_description = models.TextField(blank=True)
    details = models.JSONField(default=dict, blank=True)
    previous_status = models.CharField(max_length=32, blank=True)
    new_status = models.CharField(max_length=32, blank=True)
    responsible_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="timeline_events",
    )
    responsible_user_name = models.CharField(max_length=150, blank=True)
    is_candidate_visible = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = CandidateTimelineManager()

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["organization", "candidate_profile", "created_at"]),
            models.Index(fields=["organization", "event_type", "created_at"]),
            models.Index(fields=["application", "is_candidate_visible", "created_at"]),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError(
                "CandidateTimelineEvent records are immutable and cannot be modified."
            )
        super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False, *, authorized_erasure=False):
        if not authorized_erasure:
            raise ValidationError(
                "Direct deletion of CandidateTimelineEvent records is blocked; use authorized erasure."
            )
        return super().delete(using=using, keep_parents=keep_parents)

    def __str__(self):
        return f"{self.event_title} ({self.created_at})"


class TalentPoolEntry(models.Model):
    """Organization-scoped talent pool record saving candidates for future openings."""

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        ARCHIVED = "archived", "Archived"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="talent_pool_entries",
    )
    candidate_profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.CASCADE,
        related_name="talent_pool_entries",
    )
    source_application = models.ForeignKey(
        JobApplication,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="talent_pool_entries",
    )
    skills_tags = ArrayField(models.CharField(max_length=80), default=list, blank=True)
    internal_notes = models.TextField(blank=True)
    reason = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="added_talent_pool_entries",
    )
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="archived_talent_pool_entries",
    )
    archived_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["organization", "status", "updated_at"]),
            models.Index(fields=["organization", "candidate_profile", "status"]),
        ]

    def clean(self):
        super().clean()
        if not (self.reason or "").strip():
            raise ValidationError({"reason": "Please state the reason for saving this candidate."})
        if self.status == self.Status.ACTIVE and self.organization_id and self.candidate_profile_id:
            dup = (
                TalentPoolEntry.objects.filter(
                    organization=self.organization,
                    candidate_profile=self.candidate_profile,
                    status=self.Status.ACTIVE,
                )
                .exclude(pk=self.pk)
                .exists()
            )
            if dup:
                raise ValidationError(
                    "This candidate is already active in your organization's talent pool."
                )

    def save(self, *args, **kwargs):
        self.reason = (self.reason or "").strip()
        self.internal_notes = (self.internal_notes or "").strip()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.candidate_profile.full_name} ({self.get_status_display()})"
