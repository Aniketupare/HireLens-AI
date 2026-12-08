import copy
import hashlib
import uuid
from datetime import date
from pathlib import Path

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.urls import reverse
from django.utils import timezone
from django.utils.text import get_valid_filename

from accounts.models import OrganizationMembership
from core.models import Notification
from core.services import create_notification
from interviews.models import HiringDecision
from recruitment.models import CandidateTimelineEvent, JobApplication
from recruitment.services import record_timeline_event

from .models import JoiningDocument, OfferLetter, OnboardingRecord
from .pdf_generator import render_offer_letter_pdf

MAX_JOINING_DOC_BYTES = 5 * 1024 * 1024  # 5 MB
ALLOWED_JOINING_DOC_EXTS = {".pdf", ".docx", ".png", ".jpg", ".jpeg"}

DEFAULT_CHECKLIST_ITEMS = [
    {
        "title": "Submit educational documents",
        "description": "Upload fictional/demo academic certificate in protected storage.",
        "actor_type": "candidate",
    },
    {
        "title": "Submit requested joining documents",
        "description": "Upload any requested prior experience or demo photo ID file.",
        "actor_type": "candidate",
    },
    {
        "title": "Confirm joining date",
        "description": "Review your scheduled joining date with HR.",
        "actor_type": "candidate",
    },
    {
        "title": "Complete profile information",
        "description": "Verify contact details and profile summary.",
        "actor_type": "candidate",
    },
    {
        "title": "Review company policies",
        "description": "Read organization onboarding guidelines and workplace expectations.",
        "actor_type": "candidate",
    },
    {
        "title": "Complete orientation",
        "description": "Attend initial orientation session with the team.",
        "actor_type": "hr",
    },
    {
        "title": "HR confirms joining",
        "description": "HR/Senior HR verifies joining documents and marks joining confirmed.",
        "actor_type": "hr",
    },
]


def _notify_hr_staff(
    organization,
    *,
    category: str,
    title: str,
    message: str,
    action_url: str = "",
    senior_only: bool = False,
):
    roles = (
        [OrganizationMembership.Role.SENIOR_HR]
        if senior_only
        else [OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR]
    )
    members = OrganizationMembership.objects.select_related("user").filter(
        organization=organization, role__in=roles, is_active=True
    )
    for m in members:
        create_notification(
            organization=organization,
            recipient=m.user,
            category=category,
            title=title,
            message=message,
            action_url=action_url,
        )


def _ensure_selected_approved_decision(application: JobApplication) -> HiringDecision:
    decision = HiringDecision.objects.filter(
        organization=application.organization,
        application=application,
        status=HiringDecision.WorkflowStatus.APPROVED,
        decision=HiringDecision.Decision.SELECTED,
    ).first()
    if decision is None or application.status not in {
        JobApplication.Status.SELECTED,
        JobApplication.Status.OFFERED,
        JobApplication.Status.HIRED,
    }:
        raise ValidationError(
            "Only candidates with a Senior-HR-approved 'Selected' hiring decision can receive an offer."
        )
    return decision


# ---------------------------------------------------------------------------
# 1. Digital Offer Letter Workflow
# ---------------------------------------------------------------------------


def save_offer_draft(
    *,
    application: JobApplication,
    actor,
    actor_role: str,
    job_title: str,
    department: str,
    employment_type: str,
    work_location: str,
    compensation_amount: float,
    currency: str,
    compensation_period: str,
    compensation_notes: str = "",
    joining_date: date | None = None,
    expiry_date: date | None = None,
    reporting_manager: str = "",
    terms_and_conditions: str = "",
    existing_offer: OfferLetter | None = None,
) -> OfferLetter:
    if actor_role not in {OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR}:
        raise PermissionDenied("Only HR or Senior HR can prepare offers.")

    decision = _ensure_selected_approved_decision(application)

    if existing_offer is None:
        if OfferLetter.objects.filter(
            application=application,
            is_active=True,
            status__in=OfferLetter.ACTIVE_STATUSES,
        ).exists():
            raise ValidationError(
                "An active offer draft, approved offer, or issued offer already exists for this application."
            )
        prior_latest = OfferLetter.objects.filter(application=application).order_by("-version_number").first()
        next_version = (prior_latest.version_number + 1) if prior_latest else 1
        offer = OfferLetter(
            organization=application.organization,
            candidate_profile=application.candidate_profile,
            application=application,
            hiring_decision=decision,
            version_number=next_version,
            job_title=job_title,
            department=department,
            employment_type=employment_type,
            work_location=work_location,
            compensation_amount=compensation_amount,
            currency=currency,
            compensation_period=compensation_period,
            compensation_notes=compensation_notes,
            joining_date=joining_date,
            expiry_date=expiry_date,
            reporting_manager=reporting_manager,
            terms_and_conditions=terms_and_conditions,
            status=OfferLetter.Status.DRAFT,
            is_active=True,
            prepared_by=actor,
        )
        offer.save()
        record_timeline_event(
            organization=application.organization,
            candidate_profile=application.candidate_profile,
            application=application,
            event_type=CandidateTimelineEvent.EventType.OFFER_DRAFTED,
            event_title=f"Offer letter drafted ({offer.reference_number} v{offer.version_number})",
            event_description=f"{offer.job_title} ({offer.currency} {offer.compensation_amount:,.2f} {offer.get_compensation_period_display()})",
            details={"offer_id": str(offer.pk), "reference_number": offer.reference_number},
            responsible_user=actor,
            is_candidate_visible=False,
        )
        return offer

    # Editing existing offer (Draft or Approved only; Issued/Accepted cannot be edited in-place)
    if existing_offer.status not in {OfferLetter.Status.DRAFT, OfferLetter.Status.APPROVED}:
        raise ValidationError(
            "Only Draft or Approved (unissued) offers can be edited. Withdraw or create a new version for issued offers."
        )

    old_hash = existing_offer.compute_content_hash()
    was_approved = existing_offer.status == OfferLetter.Status.APPROVED
    history = list(existing_offer.revision_history or [])
    history.append(
        {
            "edited_at": timezone.now().isoformat(),
            "editor_name": actor.full_name,
            "previous_status": existing_offer.status,
            "previous_compensation": existing_offer.compensation_amount,
            "previous_joining_date": existing_offer.joining_date.isoformat(),
        }
    )

    existing_offer.job_title = job_title
    existing_offer.department = department
    existing_offer.employment_type = employment_type
    existing_offer.work_location = work_location
    existing_offer.compensation_amount = compensation_amount
    existing_offer.currency = currency
    existing_offer.compensation_period = compensation_period
    existing_offer.compensation_notes = compensation_notes
    existing_offer.joining_date = joining_date
    existing_offer.expiry_date = expiry_date
    existing_offer.reporting_manager = reporting_manager
    existing_offer.terms_and_conditions = terms_and_conditions
    existing_offer.revision_history = history[-15:]

    new_hash = existing_offer.compute_content_hash()
    if was_approved and new_hash != old_hash:
        existing_offer.invalidate_approval()
        existing_offer.version_number += 1

    existing_offer.save()
    return existing_offer


def approve_offer(
    *,
    offer: OfferLetter,
    actor,
    actor_role: str,
) -> OfferLetter:
    if actor_role != OrganizationMembership.Role.SENIOR_HR:
        raise PermissionDenied("Only Senior HR / Organization Admin can approve offers.")
    _ensure_selected_approved_decision(offer.application)
    if offer.status != OfferLetter.Status.DRAFT:
        raise ValidationError("Only Draft offers can be approved.")

    offer.status = OfferLetter.Status.APPROVED
    offer.approved_by = actor
    offer.approved_at = timezone.now()
    offer.approved_content_hash = offer.compute_content_hash()
    offer.save()

    record_timeline_event(
        organization=offer.organization,
        candidate_profile=offer.candidate_profile,
        application=offer.application,
        event_type=CandidateTimelineEvent.EventType.OFFER_APPROVED,
        event_title=f"Offer letter approved by Senior HR ({offer.reference_number})",
        details={"offer_id": str(offer.pk), "reference_number": offer.reference_number},
        responsible_user=actor,
        is_candidate_visible=False,
    )
    _notify_hr_staff(
        offer.organization,
        category=Notification.Category.OFFER_APPROVED,
        title=f"Offer approved: {offer.candidate_profile.full_name}",
        message=f"Offer {offer.reference_number} for {offer.job_title} is approved and ready to issue.",
        action_url=reverse("onboarding:hr_offer_detail", args=[offer.pk]),
    )
    return offer


def _build_immutable_offer_snapshot(offer: OfferLetter, signer) -> dict:
    org = offer.organization
    contact_parts = [p for p in [org.company_email, org.website] if p]
    comp_display = f"{offer.currency} {offer.compensation_amount:,.2f} ({offer.get_compensation_period_display()})"
    if offer.compensation_notes:
        comp_display = f"{comp_display} — {offer.compensation_notes}"
    return {
        "reference_number": offer.reference_number,
        "version_number": offer.version_number,
        "issued_date": timezone.localdate().isoformat(),
        "company_name": org.name,
        "company_contact": " | ".join(contact_parts),
        "candidate_name": offer.candidate_profile.full_name,
        "job_title": offer.job_title,
        "department": offer.department,
        "employment_type_display": offer.get_employment_type_display(),
        "work_location": offer.work_location,
        "compensation_display": comp_display,
        "joining_date": offer.joining_date.isoformat(),
        "expiry_date": offer.expiry_date.isoformat(),
        "reporting_manager": offer.reporting_manager,
        "terms_and_conditions": offer.terms_and_conditions,
        "authorized_hr_name": signer.full_name,
    }


def issue_offer(
    *,
    offer: OfferLetter,
    actor,
    actor_role: str,
) -> OfferLetter:
    if actor_role != OrganizationMembership.Role.SENIOR_HR:
        raise PermissionDenied("Only Senior HR / Organization Admin can issue offers.")
    _ensure_selected_approved_decision(offer.application)
    if not offer.is_exact_approved_version():
        raise ValidationError(
            "Offer must be Senior-HR approved on its exact current version before issuance."
        )
    if offer.is_expired_now():
        raise ValidationError("Cannot issue an offer whose expiry date has already passed.")

    snapshot = _build_immutable_offer_snapshot(offer, actor)
    logo_bytes = None
    if offer.organization.logo:
        try:
            with offer.organization.logo.open("rb") as logo_fh:
                logo_bytes = logo_fh.read()
        except Exception:
            logo_bytes = None

    pdf_bytes = render_offer_letter_pdf(snapshot, logo_bytes=logo_bytes)
    pdf_filename = f"{offer.reference_number}.pdf"

    offer.immutable_snapshot = snapshot
    offer.pdf_file.save(pdf_filename, ContentFile(pdf_bytes), save=False)
    offer.status = OfferLetter.Status.ISSUED
    offer.issued_by = actor
    offer.issued_at = timezone.now()
    offer.save()

    app = offer.application
    old_status = app.status
    app.status = JobApplication.Status.OFFERED
    app.save(update_fields=["status", "updated_at"])

    record_timeline_event(
        organization=offer.organization,
        candidate_profile=offer.candidate_profile,
        application=app,
        event_type=CandidateTimelineEvent.EventType.OFFER_ISSUED,
        event_title=f"Offer letter issued ({offer.reference_number})",
        event_description=f"{offer.job_title} — Joining {offer.joining_date:%Y-%m-%d}, Expires {offer.expiry_date:%Y-%m-%d}.",
        details={"offer_id": str(offer.pk), "reference_number": offer.reference_number},
        previous_status=old_status,
        new_status=app.status,
        responsible_user=actor,
        is_candidate_visible=True,
    )

    if offer.candidate_profile.user_id:
        create_notification(
            organization=offer.organization,
            recipient=offer.candidate_profile.user,
            category=Notification.Category.OFFER_ISSUED,
            title=f"Offer issued: {offer.job_title}",
            message=f"{offer.organization.name} issued an offer letter ({offer.reference_number}).",
            action_url=reverse("onboarding:candidate_offer_detail", args=[offer.pk]),
            send_email_alert=True,
        )
    return offer


def withdraw_offer(
    *,
    offer: OfferLetter,
    actor,
    actor_role: str,
    reason: str = "",
) -> OfferLetter:
    if actor_role != OrganizationMembership.Role.SENIOR_HR:
        raise PermissionDenied("Only Senior HR / Organization Admin can withdraw offers.")
    if offer.status in {OfferLetter.Status.ACCEPTED, OfferLetter.Status.WITHDRAWN}:
        raise ValidationError("Accepted or already withdrawn offers cannot be withdrawn.")

    offer.status = OfferLetter.Status.WITHDRAWN
    offer.is_active = False
    offer.withdrawal_reason = (reason or "").strip() or "Withdrawn by Senior HR."
    offer.save()

    app = offer.application
    if app.status == JobApplication.Status.OFFERED:
        app.status = JobApplication.Status.SELECTED
        app.save(update_fields=["status", "updated_at"])

    record_timeline_event(
        organization=offer.organization,
        candidate_profile=offer.candidate_profile,
        application=app,
        event_type=CandidateTimelineEvent.EventType.OFFER_WITHDRAWN_OR_EXPIRED,
        event_title=f"Offer withdrawn ({offer.reference_number})",
        event_description=offer.withdrawal_reason,
        details={"offer_id": str(offer.pk)},
        responsible_user=actor,
        is_candidate_visible=True,
    )
    if offer.candidate_profile.user_id:
        create_notification(
            organization=offer.organization,
            recipient=offer.candidate_profile.user,
            category=Notification.Category.OFFER_RESPONDED,
            title=f"Offer withdrawn: {offer.job_title}",
            message=f"{offer.organization.name} withdrew offer {offer.reference_number}.",
            action_url=reverse("onboarding:candidate_offer_detail", args=[offer.pk]),
        )
    return offer


def respond_to_offer(
    *,
    offer: OfferLetter,
    candidate_user,
    response_choice: str,
    decline_reason: str = "",
) -> OfferLetter:
    if offer.candidate_profile.user_id != candidate_user.pk:
        raise PermissionDenied("You can only respond to your own offers.")
    if offer.status != OfferLetter.Status.ISSUED:
        raise ValidationError("Only actively issued offers can be accepted or declined.")

    if offer.is_expired_now():
        offer.status = OfferLetter.Status.EXPIRED
        offer.is_active = False
        offer.save()
        record_timeline_event(
            organization=offer.organization,
            candidate_profile=offer.candidate_profile,
            application=offer.application,
            event_type=CandidateTimelineEvent.EventType.OFFER_WITHDRAWN_OR_EXPIRED,
            event_title=f"Offer expired ({offer.reference_number})",
            responsible_user=candidate_user,
            is_candidate_visible=True,
        )
        raise ValidationError("This offer has passed its expiry date and can no longer be accepted.")

    now = timezone.now()
    app = offer.application
    if response_choice == "accept":
        offer.status = OfferLetter.Status.ACCEPTED
        offer.is_active = True
        offer.accepted_at = now
        offer.save()
        # Keep application status OFFERED (NOT HIRED until HR confirms joining!)
        record_timeline_event(
            organization=offer.organization,
            candidate_profile=offer.candidate_profile,
            application=app,
            event_type=CandidateTimelineEvent.EventType.OFFER_ACCEPTED,
            event_title=f"Offer accepted by candidate ({offer.reference_number})",
            event_description=f"Accepted on {now:%Y-%m-%d %H:%M UTC}; ready for onboarding initiation.",
            details={"offer_id": str(offer.pk)},
            responsible_user=candidate_user,
            is_candidate_visible=True,
        )
        _notify_hr_staff(
            offer.organization,
            category=Notification.Category.OFFER_RESPONDED,
            title=f"Offer accepted: {offer.candidate_profile.full_name}",
            message=f"{offer.candidate_profile.full_name} accepted offer {offer.reference_number}.",
            action_url=reverse("onboarding:hr_offer_detail", args=[offer.pk]),
        )
        return offer

    if response_choice == "decline":
        offer.status = OfferLetter.Status.DECLINED
        offer.is_active = False
        offer.declined_at = now
        offer.decline_reason = (decline_reason or "").strip()
        offer.save()
        if app.status == JobApplication.Status.OFFERED:
            app.status = JobApplication.Status.SELECTED
            app.save(update_fields=["status", "updated_at"])
        record_timeline_event(
            organization=offer.organization,
            candidate_profile=offer.candidate_profile,
            application=app,
            event_type=CandidateTimelineEvent.EventType.OFFER_DECLINED,
            event_title=f"Offer declined by candidate ({offer.reference_number})",
            event_description=offer.decline_reason or "Candidate declined the offer.",
            details={"offer_id": str(offer.pk)},
            responsible_user=candidate_user,
            is_candidate_visible=True,
        )
        _notify_hr_staff(
            offer.organization,
            category=Notification.Category.OFFER_RESPONDED,
            title=f"Offer declined: {offer.candidate_profile.full_name}",
            message=f"{offer.candidate_profile.full_name} declined offer {offer.reference_number}.",
            action_url=reverse("onboarding:hr_offer_detail", args=[offer.pk]),
        )
        return offer

    raise ValidationError("Invalid offer response.")


# ---------------------------------------------------------------------------
# 2. Employee Onboarding & Protected Joining Document Verification
# ---------------------------------------------------------------------------


def initiate_onboarding(
    *,
    offer: OfferLetter,
    actor,
    actor_role: str,
    instructions: str = "",
) -> OnboardingRecord:
    if actor_role not in {OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR}:
        raise PermissionDenied("Only HR or Senior HR can initiate onboarding.")
    if offer.status != OfferLetter.Status.ACCEPTED:
        raise ValidationError("Onboarding can only be initiated after the candidate accepts the offer.")
    if existing := OnboardingRecord.objects.filter(application=offer.application).first():
        return existing

    checklist = [
        {
            "id": uuid.uuid4().hex[:10],
            "title": item["title"],
            "description": item["description"],
            "actor_type": item["actor_type"],
            "is_completed": False,
            "completed_by_name": "",
            "completed_at": "",
        }
        for item in DEFAULT_CHECKLIST_ITEMS
    ]
    onboarding = OnboardingRecord.objects.create(
        organization=offer.organization,
        candidate_profile=offer.candidate_profile,
        application=offer.application,
        offer_letter=offer,
        joining_date=offer.joining_date,
        instructions=(instructions or "").strip()
        or "Please upload fictional demonstration joining documents and complete your onboarding checklist before your joining date.",
        status=OnboardingRecord.Status.INITIATED,
        checklist_items=checklist,
        initiated_by=actor,
    )
    # Seed two standard document request slots cleanly
    JoiningDocument.objects.create(
        organization=offer.organization,
        onboarding=onboarding,
        candidate_profile=offer.candidate_profile,
        title="Educational Certificate (Demo)",
        category=JoiningDocument.Category.EDUCATIONAL,
    )
    JoiningDocument.objects.create(
        organization=offer.organization,
        onboarding=onboarding,
        candidate_profile=offer.candidate_profile,
        title="Fictional Photo ID (Demo)",
        category=JoiningDocument.Category.IDENTITY_DEMO,
    )

    record_timeline_event(
        organization=offer.organization,
        candidate_profile=offer.candidate_profile,
        application=offer.application,
        event_type=CandidateTimelineEvent.EventType.ONBOARDING_INITIATED,
        event_title=f"Onboarding initiated ({offer.job_title})",
        event_description=f"Scheduled joining date: {onboarding.joining_date:%Y-%m-%d}.",
        details={"onboarding_id": str(onboarding.pk)},
        responsible_user=actor,
        is_candidate_visible=True,
    )
    if offer.candidate_profile.user_id:
        create_notification(
            organization=offer.organization,
            recipient=offer.candidate_profile.user,
            category=Notification.Category.ONBOARDING_UPDATED,
            title=f"Onboarding started: {offer.job_title}",
            message=f"{offer.organization.name} opened your onboarding checklist and joining document requests.",
            action_url=reverse("onboarding:candidate_onboarding_detail", args=[onboarding.pk]),
        )
    return onboarding


def update_onboarding_joining_date(
    *,
    onboarding: OnboardingRecord,
    new_joining_date: date,
    actor,
    actor_role: str,
) -> OnboardingRecord:
    if actor_role not in {OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR}:
        raise PermissionDenied("Only HR or Senior HR can update joining dates.")
    old_date = onboarding.joining_date
    onboarding.joining_date = new_joining_date
    onboarding.save(update_fields=["joining_date", "updated_at"])

    record_timeline_event(
        organization=onboarding.organization,
        candidate_profile=onboarding.candidate_profile,
        application=onboarding.application,
        event_type=CandidateTimelineEvent.EventType.JOINING_DATE_UPDATED,
        event_title=f"Joining date updated ({old_date:%Y-%m-%d} -> {new_joining_date:%Y-%m-%d})",
        details={"onboarding_id": str(onboarding.pk)},
        responsible_user=actor,
        is_candidate_visible=True,
    )
    return onboarding


def _validate_joining_document_bytes(uploaded_file) -> tuple[str, int, str, bytes]:
    raw_name = Path(getattr(uploaded_file, "name", "document")).name
    safe_name = get_valid_filename(raw_name) or "document"
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_JOINING_DOC_EXTS:
        raise ValidationError(
            "Unsupported file extension. Allowed formats: PDF, DOCX, PNG, JPG."
        )
    uploaded_file.seek(0)
    data = uploaded_file.read()
    uploaded_file.seek(0)
    if not data:
        raise ValidationError("Uploaded document is empty.")
    if len(data) > MAX_JOINING_DOC_BYTES:
        raise ValidationError("Document exceeds the 5 MB file size limit.")

    if ext == ".pdf" and not data.startswith(b"%PDF"):
        raise ValidationError("Invalid PDF document content.")
    if ext == ".docx" and not data.startswith(b"PK"):
        raise ValidationError("Invalid DOCX archive content.")
    if ext == ".png" and not data.startswith(b"\x89PNG"):
        raise ValidationError("Invalid PNG image content.")
    if ext in {".jpg", ".jpeg"} and not data.startswith(b"\xff\xd8"):
        raise ValidationError("Invalid JPEG image content.")

    file_hash = hashlib.sha256(data).hexdigest()
    return safe_name, len(data), file_hash, data


def upload_joining_document_file(
    *,
    doc: JoiningDocument,
    uploaded_file,
    candidate_user,
) -> JoiningDocument:
    if doc.candidate_profile.user_id != candidate_user.pk:
        raise PermissionDenied("You can only upload files to your own joining document requests.")

    safe_name, size_bytes, file_hash, _ = _validate_joining_document_bytes(uploaded_file)
    history = list(doc.version_history or [])
    if doc.file_hash:
        history.append(
            {
                "version": doc.version_number,
                "original_filename": doc.original_filename,
                "file_hash": doc.file_hash,
                "file_size_bytes": doc.file_size_bytes,
                "storage_name": doc.file.name if doc.file else "",
                "review_status": doc.review_status,
                "hr_review_comment": doc.hr_review_comment,
                "uploaded_at": doc.uploaded_at.isoformat() if doc.uploaded_at else "",
            }
        )
        doc.version_number += 1

    doc.version_history = history[-15:]
    doc.file.save(safe_name, uploaded_file, save=False)
    doc.original_filename = safe_name
    doc.file_size_bytes = size_bytes
    doc.file_hash = file_hash
    doc.uploaded_by = candidate_user
    doc.uploaded_at = timezone.now()
    doc.review_status = JoiningDocument.ReviewStatus.SUBMITTED
    doc.save()

    ob = doc.onboarding
    if ob.status == OnboardingRecord.Status.INITIATED:
        ob.status = OnboardingRecord.Status.IN_PROGRESS
        ob.save(update_fields=["status", "updated_at"])

    record_timeline_event(
        organization=doc.organization,
        candidate_profile=doc.candidate_profile,
        application=ob.application,
        event_type=CandidateTimelineEvent.EventType.JOINING_DOCUMENT_SUBMITTED,
        event_title=f"Joining document submitted: {doc.title} (v{doc.version_number})",
        details={"document_id": str(doc.pk), "version": doc.version_number},
        responsible_user=candidate_user,
        is_candidate_visible=True,
    )
    _notify_hr_staff(
        doc.organization,
        category=Notification.Category.ONBOARDING_UPDATED,
        title=f"Joining document uploaded: {doc.candidate_profile.full_name}",
        message=f"{doc.title} (v{doc.version_number}) submitted for manual HR review.",
        action_url=reverse("onboarding:hr_onboarding_detail", args=[ob.pk]),
    )
    return doc


def review_joining_document(
    *,
    doc: JoiningDocument,
    reviewer,
    reviewer_role: str,
    decision_status: str,
    comment: str = "",
) -> JoiningDocument:
    if reviewer_role not in {OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR}:
        raise PermissionDenied("Only HR or Senior HR can verify joining documents.")
    if decision_status not in {
        JoiningDocument.ReviewStatus.VERIFIED,
        JoiningDocument.ReviewStatus.CORRECTION_REQUESTED,
    }:
        raise ValidationError("Choose Verified or Correction Requested.")
    cleaned_comment = (comment or "").strip()
    if (
        decision_status == JoiningDocument.ReviewStatus.CORRECTION_REQUESTED
        and not cleaned_comment
    ):
        raise ValidationError("Please explain what correction is needed.")

    doc.review_status = decision_status
    doc.hr_review_comment = cleaned_comment
    doc.reviewed_by = reviewer
    doc.reviewed_at = timezone.now()
    doc.save()

    record_timeline_event(
        organization=doc.organization,
        candidate_profile=doc.candidate_profile,
        application=doc.onboarding.application,
        event_type=CandidateTimelineEvent.EventType.JOINING_DOCUMENT_REVIEWED,
        event_title=f"Joining document {doc.get_review_status_display()}: {doc.title}",
        event_description=cleaned_comment,
        details={"document_id": str(doc.pk), "status": decision_status},
        responsible_user=reviewer,
        is_candidate_visible=True,
    )
    if doc.candidate_profile.user_id:
        create_notification(
            organization=doc.organization,
            recipient=doc.candidate_profile.user,
            category=Notification.Category.JOINING_DOCUMENT_REVIEWED,
            title=f"Document {doc.get_review_status_display()}: {doc.title}",
            message=cleaned_comment or f"Your document '{doc.title}' status was updated.",
            action_url=reverse("onboarding:candidate_onboarding_detail", args=[doc.onboarding_id]),
        )
    return doc


def toggle_checklist_item(
    *,
    onboarding: OnboardingRecord,
    item_id: str,
    actor,
    is_hr: bool,
) -> OnboardingRecord:
    if not is_hr and onboarding.candidate_profile.user_id != actor.pk:
        raise PermissionDenied("You are not authorized to update this onboarding checklist.")

    items = copy.deepcopy(onboarding.checklist_items or [])
    matched = None
    for item in items:
        if item.get("id") == item_id:
            if not is_hr and item.get("actor_type") == "hr":
                raise PermissionDenied("Only HR can mark HR verification steps completed.")
            item["is_completed"] = not bool(item.get("is_completed"))
            if item["is_completed"]:
                item["completed_by_name"] = actor.full_name
                item["completed_at"] = timezone.now().isoformat()
            else:
                item["completed_by_name"] = ""
                item["completed_at"] = ""
            matched = item
            break
    if matched is None:
        raise ValidationError("Checklist item not found.")

    onboarding.checklist_items = items
    if onboarding.status == OnboardingRecord.Status.INITIATED:
        onboarding.status = OnboardingRecord.Status.IN_PROGRESS
    onboarding.save(update_fields=["checklist_items", "status", "updated_at"])

    if matched["is_completed"]:
        record_timeline_event(
            organization=onboarding.organization,
            candidate_profile=onboarding.candidate_profile,
            application=onboarding.application,
            event_type=CandidateTimelineEvent.EventType.CHECKLIST_ITEM_COMPLETED,
            event_title=f"Onboarding checklist completed: {matched['title']}",
            details={"onboarding_id": str(onboarding.pk), "item_id": item_id},
            responsible_user=actor,
            is_candidate_visible=True,
        )
    return onboarding


def confirm_candidate_joining(
    *,
    onboarding: OnboardingRecord,
    actor,
    actor_role: str,
    mark_completed: bool = False,
) -> OnboardingRecord:
    if actor_role not in {OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR}:
        raise PermissionDenied("Only HR or Senior HR can confirm candidate joining.")

    now = timezone.now()
    if onboarding.joining_confirmed_at is None:
        onboarding.joining_confirmed_at = now
        onboarding.joining_confirmed_by = actor

    # Mark final HR confirmation checklist step completed
    items = copy.deepcopy(onboarding.checklist_items or [])
    for item in items:
        if item.get("title") == "HR confirms joining":
            item["is_completed"] = True
            item["completed_by_name"] = actor.full_name
            item["completed_at"] = now.isoformat()
    onboarding.checklist_items = items

    app = onboarding.application
    old_app_status = app.status
    app.status = JobApplication.Status.HIRED
    app.save(update_fields=["status", "updated_at"])

    if mark_completed:
        onboarding.status = OnboardingRecord.Status.COMPLETED
        onboarding.completed_at = now
        onboarding.completed_by = actor
    else:
        onboarding.status = OnboardingRecord.Status.JOINING_CONFIRMED
    onboarding.save()

    record_timeline_event(
        organization=onboarding.organization,
        candidate_profile=onboarding.candidate_profile,
        application=app,
        event_type=CandidateTimelineEvent.EventType.CANDIDATE_JOINING_CONFIRMED,
        event_title=f"Candidate joining confirmed ({app.job.title})",
        event_description=f"Confirmed by {actor.full_name}; application marked Hired.",
        details={"onboarding_id": str(onboarding.pk)},
        previous_status=old_app_status,
        new_status=app.status,
        responsible_user=actor,
        is_candidate_visible=True,
    )
    if mark_completed:
        record_timeline_event(
            organization=onboarding.organization,
            candidate_profile=onboarding.candidate_profile,
            application=app,
            event_type=CandidateTimelineEvent.EventType.ONBOARDING_COMPLETED,
            event_title=f"Onboarding completed ({app.job.title})",
            details={"onboarding_id": str(onboarding.pk)},
            responsible_user=actor,
            is_candidate_visible=True,
        )
    if onboarding.candidate_profile.user_id:
        create_notification(
            organization=onboarding.organization,
            recipient=onboarding.candidate_profile.user,
            category=Notification.Category.JOINING_CONFIRMED,
            title=f"Joining confirmed: {app.job.title}",
            message=f"{onboarding.organization.name} confirmed your joining.",
            action_url=reverse("onboarding:candidate_onboarding_detail", args=[onboarding.pk]),
        )
    return onboarding
