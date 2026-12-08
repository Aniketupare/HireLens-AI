from datetime import timedelta
from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import OrganizationMembership
from core.permissions import (
    candidate_access_required,
    get_org_object_or_404,
    org_role_required,
    resolve_active_membership,
    scope_to_organization,
)
from interviews.models import HiringDecision
from recruitment.models import CandidateTimelineEvent, JobApplication

from .forms import (
    JoiningDocumentRequestForm,
    JoiningDocumentReviewForm,
    JoiningDocumentUploadForm,
    OfferLetterForm,
    OnboardingJoiningDateForm,
)
from .models import JoiningDocument, OfferLetter, OnboardingRecord
from .pdf_generator import render_offer_letter_pdf
from .services import (
    approve_offer,
    confirm_candidate_joining,
    initiate_onboarding,
    issue_offer,
    respond_to_offer,
    review_joining_document,
    save_offer_draft,
    toggle_checklist_item,
    update_onboarding_joining_date,
    upload_joining_document_file,
    withdraw_offer,
)


def _authorize_offer_participant(request, offer_id) -> tuple[OfferLetter, bool]:
    """
    Authorize either org HR/Senior HR OR the owning Candidate (only after offer is issued).
    Interviewers and unauthorized users receive PermissionDenied (403) / Http404 (cross-org).
    """
    offer = get_object_or_404(
        OfferLetter.objects.select_related("organization", "candidate_profile", "application__job"),
        pk=offer_id,
    )
    membership = resolve_active_membership(request)
    if membership is not None:
        if membership.organization_id != offer.organization_id:
            raise Http404("Offer not found in your active organization.")
        if membership.role in {OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR}:
            return offer, True
        raise PermissionDenied("Interviewers cannot access candidate offer compensation records.")

    if offer.candidate_profile.user_id == request.user.pk:
        if offer.status in {
            OfferLetter.Status.ISSUED,
            OfferLetter.Status.ACCEPTED,
            OfferLetter.Status.DECLINED,
            OfferLetter.Status.EXPIRED,
        } or (offer.status == OfferLetter.Status.WITHDRAWN and offer.issued_at is not None):
            return offer, False
        raise PermissionDenied("This offer has not been issued yet.")

    raise PermissionDenied("You are not authorized to access this offer.")


def _authorize_joining_doc_participant(request, doc_id) -> tuple[JoiningDocument, bool]:
    doc = get_object_or_404(
        JoiningDocument.objects.select_related("organization", "candidate_profile", "onboarding"),
        pk=doc_id,
    )
    membership = resolve_active_membership(request)
    if membership is not None:
        if membership.organization_id != doc.organization_id:
            raise Http404("Joining document not found in your active organization.")
        if membership.role in {OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR}:
            return doc, True
        raise PermissionDenied("Interviewers cannot access private joining documents.")

    if doc.candidate_profile.user_id == request.user.pk:
        return doc, False

    raise PermissionDenied("You are not authorized to access this joining document.")


# ---------------------------------------------------------------------------
# HR & Senior HR: Digital Offer Management
# ---------------------------------------------------------------------------


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_offers_list(request):
    org = request.active_org
    offers_qs = scope_to_organization(
        OfferLetter.objects.select_related("candidate_profile", "application__job", "approved_by"),
        org,
    ).order_by("-updated_at")
    offers_page = Paginator(list(offers_qs), 15).get_page(request.GET.get("page"))
    eligible_applications = list(
        scope_to_organization(
            JobApplication.objects.select_related("job", "candidate_profile"),
            org,
        )
        .filter(status=JobApplication.Status.SELECTED)
        .order_by("-updated_at")[:25]
    )
    return render(
        request,
        "onboarding/hr_offers_list.html",
        {
            "offers": offers_page,
            "page_obj": offers_page,
            "eligible_applications": eligible_applications,
            "membership": request.active_membership,
        },
    )


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_offer_create(request, application_id):
    org = request.active_org
    application = get_org_object_or_404(
        JobApplication.objects.select_related("job", "candidate_profile"),
        org,
        pk=application_id,
    )
    decision = HiringDecision.objects.filter(
        organization=org,
        application=application,
        status=HiringDecision.WorkflowStatus.APPROVED,
        decision=HiringDecision.Decision.SELECTED,
    ).first()
    if decision is None or application.status not in {
        JobApplication.Status.SELECTED,
        JobApplication.Status.OFFERED,
        JobApplication.Status.HIRED,
    }:
        messages.error(
            request,
            "Offers can only be created after Senior HR approves a Selected hiring decision.",
        )
        return redirect("interviews:hr_application_decision", application_id=application.pk)

    if active_offer := OfferLetter.objects.filter(
        application=application, is_active=True, status__in=OfferLetter.ACTIVE_STATUSES
    ).first():
        messages.info(request, "Opened the active offer for this application.")
        return redirect("onboarding:hr_offer_detail", offer_id=active_offer.pk)

    today = timezone.localdate()
    initial = {
        "job_title": application.job.title,
        "department": application.job.department,
        "employment_type": application.job.employment_type,
        "work_location": application.job.location,
        "expiry_date": today + timedelta(days=7),
        "joining_date": today + timedelta(days=21),
        "terms_and_conditions": (
            "1. Employment is contingent on completing onboarding steps.\n"
            "2. Fictional demonstration offer issued for portfolio evaluation."
        ),
    }
    form = OfferLetterForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            offer = save_offer_draft(
                application=application,
                actor=request.user,
                actor_role=request.active_membership.role,
                **form.cleaned_data,
            )
            messages.success(request, f"Offer draft {offer.reference_number} created.")
            return redirect("onboarding:hr_offer_detail", offer_id=offer.pk)
        except ValidationError as exc:
            for msg in exc.messages:
                form.add_error(None, msg)

    return render(
        request,
        "onboarding/hr_offer_form.html",
        {"form": form, "application": application, "is_edit": False},
    )


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_offer_detail(request, offer_id):
    org = request.active_org
    membership = request.active_membership
    offer = get_org_object_or_404(
        OfferLetter.objects.select_related(
            "candidate_profile", "application__job", "prepared_by", "approved_by", "issued_by"
        ),
        org,
        pk=offer_id,
    )
    version_history = list(
        OfferLetter.objects.filter(organization=org, application=offer.application).order_by(
            "-version_number"
        )
    )
    can_edit = offer.status in {OfferLetter.Status.DRAFT, OfferLetter.Status.APPROVED}
    form = OfferLetterForm(
        request.POST if request.POST.get("form_type") == "edit_offer" else None,
        instance=offer,
    )

    if request.method == "POST":
        form_type = request.POST.get("form_type", "")
        try:
            if form_type == "edit_offer" and form.is_valid():
                was_approved = offer.status == OfferLetter.Status.APPROVED
                save_offer_draft(
                    application=offer.application,
                    actor=request.user,
                    actor_role=membership.role,
                    existing_offer=offer,
                    **form.cleaned_data,
                )
                offer.refresh_from_db()
                if was_approved and offer.status == OfferLetter.Status.DRAFT:
                    messages.warning(
                        request,
                        "Offer modified after approval — prior approval invalidated; Senior HR reapproval required.",
                    )
                else:
                    messages.success(request, "Offer draft updated.")
                return redirect("onboarding:hr_offer_detail", offer_id=offer.pk)

            if form_type == "approve_offer":
                approve_offer(offer=offer, actor=request.user, actor_role=membership.role)
                messages.success(request, f"Offer {offer.reference_number} approved by Senior HR.")
                return redirect("onboarding:hr_offer_detail", offer_id=offer.pk)

            if form_type == "issue_offer":
                issue_offer(offer=offer, actor=request.user, actor_role=membership.role)
                messages.success(
                    request,
                    f"Offer {offer.reference_number} PDF generated and issued to candidate.",
                )
                return redirect("onboarding:hr_offer_detail", offer_id=offer.pk)

            if form_type == "withdraw_offer":
                withdraw_offer(
                    offer=offer,
                    actor=request.user,
                    actor_role=membership.role,
                    reason=request.POST.get("withdrawal_reason", ""),
                )
                messages.info(request, f"Offer {offer.reference_number} withdrawn.")
                return redirect("onboarding:hr_offer_detail", offer_id=offer.pk)

            if form_type == "initiate_onboarding":
                ob = initiate_onboarding(
                    offer=offer,
                    actor=request.user,
                    actor_role=membership.role,
                    instructions=request.POST.get("instructions", ""),
                )
                messages.success(request, "Employee onboarding workflow initiated.")
                return redirect("onboarding:hr_onboarding_detail", onboarding_id=ob.pk)
        except ValidationError as exc:
            for msg in exc.messages:
                messages.error(request, msg)

    onboarding_record = getattr(offer, "onboarding_record", None)
    return render(
        request,
        "onboarding/hr_offer_detail.html",
        {
            "offer": offer,
            "membership": membership,
            "form": form,
            "can_edit": can_edit,
            "version_history": version_history,
            "onboarding_record": onboarding_record,
        },
    )


# ---------------------------------------------------------------------------
# HR & Senior HR: Employee Onboarding & Joining Document Review
# ---------------------------------------------------------------------------


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_onboarding_list(request):
    org = request.active_org
    records_qs = scope_to_organization(
        OnboardingRecord.objects.select_related(
            "candidate_profile", "application__job", "offer_letter"
        ).prefetch_related("documents"),
        org,
    ).order_by("joining_date")
    records_page = Paginator(list(records_qs), 15).get_page(request.GET.get("page"))
    return render(
        request,
        "onboarding/hr_onboarding_list.html",
        {"records": records_page, "page_obj": records_page},
    )


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_onboarding_detail(request, onboarding_id):
    org = request.active_org
    onboarding = get_org_object_or_404(
        OnboardingRecord.objects.select_related(
            "candidate_profile", "application__job", "offer_letter"
        ),
        org,
        pk=onboarding_id,
    )
    documents = list(onboarding.documents.all().order_by("created_at"))
    date_form = OnboardingJoiningDateForm(
        request.POST if request.POST.get("form_type") == "update_joining_date" else None,
        initial={"joining_date": onboarding.joining_date},
    )
    doc_req_form = JoiningDocumentRequestForm(
        request.POST if request.POST.get("form_type") == "request_document" else None
    )

    if request.method == "POST":
        form_type = request.POST.get("form_type", "")
        try:
            if form_type == "update_joining_date" and date_form.is_valid():
                update_onboarding_joining_date(
                    onboarding=onboarding,
                    new_joining_date=date_form.cleaned_data["joining_date"],
                    actor=request.user,
                    actor_role=request.active_membership.role,
                )
                messages.success(request, "Joining date updated.")
                return redirect("onboarding:hr_onboarding_detail", onboarding_id=onboarding.pk)

            if form_type == "request_document" and doc_req_form.is_valid():
                JoiningDocument.objects.create(
                    organization=org,
                    onboarding=onboarding,
                    candidate_profile=onboarding.candidate_profile,
                    title=doc_req_form.cleaned_data["title"].strip(),
                    category=doc_req_form.cleaned_data["category"],
                )
                messages.success(request, "Joining document request added.")
                return redirect("onboarding:hr_onboarding_detail", onboarding_id=onboarding.pk)

            if form_type == "review_document":
                doc = get_org_object_or_404(
                    JoiningDocument, org, pk=request.POST.get("doc_id"), onboarding=onboarding
                )
                rev_form = JoiningDocumentReviewForm(request.POST)
                if rev_form.is_valid():
                    review_joining_document(
                        doc=doc,
                        reviewer=request.user,
                        reviewer_role=request.active_membership.role,
                        decision_status=rev_form.cleaned_data["review_status"],
                        comment=rev_form.cleaned_data.get("hr_review_comment", ""),
                    )
                    messages.success(request, f"Updated review status for {doc.title}.")
                return redirect("onboarding:hr_onboarding_detail", onboarding_id=onboarding.pk)

            if form_type == "toggle_checklist":
                toggle_checklist_item(
                    onboarding=onboarding,
                    item_id=request.POST.get("item_id", ""),
                    actor=request.user,
                    is_hr=True,
                )
                messages.success(request, "Checklist updated.")
                return redirect("onboarding:hr_onboarding_detail", onboarding_id=onboarding.pk)

            if form_type in {"confirm_joining", "complete_onboarding"}:
                confirm_candidate_joining(
                    onboarding=onboarding,
                    actor=request.user,
                    actor_role=request.active_membership.role,
                    mark_completed=(form_type == "complete_onboarding"),
                )
                messages.success(
                    request,
                    "Onboarding completed and candidate marked Hired."
                    if form_type == "complete_onboarding"
                    else "Candidate joining confirmed and application marked Hired.",
                )
                return redirect("onboarding:hr_onboarding_detail", onboarding_id=onboarding.pk)
        except ValidationError as exc:
            for msg in exc.messages:
                messages.error(request, msg)

    return render(
        request,
        "onboarding/hr_onboarding_detail.html",
        {
            "onboarding": onboarding,
            "documents": documents,
            "date_form": date_form,
            "doc_req_form": doc_req_form,
            "review_form": JoiningDocumentReviewForm(),
        },
    )


# ---------------------------------------------------------------------------
# Candidate Portal: Offers & Onboarding
# ---------------------------------------------------------------------------


@candidate_access_required
def candidate_offers_list(request):
    offers = list(
        OfferLetter.objects.select_related("organization", "application__job")
        .filter(
            candidate_profile__user=request.user,
            status__in=[
                OfferLetter.Status.ISSUED,
                OfferLetter.Status.ACCEPTED,
                OfferLetter.Status.DECLINED,
                OfferLetter.Status.EXPIRED,
                OfferLetter.Status.WITHDRAWN,
            ],
        )
        .order_by("-created_at")
    )
    return render(
        request,
        "onboarding/candidate_offers_list.html",
        {"offers": offers},
    )


@candidate_access_required
def candidate_offer_detail(request, offer_id):
    offer = get_object_or_404(
        OfferLetter.objects.select_related("organization", "application__job", "candidate_profile"),
        pk=offer_id,
    )
    if offer.candidate_profile.user_id != request.user.pk:
        raise PermissionDenied("You can only view your own offers.")
    if offer.status in {OfferLetter.Status.DRAFT, OfferLetter.Status.APPROVED}:
        raise PermissionDenied("This offer has not been issued yet.")

    if request.method == "POST":
        action = request.POST.get("action", "")
        try:
            respond_to_offer(
                offer=offer,
                candidate_user=request.user,
                response_choice=action,
                decline_reason=request.POST.get("decline_reason", ""),
            )
            messages.success(
                request,
                "Offer accepted! HR will initiate onboarding shortly."
                if action == "accept"
                else "Offer declined.",
            )
            return redirect("onboarding:candidate_offer_detail", offer_id=offer.pk)
        except ValidationError as exc:
            for msg in exc.messages:
                messages.error(request, msg)

    onboarding_record = getattr(offer, "onboarding_record", None)
    return render(
        request,
        "onboarding/candidate_offer_detail.html",
        {
            "offer": offer,
            "onboarding_record": onboarding_record,
            "is_expired": offer.is_expired_now(),
        },
    )


@candidate_access_required
def candidate_onboarding_detail(request, onboarding_id):
    onboarding = get_object_or_404(
        OnboardingRecord.objects.select_related(
            "organization", "application__job", "candidate_profile", "offer_letter"
        ),
        pk=onboarding_id,
    )
    if onboarding.candidate_profile.user_id != request.user.pk:
        raise PermissionDenied("You can only access your own onboarding checklist.")

    documents = list(onboarding.documents.all().order_by("created_at"))
    if request.method == "POST":
        form_type = request.POST.get("form_type", "")
        try:
            if form_type == "upload_document":
                doc = get_object_or_404(
                    JoiningDocument, pk=request.POST.get("doc_id"), onboarding=onboarding
                )
                up_form = JoiningDocumentUploadForm(request.POST, request.FILES)
                if up_form.is_valid():
                    upload_joining_document_file(
                        doc=doc,
                        uploaded_file=up_form.cleaned_data["file"],
                        candidate_user=request.user,
                    )
                    messages.success(request, f"Uploaded {doc.title} for HR review.")
                else:
                    for errs in up_form.errors.values():
                        for err in errs:
                            messages.error(request, err)
                return redirect("onboarding:candidate_onboarding_detail", onboarding_id=onboarding.pk)

            if form_type == "toggle_checklist":
                toggle_checklist_item(
                    onboarding=onboarding,
                    item_id=request.POST.get("item_id", ""),
                    actor=request.user,
                    is_hr=False,
                )
                messages.success(request, "Checklist item updated.")
                return redirect("onboarding:candidate_onboarding_detail", onboarding_id=onboarding.pk)
        except ValidationError as exc:
            for msg in exc.messages:
                messages.error(request, msg)

    return render(
        request,
        "onboarding/candidate_onboarding_detail.html",
        {
            "onboarding": onboarding,
            "documents": documents,
            "upload_form": JoiningDocumentUploadForm(),
        },
    )


# ---------------------------------------------------------------------------
# Protected PDF & Joining Document Preview / Download (Never Public URLs)
# ---------------------------------------------------------------------------


@login_required
def offer_pdf_download(request, offer_id):
    return _serve_offer_pdf(request, offer_id, as_attachment=True)


@login_required
def offer_pdf_preview(request, offer_id):
    return _serve_offer_pdf(request, offer_id, as_attachment=False)


def _serve_offer_pdf(request, offer_id, *, as_attachment: bool):
    offer, is_hr = _authorize_offer_participant(request, offer_id)
    if offer.pdf_file and offer.immutable_snapshot:
        try:
            handle = offer.pdf_file.open("rb")
            response = FileResponse(
                handle,
                content_type="application/pdf",
                as_attachment=as_attachment,
                filename=f"{offer.reference_number}.pdf",
            )
            response["X-Content-Type-Options"] = "nosniff"
            return response
        except Exception:
            pass

    if not is_hr and not offer.immutable_snapshot:
        raise PermissionDenied("Offer PDF is not available yet.")

    # Draft preview for HR before issuance (never persists or mutates issued snapshot)
    snapshot = offer.immutable_snapshot or {
        "reference_number": f"{offer.reference_number} (DRAFT PREVIEW)",
        "issued_date": timezone.localdate().isoformat(),
        "company_name": offer.organization.name,
        "company_contact": offer.organization.company_email,
        "candidate_name": offer.candidate_profile.full_name,
        "job_title": offer.job_title,
        "department": offer.department,
        "employment_type_display": offer.get_employment_type_display(),
        "work_location": offer.work_location,
        "compensation_display": f"{offer.currency} {offer.compensation_amount:,.2f} ({offer.get_compensation_period_display()})",
        "joining_date": offer.joining_date.isoformat(),
        "expiry_date": offer.expiry_date.isoformat(),
        "reporting_manager": offer.reporting_manager,
        "terms_and_conditions": offer.terms_and_conditions,
        "authorized_hr_name": request.user.full_name,
    }
    pdf_bytes = render_offer_letter_pdf(snapshot)
    resp = HttpResponse(pdf_bytes, content_type="application/pdf")
    disp = "attachment" if as_attachment else "inline"
    resp["Content-Disposition"] = f'{disp}; filename="{offer.reference_number}.pdf"'
    resp["X-Content-Type-Options"] = "nosniff"
    return resp


@login_required
def joining_document_download(request, doc_id):
    return _serve_joining_doc(request, doc_id, as_attachment=True)


@login_required
def joining_document_preview(request, doc_id):
    return _serve_joining_doc(request, doc_id, as_attachment=False)


def _serve_joining_doc(request, doc_id, *, as_attachment: bool):
    doc, _ = _authorize_joining_doc_participant(request, doc_id)
    if not doc.file:
        raise Http404("No document uploaded yet.")
    ext = Path(doc.original_filename or "").suffix.lower()
    content_type = {
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }.get(ext, "application/octet-stream")
    handle = doc.file.open("rb")
    response = FileResponse(
        handle,
        content_type=content_type,
        as_attachment=(as_attachment or ext == ".docx"),
        filename=doc.original_filename or f"document{ext}",
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response
