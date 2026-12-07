from functools import wraps

from bson import ObjectId
from bson.errors import InvalidId
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404

from accounts.models import OrganizationMembership

ACTIVE_ORG_SESSION_KEY = "active_org_id"


def parse_object_id(value):
    """Safely parse a string or ObjectId into a BSON ObjectId, returning None if invalid."""
    if isinstance(value, ObjectId):
        return value
    if not value or not isinstance(value, str):
        return None
    try:
        return ObjectId(value.strip())
    except (InvalidId, TypeError, ValueError):
        return None


def get_user_active_memberships(user):
    """Return active OrganizationMemberships within active Organizations for a user."""
    if not user or not user.is_authenticated or not user.is_active:
        return OrganizationMembership.objects.none()
    return (
        OrganizationMembership.objects.select_related("organization")
        .filter(user=user, is_active=True, organization__is_active=True)
        .order_by("-joined_at")
    )


def resolve_active_membership(request):
    """
    Resolve and verify the user's active OrganizationMembership from session.

    Never trusts browser-supplied organization IDs without verifying an active
    membership in an active organization in the database.
    """
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated or not user.is_active:
        return None

    memberships = list(get_user_active_memberships(user))
    if not memberships:
        request.session.pop(ACTIVE_ORG_SESSION_KEY, None)
        return None

    session_org_id = request.session.get(ACTIVE_ORG_SESSION_KEY)
    parsed_org_id = parse_object_id(session_org_id)
    if parsed_org_id is not None:
        for membership in memberships:
            if membership.organization_id == parsed_org_id:
                return membership

    # Fall back to the user's most recent active membership.
    default_membership = memberships[0]
    request.session[ACTIVE_ORG_SESSION_KEY] = str(default_membership.organization_id)
    return default_membership


def set_active_organization(request, organization):
    """Switch active organization in session only after verifying active membership."""
    if not request.user.is_authenticated or not request.user.is_active:
        raise PermissionDenied("Authentication required.")
    membership = (
        OrganizationMembership.objects.select_related("organization")
        .filter(
            user=request.user,
            organization=organization,
            is_active=True,
            organization__is_active=True,
        )
        .first()
    )
    if membership is None:
        raise PermissionDenied("You do not have an active membership in this organization.")
    request.session[ACTIVE_ORG_SESSION_KEY] = str(organization.pk)
    request.active_membership = membership
    request.active_org = membership.organization
    return membership


def scope_to_organization(queryset, organization):
    """Filter a tenant-owned queryset strictly to the verified organization."""
    if organization is None:
        return queryset.none()
    return queryset.filter(organization=organization)


def get_org_object_or_404(model, organization, **lookup):
    """Retrieve a single record only if it belongs to the specified organization."""
    if organization is None:
        raise PermissionDenied("Active organization context is required.")
    return get_object_or_404(model, organization=organization, **lookup)


def super_admin_required(view_func):
    """Allow access only to active platform Super Admin users."""

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not request.user.is_active or not request.user.is_super_admin:
            raise PermissionDenied("Super Admin privileges are required.")
        return view_func(request, *args, **kwargs)

    return _wrapped


def org_role_required(*allowed_roles):
    """
    Allow access only to active users with an active OrganizationMembership
    in an active Organization matching one of allowed_roles.
    """

    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not request.user.is_active:
                raise PermissionDenied("Inactive account.")
            membership = resolve_active_membership(request)
            if membership is None or membership.role not in allowed_roles:
                raise PermissionDenied("You do not have permission to perform this action.")
            request.active_membership = membership
            request.active_org = membership.organization
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator


def candidate_access_required(view_func):
    """Allow access to authenticated active users for their own candidate workspace."""

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not request.user.is_active:
            raise PermissionDenied("Inactive account.")
        return view_func(request, *args, **kwargs)

    return _wrapped
