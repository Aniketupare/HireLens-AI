import mimetypes
import re

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.files.storage import default_storage
from django.core.mail import send_mail
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from core.permissions import (
    ACTIVE_ORG_SESSION_KEY,
    get_org_object_or_404,
    org_role_required,
    parse_object_id,
    resolve_active_membership,
    set_active_organization,
    super_admin_required,
)

from .forms import (
    CandidateRegistrationForm,
    InvitationAcceptNewUserForm,
    InvitationCreateForm,
    OrganizationRegistrationForm,
    OrganizationSettingsForm,
    ProfileUpdateForm,
)
from .forms import LoginForm
from .models import (
    Invitation,
    LoginAttempt,
    Organization,
    OrganizationMembership,
    User,
    UserManager,
)


def _get_client_ip(request) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


def login_view(request):
    if request.user.is_authenticated and request.user.is_active:
        return redirect("core:dashboard")

    next_url = request.GET.get("next") or request.POST.get("next") or ""
    form = LoginForm(request.POST or None)

    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"]
        password = form.cleaned_data["password"]
        identifier = LoginAttempt.build_identifier(email, _get_client_ip(request))
        attempt, _ = LoginAttempt.objects.get_or_create(identifier=identifier)

        if attempt.is_locked():
            form.add_error(
                None,
                "Too many failed login attempts. Please wait 15 minutes before trying again.",
            )
            return render(
                request,
                "accounts/login.html",
                {"form": form, "next": next_url},
                status=429,
            )

        user = authenticate(request, username=email, password=password)
        if user is not None and user.is_active:
            attempt.reset()
            login(request, user)
            resolve_active_membership(request)
            if next_url and url_has_allowed_host_and_scheme(
                next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
            ):
                return redirect(next_url)
            return redirect("core:dashboard")

        attempt.register_failure()
        if attempt.is_locked():
            form.add_error(
                None,
                "Too many failed login attempts. Please wait 15 minutes before trying again.",
            )
            return render(
                request,
                "accounts/login.html",
                {"form": form, "next": next_url},
                status=429,
            )
        form.add_error(None, "Invalid email or password, or your account is inactive.")

    return render(request, "accounts/login.html", {"form": form, "next": next_url})


@require_POST
@login_required
def logout_view(request):
    logout(request)
    messages.info(request, "You have been signed out.")
    return redirect("accounts:login")


def candidate_register_view(request):
    if request.user.is_authenticated and request.user.is_active:
        return redirect("core:dashboard")

    form = CandidateRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = User.objects.create_user(
            email=form.cleaned_data["email"],
            full_name=form.cleaned_data["full_name"],
            password=form.cleaned_data["password1"],
            phone=form.cleaned_data.get("phone", "").strip(),
        )
        login(request, user)
        messages.success(request, "Candidate account created.")
        return redirect("core:candidate_dashboard")

    return render(request, "accounts/register_candidate.html", {"form": form})


def organization_register_view(request):
    if request.user.is_authenticated and request.user.is_super_admin:
        messages.info(request, "Super Admin accounts manage organizations from the Platform Admin console.")
        return redirect("accounts:super_admin_dashboard")

    existing_user = request.user if (request.user.is_authenticated and request.user.is_active) else None
    form = OrganizationRegistrationForm(
        request.POST or None,
        request.FILES or None,
        user=existing_user,
    )
    if request.method == "POST" and form.is_valid():
        if existing_user is None:
            owner = User.objects.create_user(
                email=form.cleaned_data["email"],
                full_name=form.cleaned_data["full_name"],
                password=form.cleaned_data["password1"],
            )
        else:
            owner = existing_user

        org = Organization.objects.create(
            name=form.cleaned_data["organization_name"],
            company_email=form.cleaned_data["company_email"],
            website=form.cleaned_data.get("website", ""),
            industry=form.cleaned_data.get("industry", "").strip(),
            description=form.cleaned_data.get("description", "").strip(),
            logo=form.cleaned_data.get("logo"),
            created_by=owner,
        )
        OrganizationMembership.objects.create(
            user=owner,
            organization=org,
            role=OrganizationMembership.Role.SENIOR_HR,
            title="Organization Admin",
        )
        if existing_user is None:
            login(request, owner)
        set_active_organization(request, org)
        messages.success(
            request,
            f"Organization '{org.name}' has been created. You are signed in as Senior HR / Organization Admin.",
        )
        return redirect("core:hr_dashboard")

    return render(
        request,
        "accounts/register_organization.html",
        {"form": form, "existing_user": existing_user},
    )


@login_required
def profile_view(request):
    form = ProfileUpdateForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Your profile has been updated.")
        return redirect("accounts:profile")
    return render(request, "accounts/profile.html", {"form": form})


@require_POST
@login_required
def switch_organization_view(request):
    raw_org_id = request.POST.get("organization_id", "")
    parsed_id = parse_object_id(raw_org_id)
    if parsed_id is None:
        return HttpResponseBadRequest("Invalid organization identifier.")
    org = get_object_or_404(Organization, pk=parsed_id, is_active=True)
    set_active_organization(request, org)
    messages.success(request, f"Switched active workspace to {org.name}.")
    return redirect("core:dashboard")


@org_role_required(OrganizationMembership.Role.SENIOR_HR)
def organization_settings_view(request):
    org = request.active_org
    form = OrganizationSettingsForm(
        request.POST or None,
        request.FILES or None,
        instance=org,
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Organization settings updated.")
        return redirect("accounts:organization_settings")
    return render(
        request,
        "accounts/organization_settings.html",
        {"form": form, "organization": org},
    )


@org_role_required(OrganizationMembership.Role.SENIOR_HR)
def team_management_view(request):
    org = request.active_org
    invite_form = InvitationCreateForm(request.POST or None, organization=org)
    created_invite_url = None

    if request.method == "POST" and invite_form.is_valid():
        invitation = Invitation.objects.create(
            organization=org,
            email=invite_form.cleaned_data["email"],
            role=invite_form.cleaned_data["role"],
            invited_by=request.user,
        )
        accept_path = reverse("accounts:accept_invitation", args=[invitation.token])
        created_invite_url = request.build_absolute_uri(accept_path)
        send_mail(
            subject=f"Invitation to join {org.name} on HireLens AI",
            message=(
                f"You have been invited to join {org.name} as "
                f"{invitation.get_role_display()}.\n\n"
                f"Accept your invitation using this single-use link:\n{created_invite_url}\n\n"
                f"This invitation expires on {invitation.expires_at:%Y-%m-%d %H:%M UTC}."
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[invitation.email],
            fail_silently=True,
        )
        messages.success(
            request,
            f"Invitation created for {invitation.email}. You can copy the invitation link below.",
        )
        invite_form = InvitationCreateForm(organization=org)

    memberships = (
        OrganizationMembership.objects.select_related("user")
        .filter(organization=org)
        .order_by("-is_active", "-joined_at")
    )
    invitations = list(Invitation.objects.filter(organization=org).order_by("-created_at"))
    for inv in invitations:
        inv.accept_url = request.build_absolute_uri(
            reverse("accounts:accept_invitation", args=[inv.token])
        )
        if inv.status == Invitation.Status.PENDING and inv.is_expired:
            inv.status = Invitation.Status.EXPIRED
            inv.save(update_fields=["status"])

    return render(
        request,
        "accounts/team_management.html",
        {
            "organization": org,
            "invite_form": invite_form,
            "memberships": memberships,
            "invitations": invitations,
            "created_invite_url": created_invite_url,
            "role_choices": OrganizationMembership.Role.choices,
        },
    )


@require_POST
@org_role_required(OrganizationMembership.Role.SENIOR_HR)
def update_membership_view(request, membership_id):
    org = request.active_org
    target = get_org_object_or_404(OrganizationMembership, org, pk=membership_id)
    action = request.POST.get("action", "")

    active_senior_hr_count = OrganizationMembership.objects.filter(
        organization=org,
        role=OrganizationMembership.Role.SENIOR_HR,
        is_active=True,
    ).count()

    if action == "toggle_active":
        if target.is_active and target.is_senior_hr and active_senior_hr_count <= 1:
            messages.error(request, "At least one active Senior HR admin must remain in the organization.")
            return redirect("accounts:team_management")
        target.is_active = not target.is_active
        target.save(update_fields=["is_active"])
        state_label = "activated" if target.is_active else "deactivated"
        messages.success(request, f"Membership for {target.user.email} has been {state_label}.")
    elif action == "change_role":
        new_role = request.POST.get("role", "")
        if new_role not in OrganizationMembership.Role.values:
            return HttpResponseBadRequest("Invalid role selection.")
        if (
            target.is_senior_hr
            and new_role != OrganizationMembership.Role.SENIOR_HR
            and target.is_active
            and active_senior_hr_count <= 1
        ):
            messages.error(request, "Cannot demote the last active Senior HR admin.")
            return redirect("accounts:team_management")
        target.role = new_role
        target.save(update_fields=["role"])
        messages.success(request, f"Updated role for {target.user.email} to {target.get_role_display()}.")
    else:
        return HttpResponseBadRequest("Unsupported membership action.")

    return redirect("accounts:team_management")


@require_POST
@org_role_required(OrganizationMembership.Role.SENIOR_HR)
def revoke_invitation_view(request, invitation_id):
    org = request.active_org
    invitation = get_org_object_or_404(Invitation, org, pk=invitation_id)
    if invitation.status != Invitation.Status.PENDING:
        messages.warning(request, "Only pending invitations can be revoked.")
        return redirect("accounts:team_management")
    invitation.status = Invitation.Status.REVOKED
    invitation.save(update_fields=["status"])
    messages.success(request, f"Invitation for {invitation.email} has been revoked.")
    return redirect("accounts:team_management")


def accept_invitation_view(request, token):
    invitation = get_object_or_404(
        Invitation.objects.select_related("organization"),
        token=token,
    )
    if invitation.status == Invitation.Status.PENDING and invitation.is_expired:
        invitation.status = Invitation.Status.EXPIRED
        invitation.save(update_fields=["status"])

    usable, error_message = invitation.is_usable()
    if not usable:
        return render(
            request,
            "accounts/accept_invitation.html",
            {
                "invitation": invitation,
                "invalid_reason": error_message,
            },
            status=400,
        )

    existing_account = User.objects.filter(
        email=UserManager.normalize_email(invitation.email)
    ).first()

    if request.user.is_authenticated:
        if request.user.email != invitation.email:
            return render(
                request,
                "accounts/accept_invitation.html",
                {
                    "invitation": invitation,
                    "email_mismatch": True,
                },
                status=403,
            )
        if OrganizationMembership.objects.filter(
            organization=invitation.organization, user=request.user
        ).exists():
            return render(
                request,
                "accounts/accept_invitation.html",
                {
                    "invitation": invitation,
                    "invalid_reason": "You already have a membership in this organization.",
                },
                status=400,
            )

        if request.method == "POST":
            OrganizationMembership.objects.create(
                user=request.user,
                organization=invitation.organization,
                role=invitation.role,
            )
            invitation.status = Invitation.Status.ACCEPTED
            invitation.accepted_by = request.user
            invitation.accepted_at = timezone.now()
            invitation.save(update_fields=["status", "accepted_by", "accepted_at"])
            set_active_organization(request, invitation.organization)
            messages.success(
                request,
                f"You have joined {invitation.organization.name} as {invitation.get_role_display()}.",
            )
            return redirect("core:dashboard")

        return render(
            request,
            "accounts/accept_invitation.html",
            {"invitation": invitation, "confirm_existing_user": True},
        )

    # Unauthenticated visitor
    if existing_account is not None:
        return render(
            request,
            "accounts/accept_invitation.html",
            {
                "invitation": invitation,
                "require_login": True,
            },
        )

    form = InvitationAcceptNewUserForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = User.objects.create_user(
            email=invitation.email,
            full_name=form.cleaned_data["full_name"],
            password=form.cleaned_data["password1"],
        )
        OrganizationMembership.objects.create(
            user=user,
            organization=invitation.organization,
            role=invitation.role,
        )
        invitation.status = Invitation.Status.ACCEPTED
        invitation.accepted_by = user
        invitation.accepted_at = timezone.now()
        invitation.save(update_fields=["status", "accepted_by", "accepted_at"])
        login(request, user)
        request.session[ACTIVE_ORG_SESSION_KEY] = str(invitation.organization.pk)
        messages.success(
            request,
            f"Account created and joined {invitation.organization.name} as {invitation.get_role_display()}.",
        )
        return redirect("core:dashboard")

    return render(
        request,
        "accounts/accept_invitation.html",
        {"invitation": invitation, "form": form},
    )


@super_admin_required
def super_admin_dashboard(request):
    orgs = Organization.objects.select_related("created_by").annotate(
        job_count=Count("jobs", distinct=True),
        application_count=Count("applications", distinct=True),
    ).order_by("-created_at")
    query = request.GET.get("q", "").strip()
    if query:
        orgs = orgs.filter(
            Q(name__icontains=query) | Q(slug__icontains=query) | Q(company_email__icontains=query)
        )
    total_orgs = Organization.objects.count()
    active_orgs = Organization.objects.filter(is_active=True).count()
    total_users = User.objects.count()
    active_users = User.objects.filter(is_active=True).count()

    from onboarding.models import OfferLetter
    from recruitment.models import Job, JobApplication

    total_jobs = Job.objects.count()
    published_jobs = Job.objects.filter(status=Job.Status.PUBLISHED).count()
    total_applications = JobApplication.objects.count()
    total_offers_issued = OfferLetter.objects.filter(
        status__in=[
            OfferLetter.Status.ISSUED,
            OfferLetter.Status.ACCEPTED,
            OfferLetter.Status.DECLINED,
        ]
    ).count()
    total_hired = JobApplication.objects.filter(status=JobApplication.Status.HIRED).count()

    return render(
        request,
        "dashboards/super_admin_dashboard.html",
        {
            "organizations": orgs,
            "query": query,
            "total_orgs": total_orgs,
            "active_orgs": active_orgs,
            "total_users": total_users,
            "active_users": active_users,
            "total_jobs": total_jobs,
            "published_jobs": published_jobs,
            "total_applications": total_applications,
            "total_offers_issued": total_offers_issued,
            "total_hired": total_hired,
        },
    )


@require_POST
@super_admin_required
def toggle_organization_status_view(request, org_id):
    org = get_object_or_404(Organization, pk=org_id)
    org.is_active = not org.is_active
    org.save(update_fields=["is_active", "updated_at"])
    state_label = "activated" if org.is_active else "deactivated"
    messages.success(request, f"Organization '{org.name}' has been {state_label}.")
    return redirect("accounts:super_admin_dashboard")


@super_admin_required
def super_admin_users_view(request):
    users = User.objects.order_by("-created_at")
    query = request.GET.get("q", "").strip()
    if query:
        users = users.filter(Q(full_name__icontains=query) | Q(email__icontains=query))
    return render(
        request,
        "accounts/platform_users.html",
        {"platform_users": users, "query": query},
    )


@require_POST
@super_admin_required
def toggle_user_status_view(request, user_id):
    target_user = get_object_or_404(User, pk=user_id)
    if target_user.pk == request.user.pk:
        messages.error(request, "You cannot deactivate your own Super Admin account.")
        return redirect("accounts:super_admin_users")
    target_user.is_active = not target_user.is_active
    target_user.save(update_fields=["is_active", "updated_at"])
    state_label = "activated" if target_user.is_active else "deactivated"
    messages.success(request, f"User {target_user.email} has been {state_label}.")
    return redirect("accounts:super_admin_users")


_SAFE_ORG_LOGO_RE = re.compile(r"^org_logos/[A-Za-z0-9._-]+$")


def organization_logo_serve(request, file_name):
    """Serve non-private active organization logo images from default storage (GridFS or local)."""
    cleaned = (file_name or "").replace("\\", "/").lstrip("/")
    if not _SAFE_ORG_LOGO_RE.match(cleaned) or ".." in cleaned:
        raise Http404("Logo not found.")
    if not Organization.objects.filter(logo=cleaned, is_active=True).exists():
        raise Http404("Logo not found.")
    if not default_storage.exists(cleaned):
        raise Http404("Logo not found.")
    content_type, _ = mimetypes.guess_type(cleaned)
    if not (content_type or "").startswith("image/"):
        raise Http404("Unsupported logo media type.")
    response = FileResponse(default_storage.open(cleaned, "rb"), content_type=content_type)
    response["X-Content-Type-Options"] = "nosniff"
    return response
