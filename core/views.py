from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import redirect, render

from accounts.models import Invitation, OrganizationMembership
from core.permissions import (
    candidate_access_required,
    org_role_required,
    resolve_active_membership,
)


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
    """HR and Senior HR organization workspace dashboard (Phase 2 real metrics only)."""
    org = request.active_org
    membership = request.active_membership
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
            "member_count": member_count,
            "pending_invites_count": pending_invites_count,
        },
    )


@org_role_required(OrganizationMembership.Role.INTERVIEWER)
def interviewer_dashboard(request):
    """Interviewer workspace dashboard (Phase 2 real metrics only)."""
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
    """Candidate portal dashboard (Phase 2 real account summary only)."""
    return render(
        request,
        "dashboards/candidate_dashboard.html",
        {
            "profile_user": request.user,
        },
    )
