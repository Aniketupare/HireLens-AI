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
