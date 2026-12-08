from datetime import datetime, time

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.models import OrganizationMembership
from ai_assistant.gemini_service import is_ai_configured
from ai_assistant.models import AIArtifact
from ai_assistant.services import run_ai_resume_analysis
from github_analyzer.forms import GitHubAnalysisTriggerForm
from github_analyzer.models import GitHubAnalysis
from interviews.models import (
    CandidateAppeal,
    CandidateFeedback,
    ClarificationThread,
    HiringDecision,
    Interview,
    InterviewAssignment,
)
from core.permissions import (
    candidate_access_required,
    get_org_object_or_404,
    org_role_required,
    parse_object_id,
    scope_to_organization,
)

from .forms import (
    ApplicationStatusUpdateForm,
    BulkResumeUploadForm,
    CandidatePersonalProfileForm,
    HRCandidateProfileForm,
    InternalNoteForm,
    JobApplicationForm,
    JobForm,
    SingleResumeUploadForm,
    TalentPoolAddForm,
)
from .models import (
    CandidateProfile,
    CandidateTimelineEvent,
    InternalNote,
    Job,
    JobApplication,
    ResumeDocument,
    TalentPoolEntry,
)
from .resume_parser import ResumeValidationError
from .services import (
    apply_to_job,
    compute_skill_overlap,
    get_or_create_personal_profile,
    ingest_resume_for_organization,
    normalize_skill_list,
    record_timeline_event,
    save_personal_resume,
)


def _get_authorized_resume_or_403(request, resume_id) -> ResumeDocument:
    """Enforce server-side tenant/owner isolation on protected resume previews and downloads."""
    resume = get_object_or_404(
        ResumeDocument.objects.select_related("organization", "candidate_profile", "personal_profile"),
        pk=resume_id,
    )
    membership = getattr(request, "active_membership", None)
    if (
        membership is not None
        and membership.is_hr_staff
        and resume.organization_id == membership.organization_id
    ):
        return resume
    if (
        membership is not None
        and membership.role == OrganizationMembership.Role.INTERVIEWER
        and resume.organization_id == membership.organization_id
        and resume.candidate_profile_id
        and InterviewAssignment.objects.filter(
            organization_id=membership.organization_id,
            interviewer=request.user,
            interview__candidate_profile_id=resume.candidate_profile_id,
        ).exists()
    ):
        return resume
    if resume.personal_profile_id and resume.personal_profile.user_id == request.user.pk:
        return resume
    if resume.candidate_profile_id and resume.candidate_profile.user_id == request.user.pk:
        return resume
    raise PermissionDenied("You do not have permission to access this resume.")


# ---------------------------------------------------------------------------
# HR & Senior HR: Job Management
# ---------------------------------------------------------------------------


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_job_list(request):
    org = request.active_org
    jobs = scope_to_organization(Job.objects.all(), org).annotate(
        applicant_count=Count("applications")
    )
    q = request.GET.get("q", "").strip()
    status_filter = request.GET.get("status", "").strip()
    work_mode_filter = request.GET.get("work_mode", "").strip()

    if q:
        jobs = jobs.filter(
            Q(title__icontains=q)
            | Q(department__icontains=q)
            | Q(location__icontains=q)
        )
    if status_filter in Job.Status.values:
        jobs = jobs.filter(status=status_filter)
    if work_mode_filter in Job.WorkMode.values:
        jobs = jobs.filter(work_mode=work_mode_filter)

    paginator = Paginator(jobs.order_by("-created_at"), 10)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "recruitment/hr_job_list.html",
        {
            "page_obj": page_obj,
            "q": q,
            "status_filter": status_filter,
            "work_mode_filter": work_mode_filter,
            "status_choices": Job.Status.choices,
            "work_mode_choices": Job.WorkMode.choices,
        },
    )


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_job_create(request):
    org = request.active_org
    form = JobForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        job = form.save(commit=False)
        job.organization = org
        job.created_by = request.user
        if request.POST.get("action") == "publish":
            job.publish()
        job.save()
        messages.success(request, f"Job '{job.title}' saved ({job.get_status_display()}).")
        return redirect("recruitment:hr_job_list")
    return render(
        request,
        "recruitment/hr_job_form.html",
        {"form": form, "is_edit": False},
    )


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_job_edit(request, job_id):
    job = get_org_object_or_404(Job, request.active_org, pk=job_id)
    form = JobForm(request.POST or None, instance=job)
    if request.method == "POST" and form.is_valid():
        updated_job = form.save()
        messages.success(request, f"Job '{updated_job.title}' updated.")
        return redirect("recruitment:hr_job_list")
    return render(
        request,
        "recruitment/hr_job_form.html",
        {"form": form, "job": job, "is_edit": True},
    )


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_job_publish(request, job_id):
    job = get_org_object_or_404(Job, request.active_org, pk=job_id)
    job.publish()
    job.save(update_fields=["status", "published_at", "closed_at", "updated_at"])
    messages.success(request, f"Job '{job.title}' is now published.")
    return redirect("recruitment:hr_job_list")


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_job_close(request, job_id):
    job = get_org_object_or_404(Job, request.active_org, pk=job_id)
    job.close()
    job.save(update_fields=["status", "closed_at", "updated_at"])
    messages.success(request, f"Job '{job.title}' has been closed.")
    return redirect("recruitment:hr_job_list")


# ---------------------------------------------------------------------------
# HR & Senior HR: ATS, Shortlisting, Comparison & Candidate Management
# ---------------------------------------------------------------------------


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_applicant_list(request, job_id=None):
    org = request.active_org
    selected_job = None
    apps = scope_to_organization(
        JobApplication.objects.select_related("job", "candidate_profile", "resume_document"),
        org,
    )

    if job_id is not None:
        selected_job = get_org_object_or_404(Job, org, pk=job_id)
        apps = apps.filter(job=selected_job)
    elif request.GET.get("job"):
        parsed_job_id = parse_object_id(request.GET.get("job"))
        if parsed_job_id:
            selected_job = get_org_object_or_404(Job, org, pk=parsed_job_id)
            apps = apps.filter(job=selected_job)

    q = request.GET.get("q", "").strip()
    skill = request.GET.get("skill", "").strip()
    status_filter = request.GET.get("status", "").strip()
    date_from = request.GET.get("date_from", "").strip()
    date_to = request.GET.get("date_to", "").strip()
    shortlisted_only = request.GET.get("shortlisted") == "1"
    min_exp = request.GET.get("min_exp", "").strip()

    if q:
        apps = apps.filter(
            Q(candidate_profile__full_name__icontains=q)
            | Q(candidate_profile__email__icontains=q)
            | Q(job__title__icontains=q)
        )
    if status_filter in JobApplication.Status.values:
        apps = apps.filter(status=status_filter)
    if shortlisted_only:
        apps = apps.filter(is_shortlisted=True)
    if date_from:
        try:
            dt_from = timezone.make_aware(
                datetime.combine(datetime.strptime(date_from, "%Y-%m-%d").date(), time.min)
            )
            apps = apps.filter(applied_at__gte=dt_from)
        except ValueError:
            pass
    if date_to:
        try:
            dt_to = timezone.make_aware(
                datetime.combine(datetime.strptime(date_to, "%Y-%m-%d").date(), time.max)
            )
            apps = apps.filter(applied_at__lte=dt_to)
        except ValueError:
            pass

    app_list = list(apps.order_by("-applied_at"))
    if skill:
        skill_lower = skill.lower()
        app_list = [
            a
            for a in app_list
            if any(skill_lower in s.lower() for s in (a.candidate_profile.technical_skills or []))
        ]
    if min_exp.isdigit():
        min_entries = int(min_exp)
        app_list = [
            a for a in app_list if len(a.candidate_profile.experience or []) >= min_entries
        ]

    paginator = Paginator(app_list, 15)
    page_obj = paginator.get_page(request.GET.get("page"))
    org_jobs = scope_to_organization(Job.objects.all(), org).order_by("title")

    return render(
        request,
        "recruitment/hr_applicant_list.html",
        {
            "page_obj": page_obj,
            "selected_job": selected_job,
            "org_jobs": org_jobs,
            "q": q,
            "skill": skill,
            "min_exp": min_exp,
            "status_filter": status_filter,
            "date_from": date_from,
            "date_to": date_to,
            "shortlisted_only": shortlisted_only,
            "status_choices": JobApplication.Status.choices,
        },
    )


def _safe_next_url(request, fallback: str) -> str:
    candidate_url = request.POST.get("next") or request.META.get("HTTP_REFERER") or ""
    if candidate_url and url_has_allowed_host_and_scheme(
        candidate_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate_url
    return fallback


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_application_status_update(request, application_id):
    org = request.active_org
    application = get_org_object_or_404(
        JobApplication.objects.select_related("job", "candidate_profile"),
        org,
        pk=application_id,
    )
    form = ApplicationStatusUpdateForm(request.POST, application=application)
    next_url = _safe_next_url(request, "recruitment:hr_applicant_list")

    if not form.is_valid():
        messages.error(
            request,
            "Requested status transition is not permitted in the current recruitment stage.",
        )
        return redirect(next_url)

    old_status = application.status
    new_status = form.cleaned_data["status"]
    note = form.cleaned_data.get("note", "").strip()

    if not application.can_hr_transition_to(new_status):
        messages.error(request, "Requested status transition is not permitted.")
        return redirect(next_url)

    application.status = new_status
    application.is_shortlisted = new_status == JobApplication.Status.SHORTLISTED
    application.save(update_fields=["status", "is_shortlisted", "updated_at"])

    if new_status == JobApplication.Status.SHORTLISTED:
        event_type = CandidateTimelineEvent.EventType.CANDIDATE_SHORTLISTED
        title = f"Shortlisted for {application.job.title}"
        candidate_visible = True
    elif new_status == JobApplication.Status.UNDER_REVIEW:
        event_type = CandidateTimelineEvent.EventType.APPLICATION_REVIEWED
        title = f"Application under review for {application.job.title}"
        candidate_visible = True
    else:
        event_type = CandidateTimelineEvent.EventType.APPLICATION_STATUS_CHANGED
        title = f"Status updated to {application.get_status_display()} ({application.job.title})"
        candidate_visible = True

    record_timeline_event(
        organization=org,
        candidate_profile=application.candidate_profile,
        application=application,
        event_type=event_type,
        event_title=title,
        event_description=note or f"Moved from {old_status} to {new_status}.",
        details={"job_title": application.job.title, "note_provided": bool(note)},
        previous_status=old_status,
        new_status=new_status,
        responsible_user=request.user,
        is_candidate_visible=candidate_visible,
    )
    messages.success(
        request,
        f"Updated {application.candidate_profile.full_name} to {application.get_status_display()}.",
    )
    return redirect(next_url)


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_shortlist_toggle(request, application_id):
    org = request.active_org
    application = get_org_object_or_404(
        JobApplication.objects.select_related("job", "candidate_profile"),
        org,
        pk=application_id,
    )
    next_url = _safe_next_url(request, "recruitment:hr_applicant_list")
    if not application.can_hr_transition_to(JobApplication.Status.SHORTLISTED):
        messages.error(request, "This application cannot be shortlisted from its current stage.")
        return redirect(next_url)

    old_status = application.status
    application.status = JobApplication.Status.SHORTLISTED
    application.is_shortlisted = True
    application.save(update_fields=["status", "is_shortlisted", "updated_at"])

    record_timeline_event(
        organization=org,
        candidate_profile=application.candidate_profile,
        application=application,
        event_type=CandidateTimelineEvent.EventType.CANDIDATE_SHORTLISTED,
        event_title=f"Shortlisted for {application.job.title}",
        event_description=f"Shortlisted {application.candidate_profile.full_name}.",
        details={"job_title": application.job.title},
        previous_status=old_status,
        new_status=JobApplication.Status.SHORTLISTED,
        responsible_user=request.user,
        is_candidate_visible=True,
    )
    messages.success(request, f"{application.candidate_profile.full_name} shortlisted.")
    return redirect(next_url)


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_candidate_compare(request):
    org = request.active_org
    raw_ids = request.GET.getlist("app")
    parsed_ids = [pid for raw in raw_ids if (pid := parse_object_id(raw)) is not None][:4]
    selected_apps = []
    if parsed_ids:
        selected_apps = list(
            scope_to_organization(
                JobApplication.objects.select_related(
                    "job", "candidate_profile", "resume_document"
                ),
                org,
            ).filter(pk__in=parsed_ids)
        )

    available_apps = scope_to_organization(
        JobApplication.objects.select_related("job", "candidate_profile"), org
    ).order_by("-applied_at")[:50]

    return render(
        request,
        "recruitment/hr_candidate_compare.html",
        {
            "selected_apps": selected_apps,
            "available_apps": available_apps,
            "selected_id_strs": {str(a.pk) for a in selected_apps},
        },
    )


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_candidate_list(request):
    org = request.active_org
    candidates = scope_to_organization(CandidateProfile.objects.all(), org).annotate(
        application_count=Count("applications")
    )
    q = request.GET.get("q", "").strip()
    needs_confirm = request.GET.get("needs_confirmation") == "1"

    if q:
        candidates = candidates.filter(
            Q(full_name__icontains=q)
            | Q(email__icontains=q)
            | Q(location__icontains=q)
        )
    if needs_confirm:
        candidates = candidates.filter(needs_manual_confirmation=True)

    paginator = Paginator(candidates.order_by("-updated_at"), 15)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "recruitment/hr_candidate_list.html",
        {
            "page_obj": page_obj,
            "q": q,
            "needs_confirm": needs_confirm,
        },
    )


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_candidate_detail(request, candidate_id):
    org = request.active_org
    candidate = get_org_object_or_404(CandidateProfile, org, pk=candidate_id)

    resumes = ResumeDocument.objects.filter(
        organization=org, candidate_profile=candidate
    ).order_by("-version_number")
    current_resume = resumes.filter(is_current=True).first() or resumes.first()

    applications = list(
        JobApplication.objects.select_related("job", "resume_document")
        .filter(organization=org, candidate_profile=candidate)
        .order_by("-applied_at")
    )
    for app in applications:
        app.status_form = ApplicationStatusUpdateForm(application=app)

    event_type_filter = request.GET.get("event_type", "").strip()
    timeline_q = request.GET.get("timeline_q", "").strip()
    timeline_qs = CandidateTimelineEvent.objects.filter(
        organization=org, candidate_profile=candidate
    )
    if event_type_filter in CandidateTimelineEvent.EventType.values:
        timeline_qs = timeline_qs.filter(event_type=event_type_filter)
    if timeline_q:
        timeline_qs = timeline_qs.filter(
            Q(event_title__icontains=timeline_q) | Q(event_description__icontains=timeline_q)
        )
    timeline_paginator = Paginator(timeline_qs.order_by("-created_at"), 10)
    timeline_page = timeline_paginator.get_page(request.GET.get("history_page"))

    internal_notes = InternalNote.objects.filter(
        organization=org, candidate_profile=candidate
    ).order_by("-created_at")
    latest_github = (
        GitHubAnalysis.objects.filter(organization=org, candidate_profile=candidate)
        .order_by("-created_at")
        .first()
    )
    candidate_interviews = list(
        Interview.objects.select_related("application__job")
        .prefetch_related("assignments__interviewer", "evaluations__interviewer")
        .filter(organization=org, candidate_profile=candidate)
        .order_by("round_number", "scheduled_start")
    )
    latest_overview = (
        AIArtifact.objects.filter(
            organization=org,
            candidate_profile=candidate,
            output_type=AIArtifact.OutputType.CANDIDATE_OVERVIEW,
        )
        .order_by("-generated_at")
        .first()
    )
    latest_resume_ai = (
        AIArtifact.objects.filter(
            organization=org,
            candidate_profile=candidate,
            output_type=AIArtifact.OutputType.RESUME_ANALYSIS,
        )
        .order_by("-generated_at")
        .first()
    )

    candidate_decisions = list(
        HiringDecision.objects.select_related("application__job", "proposed_by", "approved_by")
        .filter(organization=org, candidate_profile=candidate)
        .order_by("-updated_at")
    )
    candidate_feedbacks = list(
        CandidateFeedback.objects.select_related("application__job", "approved_by", "published_by")
        .filter(organization=org, application__candidate_profile=candidate)
        .order_by("-updated_at")
    )
    candidate_clarifications = list(
        ClarificationThread.objects.select_related("application__job", "requested_by", "target_interviewer")
        .filter(organization=org, application__candidate_profile=candidate)
        .order_by("-created_at")
    )
    candidate_appeals = list(
        CandidateAppeal.objects.select_related("application__job", "reviewed_by")
        .filter(organization=org, candidate_profile=candidate)
        .order_by("-submitted_at")
    )
    from onboarding.models import OfferLetter, OnboardingRecord

    active_talent_pool_entry = TalentPoolEntry.objects.filter(
        organization=org,
        candidate_profile=candidate,
        status=TalentPoolEntry.Status.ACTIVE,
    ).first()
    candidate_offers = list(
        OfferLetter.objects.select_related("application__job")
        .filter(organization=org, candidate_profile=candidate)
        .order_by("-version_number", "-created_at")
    )
    candidate_onboardings = list(
        OnboardingRecord.objects.select_related("application__job")
        .filter(organization=org, candidate_profile=candidate)
        .order_by("-created_at")
    )

    return render(
        request,
        "recruitment/hr_candidate_detail.html",
        {
            "candidate": candidate,
            "resumes": resumes,
            "current_resume": current_resume,
            "applications": applications,
            "timeline_page": timeline_page,
            "event_type_filter": event_type_filter,
            "timeline_q": timeline_q,
            "event_type_choices": CandidateTimelineEvent.EventType.choices,
            "internal_notes": internal_notes,
            "note_form": InternalNoteForm(),
            "resume_upload_form": SingleResumeUploadForm(),
            "latest_github": latest_github,
            "github_form": GitHubAnalysisTriggerForm(
                initial={"github_input": candidate.github_url}
            ),
            "candidate_interviews": candidate_interviews,
            "latest_overview": latest_overview,
            "latest_resume_ai": latest_resume_ai,
            "ai_configured": is_ai_configured(),
            "candidate_decisions": candidate_decisions,
            "candidate_feedbacks": candidate_feedbacks,
            "candidate_clarifications": candidate_clarifications,
            "candidate_appeals": candidate_appeals,
            "active_talent_pool_entry": active_talent_pool_entry,
            "talent_pool_form": TalentPoolAddForm(applications=applications, candidate=candidate),
            "candidate_offers": candidate_offers,
            "candidate_onboardings": candidate_onboardings,
        },
    )


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_candidate_edit(request, candidate_id):
    org = request.active_org
    candidate = get_org_object_or_404(CandidateProfile, org, pk=candidate_id)
    form = HRCandidateProfileForm(request.POST or None, instance=candidate)
    if request.method == "POST" and form.is_valid():
        updated = form.save()
        # Refresh skill overlap on active applications for this candidate
        for app in JobApplication.objects.select_related("job").filter(
            organization=org, candidate_profile=updated
        ):
            matched, missing, percent = compute_skill_overlap(
                app.job.required_skills, updated.technical_skills
            )
            app.matched_skills = matched
            app.missing_required_skills = missing
            app.skill_match_percent = percent
            app.save(
                update_fields=[
                    "matched_skills",
                    "missing_required_skills",
                    "skill_match_percent",
                    "updated_at",
                ]
            )
        messages.success(request, f"Updated candidate record for {updated.full_name}.")
        return redirect("recruitment:hr_candidate_detail", candidate_id=updated.pk)

    return render(
        request,
        "recruitment/hr_candidate_edit.html",
        {"form": form, "candidate": candidate},
    )


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_candidate_add_note(request, candidate_id):
    org = request.active_org
    candidate = get_org_object_or_404(CandidateProfile, org, pk=candidate_id)
    form = InternalNoteForm(request.POST)
    if form.is_valid():
        application = None
        raw_app_id = request.POST.get("application_id", "")
        if parsed_app_id := parse_object_id(raw_app_id):
            application = get_org_object_or_404(
                JobApplication, org, pk=parsed_app_id, candidate_profile=candidate
            )
        note = InternalNote.objects.create(
            organization=org,
            candidate_profile=candidate,
            application=application,
            author=request.user,
            author_name=request.user.full_name,
            content=form.cleaned_data["content"].strip(),
        )
        record_timeline_event(
            organization=org,
            candidate_profile=candidate,
            application=application,
            event_type=CandidateTimelineEvent.EventType.INTERNAL_NOTE_ADDED,
            event_title="Internal HR note added",
            event_description="Confidential HR note recorded.",
            details={"note_id": str(note.pk)},
            responsible_user=request.user,
            is_candidate_visible=False,
        )
        messages.success(request, "Internal note added.")
    else:
        messages.error(request, "Note content cannot be empty.")
    return redirect("recruitment:hr_candidate_detail", candidate_id=candidate.pk)


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_candidate_upload_resume(request, candidate_id):
    org = request.active_org
    candidate = get_org_object_or_404(CandidateProfile, org, pk=candidate_id)
    form = SingleResumeUploadForm(request.POST, request.FILES)
    if form.is_valid():
        try:
            _, resume, is_dup = ingest_resume_for_organization(
                organization=org,
                uploaded_file=form.cleaned_data["file"],
                uploaded_by=request.user,
                candidate_profile=candidate,
            )
            if is_dup:
                messages.info(
                    request,
                    f"Exact duplicate resume already exists (v{resume.version_number}).",
                )
            else:
                if request.POST.get("use_ai_extraction") == "1":
                    run_ai_resume_analysis(resume, requested_by=request.user)
                messages.success(
                    request,
                    f"Uploaded resume v{resume.version_number} ({resume.original_filename}).",
                )
        except ResumeValidationError as exc:
            messages.error(request, str(exc))
    else:
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, err)
    return redirect("recruitment:hr_candidate_detail", candidate_id=candidate.pk)


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_bulk_resume_upload(request):
    org = request.active_org
    form = BulkResumeUploadForm(request.POST or None, request.FILES or None)
    results = []

    if request.method == "POST" and form.is_valid():
        for uploaded_file in form.cleaned_data["files"]:
            filename = getattr(uploaded_file, "name", "resume")
            try:
                candidate, resume, is_dup = ingest_resume_for_organization(
                    organization=org,
                    uploaded_file=uploaded_file,
                    uploaded_by=request.user,
                )
                if not is_dup and request.POST.get("use_ai_extraction") == "1":
                    run_ai_resume_analysis(resume, requested_by=request.user)
                results.append(
                    {
                        "filename": resume.original_filename,
                        "status": "duplicate" if is_dup else "success",
                        "candidate": candidate,
                        "resume": resume,
                        "message": (
                            f"Duplicate of existing v{resume.version_number}."
                            if is_dup
                            else f"Imported/updated as v{resume.version_number}."
                        ),
                    }
                )
            except ResumeValidationError as exc:
                results.append(
                    {
                        "filename": filename,
                        "status": "failed",
                        "candidate": None,
                        "resume": None,
                        "message": str(exc),
                    }
                )
            except Exception:
                results.append(
                    {
                        "filename": filename,
                        "status": "failed",
                        "candidate": None,
                        "resume": None,
                        "message": "Unexpected error while processing file.",
                    }
                )

    return render(
        request,
        "recruitment/hr_bulk_resume_upload.html",
        {"form": form, "results": results},
    )


# ---------------------------------------------------------------------------
# Protected Resume Preview & Download
# ---------------------------------------------------------------------------


@login_required
def resume_preview(request, resume_id):
    resume = _get_authorized_resume_or_403(request, resume_id)
    return render(
        request,
        "recruitment/resume_preview.html",
        {"resume": resume},
    )


@login_required
def resume_download(request, resume_id):
    resume = _get_authorized_resume_or_403(request, resume_id)
    if not resume.file or not resume.file.storage.exists(resume.file.name):
        raise Http404("Resume file not found.")
    fh = resume.file.open("rb")
    content_type = (
        "application/pdf"
        if resume.file_type == ResumeDocument.FileType.PDF
        else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    response = FileResponse(
        fh,
        as_attachment=True,
        filename=resume.original_filename,
        content_type=content_type,
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response


# ---------------------------------------------------------------------------
# Candidate Portal Views
# ---------------------------------------------------------------------------


@candidate_access_required
def candidate_job_board(request):
    jobs = Job.objects.select_related("organization").filter(
        status=Job.Status.PUBLISHED,
        organization__is_active=True,
    )
    q = request.GET.get("q", "").strip()
    location = request.GET.get("location", "").strip()
    work_mode = request.GET.get("work_mode", "").strip()
    employment_type = request.GET.get("employment_type", "").strip()

    if q:
        jobs = jobs.filter(
            Q(title__icontains=q)
            | Q(description__icontains=q)
            | Q(organization__name__icontains=q)
            | Q(required_skills__icontains=q)
            | Q(preferred_skills__icontains=q)
        )
    if location:
        jobs = jobs.filter(location__icontains=location)
    if work_mode in Job.WorkMode.values:
        jobs = jobs.filter(work_mode=work_mode)
    if employment_type in Job.EmploymentType.values:
        jobs = jobs.filter(employment_type=employment_type)

    paginator = Paginator(jobs.order_by("-published_at", "-created_at"), 10)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "recruitment/candidate_job_board.html",
        {
            "page_obj": page_obj,
            "q": q,
            "location": location,
            "work_mode": work_mode,
            "employment_type": employment_type,
            "work_mode_choices": Job.WorkMode.choices,
            "employment_type_choices": Job.EmploymentType.choices,
        },
    )


@candidate_access_required
def candidate_job_detail(request, job_id):
    job = get_object_or_404(
        Job.objects.select_related("organization"),
        pk=job_id,
        organization__is_active=True,
    )
    if job.status == Job.Status.DRAFT:
        raise Http404("Job posting not found.")

    existing_app = JobApplication.objects.filter(
        job=job,
        candidate_profile__user=request.user,
    ).first()
    personal_profile = get_or_create_personal_profile(request.user)
    saved_resume = (
        ResumeDocument.objects.filter(
            personal_profile=personal_profile,
            organization__isnull=True,
            is_current=True,
        ).first()
    )
    apply_form = JobApplicationForm(has_saved_resume=bool(saved_resume))

    return render(
        request,
        "recruitment/candidate_job_detail.html",
        {
            "job": job,
            "existing_app": existing_app,
            "saved_resume": saved_resume,
            "apply_form": apply_form,
        },
    )


@require_POST
@candidate_access_required
def candidate_job_apply(request, job_id):
    job = get_object_or_404(
        Job.objects.select_related("organization"),
        pk=job_id,
        organization__is_active=True,
    )
    if job.status == Job.Status.DRAFT:
        raise Http404("Job posting not found.")

    if not job.accepts_applications():
        messages.error(request, "This job posting is closed and no longer accepts applications.")
        return redirect("recruitment:candidate_job_detail", job_id=job.pk)

    personal_profile = get_or_create_personal_profile(request.user)
    saved_resume = (
        ResumeDocument.objects.filter(
            personal_profile=personal_profile,
            organization__isnull=True,
            is_current=True,
        ).first()
    )
    form = JobApplicationForm(
        request.POST,
        request.FILES,
        has_saved_resume=bool(saved_resume),
    )

    if form.is_valid():
        try:
            application = apply_to_job(
                user=request.user,
                job=job,
                uploaded_resume=form.cleaned_data.get("resume_file"),
                personal_resume=saved_resume if form.cleaned_data.get("use_saved_resume") else None,
                cover_note=form.cleaned_data.get("cover_note", ""),
            )
            messages.success(request, f"Application submitted for {job.title}.")
            return redirect(
                "recruitment:candidate_application_detail", application_id=application.pk
            )
        except (ValueError, ResumeValidationError) as exc:
            messages.error(request, str(exc))
    else:
        for errs in form.non_field_errors():
            messages.error(request, errs)
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, err)

    return redirect("recruitment:candidate_job_detail", job_id=job.pk)


@candidate_access_required
def candidate_profile_edit(request):
    personal_profile = get_or_create_personal_profile(request.user)
    profile_form = CandidatePersonalProfileForm(
        request.POST if request.POST.get("form_type") == "profile" else None,
        user=request.user,
        personal_profile=personal_profile,
    )
    resume_form = SingleResumeUploadForm(
        request.POST if request.POST.get("form_type") == "resume" else None,
        request.FILES if request.POST.get("form_type") == "resume" else None,
    )

    if request.method == "POST":
        form_type = request.POST.get("form_type")
        if form_type == "profile" and profile_form.is_valid():
            request.user.full_name = profile_form.cleaned_data["full_name"].strip()
            request.user.phone = profile_form.cleaned_data.get("phone", "").strip()
            request.user.save(update_fields=["full_name", "phone", "updated_at"])

            personal_profile.location = profile_form.cleaned_data.get("location", "").strip()
            personal_profile.professional_summary = profile_form.cleaned_data.get(
                "professional_summary", ""
            ).strip()
            personal_profile.technical_skills = normalize_skill_list(
                profile_form.cleaned_data.get("technical_skills_text", "")
            )
            personal_profile.education = [
                line.strip()
                for line in profile_form.cleaned_data.get("education_text", "").splitlines()
                if line.strip()
            ]
            personal_profile.experience = [
                line.strip()
                for line in profile_form.cleaned_data.get("experience_text", "").splitlines()
                if line.strip()
            ]
            personal_profile.projects = [
                line.strip()
                for line in profile_form.cleaned_data.get("projects_text", "").splitlines()
                if line.strip()
            ]
            personal_profile.github_url = profile_form.cleaned_data.get("github_url", "")
            personal_profile.linkedin_url = profile_form.cleaned_data.get("linkedin_url", "")
            personal_profile.portfolio_url = profile_form.cleaned_data.get("portfolio_url", "")
            personal_profile.save()
            messages.success(request, "Candidate profile updated.")
            return redirect("recruitment:candidate_profile_edit")

        if form_type == "resume" and resume_form.is_valid():
            try:
                resume, is_dup = save_personal_resume(
                    request.user, resume_form.cleaned_data["file"]
                )
                if is_dup:
                    messages.info(
                        request,
                        f"This exact resume is already saved as v{resume.version_number}.",
                    )
                else:
                    if request.POST.get("use_ai_extraction") == "1":
                        run_ai_resume_analysis(resume, requested_by=request.user)
                    messages.success(
                        request,
                        f"Saved resume v{resume.version_number} ({resume.original_filename}).",
                    )
                return redirect("recruitment:candidate_profile_edit")
            except ResumeValidationError as exc:
                messages.error(request, str(exc))

    resumes = ResumeDocument.objects.filter(
        personal_profile=personal_profile, organization__isnull=True
    ).order_by("-version_number")
    latest_github = (
        GitHubAnalysis.objects.filter(
            personal_profile=personal_profile, organization__isnull=True
        )
        .order_by("-created_at")
        .first()
    )
    latest_resume_ai = (
        AIArtifact.objects.filter(
            personal_profile=personal_profile,
            organization__isnull=True,
            output_type=AIArtifact.OutputType.RESUME_ANALYSIS,
        )
        .order_by("-generated_at")
        .first()
    )

    return render(
        request,
        "recruitment/candidate_profile_edit.html",
        {
            "personal_profile": personal_profile,
            "profile_form": profile_form,
            "resume_form": resume_form,
            "resumes": resumes,
            "latest_github": latest_github,
            "latest_resume_ai": latest_resume_ai,
            "ai_configured": is_ai_configured(),
            "github_form": GitHubAnalysisTriggerForm(
                initial={"github_input": personal_profile.github_url}
            ),
        },
    )


@candidate_access_required
def candidate_applications(request):
    apps = (
        JobApplication.objects.select_related("job", "organization", "resume_document")
        .filter(candidate_profile__user=request.user)
        .order_by("-applied_at")
    )
    paginator = Paginator(apps, 10)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(
        request,
        "recruitment/candidate_applications.html",
        {"page_obj": page_obj},
    )


@candidate_access_required
def candidate_application_detail(request, application_id):
    from interviews.decision_forms import CandidateAppealForm

    application = get_object_or_404(
        JobApplication.objects.select_related(
            "job", "organization", "candidate_profile", "resume_document"
        ),
        pk=application_id,
        candidate_profile__user=request.user,
    )
    # Candidates MUST only see candidate-visible timeline events and Senior-HR-published feedback
    timeline = CandidateTimelineEvent.objects.filter(
        application=application,
        is_candidate_visible=True,
    ).order_by("-created_at")

    published_feedback = CandidateFeedback.objects.filter(
        application=application,
        is_published=True,
        workflow_status=CandidateFeedback.WorkflowStatus.PUBLISHED,
    ).first()
    appeals = list(
        CandidateAppeal.objects.select_related("reviewed_by")
        .filter(application=application)
        .order_by("-submitted_at")
    )
    has_open_appeal = any(
        a.status in {CandidateAppeal.Status.PENDING, CandidateAppeal.Status.UNDER_REVIEW}
        for a in appeals
    )
    can_appeal = (
        application.status == JobApplication.Status.REJECTED and not has_open_appeal
    )
    from onboarding.models import OfferLetter, OnboardingRecord

    issued_offer = OfferLetter.objects.filter(
        application=application,
        status__in=[
            OfferLetter.Status.ISSUED,
            OfferLetter.Status.ACCEPTED,
            OfferLetter.Status.DECLINED,
            OfferLetter.Status.EXPIRED,
            OfferLetter.Status.WITHDRAWN,
        ],
    ).order_by("-version_number").first()
    onboarding_record = OnboardingRecord.objects.filter(application=application).first()

    return render(
        request,
        "recruitment/candidate_application_detail.html",
        {
            "application": application,
            "timeline": timeline,
            "published_feedback": published_feedback,
            "appeals": appeals,
            "can_appeal": can_appeal,
            "appeal_form": CandidateAppealForm(),
            "issued_offer": issued_offer,
            "onboarding_record": onboarding_record,
        },
    )


@require_POST
@candidate_access_required
def candidate_application_withdraw(request, application_id):
    application = get_object_or_404(
        JobApplication.objects.select_related("job", "organization", "candidate_profile"),
        pk=application_id,
        candidate_profile__user=request.user,
    )
    if not application.can_candidate_withdraw():
        messages.error(request, "This application can no longer be withdrawn.")
        return redirect(
            "recruitment:candidate_application_detail", application_id=application.pk
        )

    old_status = application.status
    application.status = JobApplication.Status.WITHDRAWN
    application.is_shortlisted = False
    application.save(update_fields=["status", "is_shortlisted", "updated_at"])

    from onboarding.models import OfferLetter

    for stale_offer in OfferLetter.objects.filter(
        application=application, is_active=True, status__in=OfferLetter.ACTIVE_STATUSES
    ):
        stale_offer.status = OfferLetter.Status.WITHDRAWN
        stale_offer.is_active = False
        stale_offer.withdrawal_reason = "Candidate withdrew application."
        stale_offer.save()

    record_timeline_event(
        organization=application.organization,
        candidate_profile=application.candidate_profile,
        application=application,
        event_type=CandidateTimelineEvent.EventType.APPLICATION_STATUS_CHANGED,
        event_title=f"Application withdrawn ({application.job.title})",
        event_description="Candidate withdrew application.",
        previous_status=old_status,
        new_status=JobApplication.Status.WITHDRAWN,
        responsible_user=request.user,
        is_candidate_visible=True,
    )
    messages.info(request, f"Your application for {application.job.title} has been withdrawn.")
    return redirect("recruitment:candidate_applications")


# ---------------------------------------------------------------------------
# Phase 8: Organization-Scoped Talent Pool Management
# ---------------------------------------------------------------------------


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_talent_pool_list(request):
    org = request.active_org
    q = request.GET.get("q", "").strip()
    skill_filter = request.GET.get("skill", "").strip()
    job_filter = request.GET.get("job_id", "").strip()
    status_filter = request.GET.get("status", TalentPoolEntry.Status.ACTIVE).strip()
    if status_filter not in {TalentPoolEntry.Status.ACTIVE, TalentPoolEntry.Status.ARCHIVED, "all"}:
        status_filter = TalentPoolEntry.Status.ACTIVE

    qs = scope_to_organization(
        TalentPoolEntry.objects.select_related(
            "candidate_profile", "source_application__job", "added_by", "archived_by"
        ).prefetch_related("candidate_profile__applications__job"),
        org,
    )
    if status_filter in {TalentPoolEntry.Status.ACTIVE, TalentPoolEntry.Status.ARCHIVED}:
        qs = qs.filter(status=status_filter)
    if q:
        qs = qs.filter(
            Q(candidate_profile__full_name__icontains=q)
            | Q(candidate_profile__email__icontains=q)
            | Q(reason__icontains=q)
            | Q(internal_notes__icontains=q)
        )

    entries = list(qs.order_by("-updated_at"))
    if skill_filter:
        low = skill_filter.lower()
        entries = [
            e
            for e in entries
            if any(low in s.lower() for s in (e.skills_tags or []))
            or any(low in s.lower() for s in (e.candidate_profile.technical_skills or []))
            or any(low in str(exp).lower() for exp in (e.candidate_profile.experience or []))
        ]
    if job_filter:
        entries = [
            e
            for e in entries
            if (e.source_application and str(e.source_application.job_id) == job_filter)
            or any(str(a.job_id) == job_filter for a in e.candidate_profile.applications.all())
        ]

    open_jobs = list(
        Job.objects.filter(organization=org, status=Job.Status.PUBLISHED).order_by("-created_at")
    )
    all_org_jobs = list(Job.objects.filter(organization=org).order_by("-created_at"))
    entries_page = Paginator(entries, 15).get_page(request.GET.get("page"))
    return render(
        request,
        "recruitment/hr_talent_pool_list.html",
        {
            "entries": entries_page,
            "page_obj": entries_page,
            "q": q,
            "skill_filter": skill_filter,
            "job_filter": job_filter,
            "status_filter": status_filter,
            "open_jobs": open_jobs,
            "all_org_jobs": all_org_jobs,
        },
    )


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_talent_pool_add(request, candidate_id):
    org = request.active_org
    candidate = get_org_object_or_404(CandidateProfile, org, pk=candidate_id)
    apps = list(
        JobApplication.objects.select_related("job").filter(
            organization=org, candidate_profile=candidate
        )
    )
    form = TalentPoolAddForm(request.POST, applications=apps, candidate=candidate)
    if form.is_valid():
        source_app = None
        if parsed_app_id := parse_object_id(form.cleaned_data.get("source_application", "")):
            source_app = get_org_object_or_404(
                JobApplication, org, pk=parsed_app_id, candidate_profile=candidate
            )
        tags = normalize_skill_list(form.cleaned_data.get("skills_tags_text", ""))
        from django.core.exceptions import ValidationError as DjangoValidationError

        try:
            entry = TalentPoolEntry.objects.create(
                organization=org,
                candidate_profile=candidate,
                source_application=source_app,
                skills_tags=tags,
                reason=form.cleaned_data["reason"],
                internal_notes=form.cleaned_data.get("internal_notes", ""),
                status=TalentPoolEntry.Status.ACTIVE,
                added_by=request.user,
            )
            record_timeline_event(
                organization=org,
                candidate_profile=candidate,
                application=source_app,
                event_type=CandidateTimelineEvent.EventType.TALENT_POOL_ADDED,
                event_title=f"Added to {org.name} Talent Pool",
                event_description=entry.reason,
                details={"talent_pool_entry_id": str(entry.pk), "tags": tags},
                responsible_user=request.user,
                is_candidate_visible=False,
            )
            messages.success(request, f"Added {candidate.full_name} to the talent pool.")
        except DjangoValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
    else:
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, err)
    return redirect("recruitment:hr_candidate_detail", candidate_id=candidate.pk)


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_talent_pool_archive(request, entry_id):
    org = request.active_org
    entry = get_org_object_or_404(
        TalentPoolEntry.objects.select_related("candidate_profile", "source_application"),
        org,
        pk=entry_id,
    )
    if entry.status != TalentPoolEntry.Status.ARCHIVED:
        entry.status = TalentPoolEntry.Status.ARCHIVED
        entry.archived_by = request.user
        entry.archived_at = timezone.now()
        entry.save()
        record_timeline_event(
            organization=org,
            candidate_profile=entry.candidate_profile,
            application=entry.source_application,
            event_type=CandidateTimelineEvent.EventType.TALENT_POOL_ARCHIVED,
            event_title=f"Archived from {org.name} Talent Pool",
            details={"talent_pool_entry_id": str(entry.pk)},
            responsible_user=request.user,
            is_candidate_visible=False,
        )
        messages.info(request, f"Archived {entry.candidate_profile.full_name} from talent pool.")
    return redirect(_safe_next_url(request, "recruitment:hr_talent_pool_list"))


@candidate_access_required
def candidate_data_export(request):
    """Export the authenticated candidate's own portable data & candidate-visible history as JSON."""
    from onboarding.models import JoiningDocument, OfferLetter, OnboardingRecord

    personal_profile = get_or_create_personal_profile(request.user)
    personal_resumes = list(
        ResumeDocument.objects.filter(personal_profile=personal_profile, organization__isnull=True)
        .order_by("-version_number")
        .values(
            "version_number",
            "is_current",
            "original_filename",
            "file_type",
            "file_size_bytes",
            "file_hash",
            "processing_status",
            "extraction_source",
            "created_at",
        )
    )
    apps = list(
        JobApplication.objects.select_related("organization", "job")
        .filter(candidate_profile__user=request.user)
        .order_by("-applied_at")
    )
    app_exports = []
    for app in apps:
        feedback = CandidateFeedback.objects.filter(application=app, is_published=True).first()
        offer = (
            OfferLetter.objects.filter(
                application=app,
                status__in=[
                    OfferLetter.Status.ISSUED,
                    OfferLetter.Status.ACCEPTED,
                    OfferLetter.Status.DECLINED,
                    OfferLetter.Status.EXPIRED,
                    OfferLetter.Status.WITHDRAWN,
                ],
                issued_at__isnull=False,
            )
            .order_by("-version_number")
            .first()
        )
        onboarding = OnboardingRecord.objects.filter(application=app).first()
        joining_docs = (
            [
                {
                    "title": jd.title,
                    "category": jd.category,
                    "original_filename": jd.original_filename,
                    "file_size_bytes": jd.file_size_bytes,
                    "file_hash": jd.file_hash,
                    "review_status": jd.review_status,
                    "version_number": jd.version_number,
                    "version_history": [
                        {
                            "version": item.get("version"),
                            "original_filename": item.get("original_filename", ""),
                            "file_hash": item.get("file_hash", ""),
                            "review_status": item.get("review_status", ""),
                            "uploaded_at": item.get("uploaded_at", ""),
                        }
                        for item in (jd.version_history or [])
                    ],
                }
                for jd in JoiningDocument.objects.filter(onboarding=onboarding)
            ]
            if onboarding
            else []
        )
        visible_events = list(
            CandidateTimelineEvent.objects.filter(
                application=app, is_candidate_visible=True
            )
            .order_by("-created_at")
            .values("event_type", "event_title", "event_description", "new_status", "created_at")
        )
        app_exports.append(
            {
                "organization": app.organization.name,
                "job_title": app.job.title,
                "status": app.status,
                "applied_at": app.applied_at.isoformat(),
                "matched_skills": app.matched_skills,
                "published_feedback": (
                    {
                        "outcome_label": feedback.outcome_label,
                        "strengths": feedback.strengths,
                        "areas_for_improvement": feedback.areas_for_improvement,
                        "outcome_explanation": feedback.outcome_explanation,
                        "actionable_suggestions": feedback.actionable_suggestions,
                        "published_at": feedback.published_at.isoformat() if feedback.published_at else None,
                    }
                    if feedback
                    else None
                ),
                "offer": (
                    {
                        "reference_number": offer.reference_number,
                        "job_title": offer.job_title,
                        "status": offer.status,
                        "compensation_amount": offer.compensation_amount,
                        "currency": offer.currency,
                        "joining_date": offer.joining_date.isoformat(),
                    }
                    if offer
                    else None
                ),
                "onboarding": (
                    {
                        "status": onboarding.status,
                        "joining_date": onboarding.joining_date.isoformat(),
                        "progress_percent": onboarding.progress_percent(),
                        "joining_documents": joining_docs,
                    }
                    if onboarding
                    else None
                ),
                "candidate_visible_timeline": visible_events,
            }
        )

    payload = {
        "exported_at": timezone.now().isoformat(),
        "account": {
            "email": request.user.email,
            "full_name": request.user.full_name,
            "phone": request.user.phone,
        },
        "personal_profile": {
            "location": personal_profile.location,
            "professional_summary": personal_profile.professional_summary,
            "technical_skills": personal_profile.technical_skills,
            "education": personal_profile.education,
            "experience": personal_profile.experience,
            "projects": personal_profile.projects,
            "github_url": personal_profile.github_url,
            "linkedin_url": personal_profile.linkedin_url,
            "portfolio_url": personal_profile.portfolio_url,
        },
        "personal_resumes": personal_resumes,
        "applications": app_exports,
    }
    response = JsonResponse(payload, json_dumps_params={"indent": 2, "default": str})
    response["Content-Disposition"] = 'attachment; filename="hirelens-candidate-data.json"'
    return response


@org_role_required(OrganizationMembership.Role.SENIOR_HR)
def hr_candidate_export(request, candidate_id):
    """Senior HR export of a single organization-scoped candidate dossier."""
    from onboarding.models import JoiningDocument, OfferLetter, OnboardingRecord

    org = request.active_org
    candidate = get_org_object_or_404(CandidateProfile, org, pk=candidate_id)
    payload = {
        "exported_at": timezone.now().isoformat(),
        "organization": org.name,
        "candidate": {
            "id": str(candidate.pk),
            "full_name": candidate.full_name,
            "email": candidate.email,
            "phone": candidate.phone,
            "location": candidate.location,
            "technical_skills": candidate.technical_skills,
            "experience": candidate.experience,
            "education": candidate.education,
            "github_url": candidate.github_url,
            "source": candidate.source,
        },
        "resumes": list(
            ResumeDocument.objects.filter(organization=org, candidate_profile=candidate)
            .order_by("-version_number")
            .values(
                "version_number",
                "is_current",
                "original_filename",
                "file_type",
                "file_size_bytes",
                "file_hash",
                "processing_status",
                "extraction_source",
                "created_at",
            )
        ),
        "applications": list(
            JobApplication.objects.filter(organization=org, candidate_profile=candidate)
            .order_by("-applied_at")
            .values("id", "job__title", "status", "skill_match_percent", "applied_at")
        ),
        "decisions": list(
            HiringDecision.objects.filter(organization=org, candidate_profile=candidate)
            .values("decision", "status", "decision_reason", "approved_at")
        ),
        "offers": list(
            OfferLetter.objects.filter(organization=org, candidate_profile=candidate)
            .values("reference_number", "job_title", "status", "version_number", "joining_date", "issued_at")
        ),
        "onboardings": list(
            OnboardingRecord.objects.filter(organization=org, candidate_profile=candidate)
            .values("status", "joining_date", "joining_confirmed_at", "completed_at")
        ),
        "joining_documents": [
            {
                "title": jd.title,
                "category": jd.category,
                "original_filename": jd.original_filename,
                "file_size_bytes": jd.file_size_bytes,
                "file_hash": jd.file_hash,
                "review_status": jd.review_status,
                "version_number": jd.version_number,
                "version_history": [
                    {
                        "version": item.get("version"),
                        "original_filename": item.get("original_filename", ""),
                        "file_hash": item.get("file_hash", ""),
                        "review_status": item.get("review_status", ""),
                        "uploaded_at": item.get("uploaded_at", ""),
                    }
                    for item in (jd.version_history or [])
                ],
            }
            for jd in JoiningDocument.objects.filter(organization=org, candidate_profile=candidate)
        ],
        "internal_notes": list(
            InternalNote.objects.filter(organization=org, candidate_profile=candidate)
            .order_by("-created_at")
            .values("author_name", "content", "created_at")
        ),
        "timeline": list(
            CandidateTimelineEvent.objects.filter(organization=org, candidate_profile=candidate)
            .order_by("-created_at")
            .values("event_type", "event_title", "event_description", "previous_status", "new_status", "responsible_user_name", "created_at")
        ),
    }
    response = JsonResponse(payload, json_dumps_params={"indent": 2, "default": str})
    response["Content-Disposition"] = f'attachment; filename="candidate-{candidate.pk}-export.json"'
    return response


@require_POST
@org_role_required(OrganizationMembership.Role.SENIOR_HR)
def hr_candidate_erase(request, candidate_id):
    """
    Authorized Senior HR erasure of an organization-scoped candidate record,
    removing protected files on disk and invoking CandidateTimelineEvent.authorized_erase()
    strictly within the active organization without disturbing other organizations.
    """
    from interviews.models import InterviewEvaluation, InterviewNote
    from onboarding.models import JoiningDocument, OfferLetter, OnboardingRecord

    org = request.active_org
    candidate = get_org_object_or_404(CandidateProfile, org, pk=candidate_id)
    expected_confirm = (candidate.email or f"ERASE {candidate.full_name}").strip().lower()
    supplied_confirm = (request.POST.get("confirm_erasure") or "").strip().lower()
    if supplied_confirm != expected_confirm:
        messages.error(
            request,
            f"Confirmation mismatch. Enter '{candidate.email or f'ERASE {candidate.full_name}'}' to confirm erasure.",
        )
        return redirect("recruitment:hr_candidate_detail", candidate_id=candidate.pk)

    candidate_name = candidate.full_name

    # Delete protected files (including GridFS buckets & document replacement history) before removing DB records
    for doc in JoiningDocument.objects.filter(organization=org, candidate_profile=candidate):
        storage = doc.file.storage if doc.file else None
        current_name = doc.file.name if doc.file else ""
        if doc.file:
            doc.file.delete(save=False)
        for hist in (doc.version_history or []):
            prev_name = hist.get("storage_name") or ""
            if prev_name and prev_name != current_name:
                target_storage = storage or doc._meta.get_field("file").storage
                target_storage.delete(prev_name)
        doc.delete()
    for offer in OfferLetter.objects.filter(organization=org, candidate_profile=candidate):
        if offer.pdf_file:
            offer.pdf_file.delete(save=False)
    for resume in ResumeDocument.objects.filter(organization=org, candidate_profile=candidate):
        if resume.file:
            resume.file.delete(save=False)
        resume.delete()

    # Materialize flat IDs so every MongoDB delete runs strictly on a single collection (no cross-collection join deletes)
    app_ids = list(
        JobApplication.objects.filter(organization=org, candidate_profile=candidate).values_list("pk", flat=True)
    )
    iv_ids = list(
        Interview.objects.filter(organization=org, candidate_profile=candidate).values_list("pk", flat=True)
    )

    # Delete org-scoped relational artifacts cleanly
    OnboardingRecord.objects.filter(organization=org, candidate_profile=candidate).delete()
    OfferLetter.objects.filter(organization=org, candidate_profile=candidate).delete()
    CandidateAppeal.objects.filter(organization=org, candidate_profile=candidate).delete()
    HiringDecision.objects.filter(organization=org, candidate_profile=candidate).delete()
    if app_ids:
        CandidateFeedback.objects.filter(organization=org, application_id__in=app_ids).delete()
        ClarificationThread.objects.filter(organization=org, application_id__in=app_ids).delete()
    if iv_ids:
        InterviewEvaluation.objects.filter(organization=org, interview_id__in=iv_ids).delete()
        InterviewNote.objects.filter(organization=org, interview_id__in=iv_ids).delete()
        InterviewAssignment.objects.filter(organization=org, interview_id__in=iv_ids).delete()
        Interview.objects.filter(organization=org, pk__in=iv_ids).delete()
    AIArtifact.objects.filter(organization=org, candidate_profile=candidate).delete()
    GitHubAnalysis.objects.filter(organization=org, candidate_profile=candidate).delete()
    TalentPoolEntry.objects.filter(organization=org, candidate_profile=candidate).delete()
    InternalNote.objects.filter(organization=org, candidate_profile=candidate).delete()
    JobApplication.objects.filter(organization=org, candidate_profile=candidate).delete()
    CandidateTimelineEvent.objects.filter(
        organization=org, candidate_profile=candidate
    ).authorized_erase()
    candidate.delete()

    messages.success(
        request,
        f"Authorized erasure completed for {candidate_name} inside {org.name} (protected files and records removed).",
    )
    return redirect("recruitment:hr_candidate_list")
