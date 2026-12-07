import hashlib
import json
import secrets
import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from accounts.models import Organization
from interviews.models import HiringDecision
from recruitment.models import CandidateProfile, Job, JobApplication, get_protected_storage


def offer_pdf_upload_path(instance, filename):
    scope = str(instance.organization_id or "org")
    return f"offers/{scope}/{uuid.uuid4().hex}.pdf"


def joining_doc_upload_path(instance, filename):
    ext = Path(filename).suffix.lower()
    if ext not in {".pdf", ".docx", ".png", ".jpg", ".jpeg"}:
        ext = ".bin"
    scope = str(instance.organization_id or "org")
    return f"joining_docs/{scope}/{uuid.uuid4().hex}{ext}"


def generate_offer_reference() -> str:
    return f"OFR-{timezone.now():%Y%m%d}-{secrets.token_hex(4).upper()}"


class OfferLetter(models.Model):
    """Digital offer letter with Senior HR approval gate and immutable issued PDF snapshot."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        APPROVED = "approved", "Approved (Ready to Issue)"
        ISSUED = "issued", "Issued to Candidate"
        ACCEPTED = "accepted", "Accepted"
        DECLINED = "declined", "Declined"
        EXPIRED = "expired", "Expired"
        WITHDRAWN = "withdrawn", "Withdrawn"

    class Currency(models.TextChoices):
        USD = "USD", "USD ($)"
        INR = "INR", "INR (Rs)"
        EUR = "EUR", "EUR"
        GBP = "GBP", "GBP"

    class CompensationPeriod(models.TextChoices):
        ANNUAL = "annual", "Per Year"
        MONTHLY = "monthly", "Per Month"
        HOURLY = "hourly", "Per Hour"

    ACTIVE_STATUSES = {Status.DRAFT, Status.APPROVED, Status.ISSUED}

    reference_number = models.CharField(
        max_length=64, unique=True, default=generate_offer_reference
    )
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="offer_letters",
    )
    candidate_profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.CASCADE,
        related_name="offer_letters",
    )
    application = models.ForeignKey(
        JobApplication,
        on_delete=models.CASCADE,
        related_name="offer_letters",
    )
    hiring_decision = models.ForeignKey(
        HiringDecision,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="offer_letters",
    )
    version_number = models.PositiveIntegerField(default=1)
    job_title = models.CharField(max_length=180)
    department = models.CharField(max_length=100)
    employment_type = models.CharField(
        max_length=20,
        choices=Job.EmploymentType.choices,
        default=Job.EmploymentType.FULL_TIME,
    )
    work_location = models.CharField(max_length=120)
    compensation_amount = models.FloatField()
    currency = models.CharField(
        max_length=10, choices=Currency.choices, default=Currency.USD
    )
    compensation_period = models.CharField(
        max_length=20,
        choices=CompensationPeriod.choices,
        default=CompensationPeriod.ANNUAL,
    )
    compensation_notes = models.CharField(max_length=200, blank=True)
    joining_date = models.DateField()
    expiry_date = models.DateField()
    reporting_manager = models.CharField(max_length=150, blank=True)
    terms_and_conditions = models.TextField()
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.DRAFT
    )
    is_active = models.BooleanField(default=True)
    prepared_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="prepared_offers",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_offers",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="issued_offers",
    )
    issued_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    declined_at = models.DateTimeField(null=True, blank=True)
    decline_reason = models.TextField(blank=True)
    withdrawal_reason = models.TextField(blank=True)
    approved_content_hash = models.CharField(max_length=64, blank=True)
    immutable_snapshot = models.JSONField(default=dict, blank=True)
    pdf_file = models.FileField(
        storage=get_protected_storage, upload_to=offer_pdf_upload_path, blank=True
    )
    revision_history = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-version_number", "-created_at"]
        indexes = [
            models.Index(fields=["organization", "status", "updated_at"]),
            models.Index(fields=["organization", "application", "is_active"]),
            models.Index(fields=["candidate_profile", "status", "created_at"]),
        ]

    def compute_content_hash(self) -> str:
        payload = {
            "job_title": (self.job_title or "").strip(),
            "department": (self.department or "").strip(),
            "employment_type": self.employment_type,
            "work_location": (self.work_location or "").strip(),
            "compensation_amount": round(float(self.compensation_amount or 0), 2),
            "currency": self.currency,
            "compensation_period": self.compensation_period,
            "compensation_notes": (self.compensation_notes or "").strip(),
            "joining_date": self.joining_date.isoformat() if self.joining_date else "",
            "expiry_date": self.expiry_date.isoformat() if self.expiry_date else "",
            "reporting_manager": (self.reporting_manager or "").strip(),
            "terms_and_conditions": (self.terms_and_conditions or "").strip(),
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()

    def is_exact_approved_version(self) -> bool:
        return bool(
            self.status == self.Status.APPROVED
            and self.approved_by_id
            and self.approved_content_hash == self.compute_content_hash()
        )

    def is_expired_now(self, today=None) -> bool:
        today = today or timezone.localdate()
        return bool(self.expiry_date and today > self.expiry_date)

    def invalidate_approval(self):
        self.approved_by = None
        self.approved_at = None
        self.approved_content_hash = ""
        if self.status == self.Status.APPROVED:
            self.status = self.Status.DRAFT

    def clean(self):
        super().clean()
        if self.compensation_amount is None or float(self.compensation_amount) <= 0:
            raise ValidationError({"compensation_amount": "Compensation amount must be greater than zero."})
        if self.joining_date and self.expiry_date and self.expiry_date > self.joining_date:
            raise ValidationError({"expiry_date": "Offer expiry date must be on or before the joining date."})
        if not (self.terms_and_conditions or "").strip():
            raise ValidationError({"terms_and_conditions": "Terms and conditions are required."})
        if self.is_active and self.application_id and self.status in self.ACTIVE_STATUSES:
            dup = (
                OfferLetter.objects.filter(
                    application=self.application,
                    is_active=True,
                    status__in=self.ACTIVE_STATUSES,
                )
                .exclude(pk=self.pk)
                .exists()
            )
            if dup:
                raise ValidationError("An active offer already exists for this application.")

    def save(self, *args, **kwargs):
        self.job_title = (self.job_title or "").strip()
        self.department = (self.department or "").strip()
        self.work_location = (self.work_location or "").strip()
        self.terms_and_conditions = (self.terms_and_conditions or "").strip()
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.reference_number} - {self.candidate_profile.full_name} ({self.get_status_display()})"


class OnboardingRecord(models.Model):
    """Post-acceptance onboarding workflow, checklist, and joining confirmation."""

    class Status(models.TextChoices):
        INITIATED = "initiated", "Initiated"
        IN_PROGRESS = "in_progress", "In Progress"
        JOINING_CONFIRMED = "joining_confirmed", "Joining Confirmed"
        COMPLETED = "completed", "Completed"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="onboarding_records",
    )
    candidate_profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.CASCADE,
        related_name="onboarding_records",
    )
    application = models.OneToOneField(
        JobApplication,
        on_delete=models.CASCADE,
        related_name="onboarding_record",
    )
    offer_letter = models.OneToOneField(
        OfferLetter,
        on_delete=models.CASCADE,
        related_name="onboarding_record",
    )
    joining_date = models.DateField()
    instructions = models.TextField(blank=True)
    status = models.CharField(
        max_length=25, choices=Status.choices, default=Status.INITIATED
    )
    # List of {id, title, description, actor_type ('candidate'|'hr'), is_completed, completed_by_name, completed_at}
    checklist_items = models.JSONField(default=list, blank=True)
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="initiated_onboardings",
    )
    joining_confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="confirmed_joinings",
    )
    joining_confirmed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="completed_onboardings",
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["organization", "status", "joining_date"]),
            models.Index(fields=["candidate_profile", "created_at"]),
        ]

    def progress_percent(self) -> int:
        items = self.checklist_items or []
        if not items:
            return 0
        done = sum(1 for item in items if item.get("is_completed"))
        return int(round((done / len(items)) * 100))

    def __str__(self):
        return f"Onboarding: {self.candidate_profile.full_name} ({self.get_status_display()})"


class JoiningDocument(models.Model):
    """Protected candidate joining document with manual HR verification & version history."""

    class Category(models.TextChoices):
        EDUCATIONAL = "educational", "Educational Certificate (Demo)"
        IDENTITY_DEMO = "identity_demo", "Fictional Photo ID (Demo)"
        EXPERIENCE = "experience_letter", "Prior Experience Letter"
        ACKNOWLEDGEMENT = "signed_acknowledgement", "Signed Onboarding Acknowledgement"
        OTHER = "other", "Other Requested Document"

    class ReviewStatus(models.TextChoices):
        PENDING = "pending", "Pending Upload"
        SUBMITTED = "submitted", "Submitted (Awaiting HR Review)"
        VERIFIED = "verified", "Verified by HR"
        CORRECTION_REQUESTED = "correction_requested", "Correction Requested"

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="joining_documents",
    )
    onboarding = models.ForeignKey(
        OnboardingRecord,
        on_delete=models.CASCADE,
        related_name="documents",
    )
    candidate_profile = models.ForeignKey(
        CandidateProfile,
        on_delete=models.CASCADE,
        related_name="joining_documents",
    )
    title = models.CharField(max_length=150)
    category = models.CharField(
        max_length=30, choices=Category.choices, default=Category.EDUCATIONAL
    )
    file = models.FileField(
        storage=get_protected_storage, upload_to=joining_doc_upload_path, blank=True
    )
    original_filename = models.CharField(max_length=255, blank=True)
    file_size_bytes = models.PositiveIntegerField(default=0)
    file_hash = models.CharField(max_length=64, blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_joining_documents",
    )
    uploaded_at = models.DateTimeField(null=True, blank=True)
    review_status = models.CharField(
        max_length=30,
        choices=ReviewStatus.choices,
        default=ReviewStatus.PENDING,
    )
    hr_review_comment = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_joining_documents",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    version_number = models.PositiveIntegerField(default=1)
    version_history = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["organization", "onboarding", "review_status"]),
            models.Index(fields=["candidate_profile", "created_at"]),
        ]

    def __str__(self):
        return f"{self.title} - {self.candidate_profile.full_name} ({self.get_review_status_display()})"
