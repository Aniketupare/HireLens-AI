from .permissions import get_user_active_memberships, resolve_active_membership


class ActiveOrganizationMiddleware:
    """Attach verified tenant workspace and active membership onto each request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user and user.is_authenticated and user.is_active:
            memberships = list(get_user_active_memberships(user))
            membership = resolve_active_membership(request)
            request.user_memberships = memberships
            request.active_membership = membership
            request.active_org = membership.organization if membership else None
        else:
            request.user_memberships = []
            request.active_membership = None
            request.active_org = None
        return self.get_response(request)
