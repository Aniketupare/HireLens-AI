from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect, render

from accounts.models import Invitation, OrganizationMembership
from core.permissions import (
    candidate_access_required,
    org_role_required,
    resolve_active_membership,
    scope_to_organization,
)
from recruitment.models import (
    CandidateTimelineEvent,
    Job,
    JobApplication,
    ResumeDocument,
)
from recruitment.services import get_or_create_personal_profile


def home(request):
    """Public landing page or redirect authenticated users to their dashboard."""
    if request.user.is_authenticated and request.user.is_active:
        return redirect("core:dashboard")
    return render(request, "core/home.html")


def health_check(request):
    """Lightweight liveness endpoint for Render and monitoring."""
    return JsonResponse({"status": "ok", "service": "hirelens-ai"})


@login_required
def dashboard(request):
    """Redirect authenticated users to the appropriate role-specific dashboard."""
    if request.user.is_super_admin:
        return redirect("accounts:super_admin_dashboard")

    membership = resolve_active_membership(request)
    if membership is not None:
        if membership.role in {
            OrganizationMembership.Role.SENIOR_HR,
            OrganizationMembership.Role.HR,
        }:
            return redirect("core:hr_dashboard")
        if membership.role == OrganizationMembership.Role.INTERVIEWER:
            return redirect("core:interviewer_dashboard")

    return redirect("core:candidate_dashboard")


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_dashboard(request):
    """HR and Senior HR organization workspace dashboard using real MongoDB records."""
    org = request.active_org
    membership = request.active_membership

    active_jobs_count = scope_to_organization(Job.objects.all(), org).filter(
        status=Job.Status.PUBLISHED
    ).count()
    org_applications = scope_to_organization(JobApplication.objects.all(), org)
    total_applications_count = org_applications.count()
    under_review_count = org_applications.filter(
        status=JobApplication.Status.UNDER_REVIEW
    ).count()
    shortlisted_count = org_applications.filter(
        status=JobApplication.Status.SHORTLISTED
    ).count()

    recent_applications = (
        org_applications.select_related("job", "candidate_profile")
        .order_by("-applied_at")[:6]
    )
    recent_activity = (
        scope_to_organization(CandidateTimelineEvent.objects.all(), org)
        .select_related("candidate_profile")
        .order_by("-created_at")[:8]
    )

    member_count = OrganizationMembership.objects.filter(
        organization=org, is_active=True
    ).count()
    pending_invites_count = (
        Invitation.objects.filter(
            organization=org, status=Invitation.Status.PENDING
        ).count()
        if membership.is_senior_hr
        else None
    )
    return render(
        request,
        "dashboards/hr_dashboard.html",
        {
            "organization": org,
            "membership": membership,
            "active_jobs_count": active_jobs_count,
            "total_applications_count": total_applications_count,
            "under_review_count": under_review_count,
            "shortlisted_count": shortlisted_count,
            "recent_applications": recent_applications,
            "recent_activity": recent_activity,
            "member_count": member_count,
            "pending_invites_count": pending_invites_count,
        },
    )


@org_role_required(OrganizationMembership.Role.INTERVIEWER)
def interviewer_dashboard(request):
    """Interviewer workspace dashboard (empty state until Phase 5 interviews)."""
    return render(
        request,
        "dashboards/interviewer_dashboard.html",
        {
            "organization": request.active_org,
            "membership": request.active_membership,
        },
    )


@candidate_access_required
def candidate_dashboard(request):
    """Candidate portal dashboard showing real profile completion, applications, and resumes."""
    personal_profile = get_or_create_personal_profile(request.user)
    profile_completion = personal_profile.completion_percentage()

    current_resume = (
        ResumeDocument.objects.filter(
            personal_profile=personal_profile,
            organization__isnull=True,
            is_current=True,
        ).first()
    )
    my_applications = list(
        JobApplication.objects.select_related("job", "organization", "resume_document")
        .filter(candidate_profile__user=request.user)
        .order_by("-applied_at")[:6]
    )
    total_applications_count = JobApplication.objects.filter(
        candidate_profile__user=request.user
    ).count()

    recent_activity = (
        CandidateTimelineEvent.objects.select_related("organization", "application")
        .filter(candidate_profile__user=request.user, is_candidate_visible=True)
        .order_by("-created_at")[:8]
    )

    return render(
        request,
        "dashboards/candidate_dashboard.html",
        {
            "profile_user": request.user,
            "personal_profile": personal_profile,
            "profile_completion": profile_completion,
            "current_resume": current_resume,
            "my_applications": my_applications,
            "total_applications_count": total_applications_count,
            "recent_activity": recent_activity,
        },
    )
