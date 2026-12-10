from accounts.models import OrganizationMembership
from core.models import Notification


def workspace_context(request):
    """Expose verified user role and active tenant context to Django templates."""
    user = getattr(request, "user", None)
    membership = getattr(request, "active_membership", None)
    active_org = getattr(request, "active_org", None)
    user_memberships = getattr(request, "user_memberships", [])

    is_authenticated = bool(user and user.is_authenticated and user.is_active)
    is_super_admin = bool(is_authenticated and user.is_super_admin)
    role = membership.role if membership else None

    resolver = getattr(request, "resolver_match", None)
    cur = (getattr(resolver, "url_name", "") or "") if resolver else ""
    if any(k in cur for k in ("hr_job", "hr_applicant", "hr_candidate", "hr_bulk", "hr_github")):
        nav_group = "recruitment"
    elif "interview" in cur or "template_" in cur:
        nav_group = "interviews"
    elif "ai_" in cur or cur == "hr_recruitment_assistant":
        nav_group = "ai"
    elif any(k in cur for k in ("decision", "feedback", "talent_pool", "offer", "onboarding")):
        nav_group = "hiring"
    elif cur in {"team_management", "organization_settings"}:
        nav_group = "settings"
    elif cur in {"notifications_list", "profile", "password_change", "register_organization"}:
        nav_group = "account"
    else:
        nav_group = "overview"

    return {
        "active_org": active_org,
        "active_membership": membership,
        "user_memberships": user_memberships,
        "active_org_role": role,
        "is_super_admin": is_super_admin,
        "is_senior_hr": role == OrganizationMembership.Role.SENIOR_HR,
        "is_hr_staff": role in {OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR},
        "is_interviewer": role == OrganizationMembership.Role.INTERVIEWER,
        "is_candidate_view": is_authenticated and not is_super_admin and membership is None,
        "nav_group": nav_group,
    }


def notifications_context(request):
    """Expose unread in-app notification count for authenticated users."""
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated or not user.is_active:
        return {"unread_notifications_count": 0}
    return {
        "unread_notifications_count": Notification.objects.filter(
            recipient=user, is_read=False
        ).count()
    }
