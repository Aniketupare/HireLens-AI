from datetime import datetime, time

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import Invitation, OrganizationMembership
from core.models import Notification
from core.permissions import (
    candidate_access_required,
    org_role_required,
    resolve_active_membership,
    scope_to_organization,
)
from interviews.models import Interview, InterviewAssignment, InterviewEvaluation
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

    upcoming_interviews = list(
        scope_to_organization(
            Interview.objects.select_related("application__job", "candidate_profile"),
            org,
        )
        .filter(status__in=Interview.ACTIVE_STATUSES)
        .order_by("scheduled_start")[:6]
    )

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
            "upcoming_interviews": upcoming_interviews,
            "recent_applications": recent_applications,
            "recent_activity": recent_activity,
            "member_count": member_count,
            "pending_invites_count": pending_invites_count,
        },
    )


@org_role_required(OrganizationMembership.Role.INTERVIEWER)
def interviewer_dashboard(request):
    """Interviewer workspace dashboard strictly scoped to assigned interviews."""
    org = request.active_org
    now = timezone.now()
    today_start = timezone.make_aware(datetime.combine(timezone.localdate(), time.min))
    today_end = timezone.make_aware(datetime.combine(timezone.localdate(), time.max))

    assignments = list(
        InterviewAssignment.objects.select_related(
            "interview__application__job", "interview__candidate_profile"
        )
        .filter(organization=org, interviewer=request.user)
        .order_by("interview__scheduled_start")
    )
    submitted_interview_ids = set(
        InterviewEvaluation.objects.filter(
            organization=org, interviewer=request.user
        ).values_list("interview_id", flat=True)
    )

    todays_interviews = []
    upcoming_interviews = []
    completed_interviews = []
    pending_evaluations = []

    for assign in assignments:
        iv = assign.interview
        iv.can_join = iv.is_within_join_window(now=now)
        iv.has_submitted_eval = iv.pk in submitted_interview_ids
        if iv.status in Interview.ACTIVE_STATUSES:
            if today_start <= iv.scheduled_start <= today_end:
                todays_interviews.append(iv)
            upcoming_interviews.append(iv)
        elif iv.status == Interview.Status.COMPLETED:
            completed_interviews.append(iv)
            if not iv.has_submitted_eval:
                pending_evaluations.append(iv)

    return render(
        request,
        "dashboards/interviewer_dashboard.html",
        {
            "organization": org,
            "membership": request.active_membership,
            "todays_interviews": todays_interviews,
            "upcoming_interviews": upcoming_interviews,
            "completed_interviews": completed_interviews,
            "pending_evaluations": pending_evaluations,
        },
    )


@candidate_access_required
def candidate_dashboard(request):
    """Candidate portal dashboard showing profile completion, applications, and interviews."""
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

    now = timezone.now()
    my_interviews = list(
        Interview.objects.select_related("organization", "application__job")
        .filter(candidate_profile__user=request.user)
        .order_by("scheduled_start")
    )
    for iv in my_interviews:
        iv.can_join = iv.is_within_join_window(now=now)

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
            "my_interviews": my_interviews,
            "recent_activity": recent_activity,
        },
    )


@login_required
def notifications_list(request):
    notifications = Notification.objects.filter(recipient=request.user).order_by("-created_at")[:50]
    return render(
        request,
        "core/notifications.html",
        {"notifications": notifications},
    )


@require_POST
@login_required
def mark_notification_read(request, notification_id):
    notif = get_object_or_404(Notification, pk=notification_id, recipient=request.user)
    if not notif.is_read:
        notif.is_read = True
        notif.save(update_fields=["is_read"])
    if notif.action_url:
        return redirect(notif.action_url)
    return redirect("core:notifications_list")


@require_POST
@login_required
def mark_all_notifications_read(request):
    Notification.objects.filter(recipient=request.user, is_read=False).update(is_read=True)
    return redirect("core:notifications_list")
