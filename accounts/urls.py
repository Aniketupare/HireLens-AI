from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import views
from .forms import (
    StyledPasswordChangeForm,
    StyledPasswordResetForm,
    StyledSetPasswordForm,
)

app_name = "accounts"

urlpatterns = [
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("register/candidate/", views.candidate_register_view, name="register_candidate"),
    path("register/organization/", views.organization_register_view, name="register_organization"),
    path("profile/", views.profile_view, name="profile"),
    path(
        "password-change/",
        auth_views.PasswordChangeView.as_view(
            template_name="accounts/password_change.html",
            form_class=StyledPasswordChangeForm,
            success_url=reverse_lazy("accounts:password_change_done"),
        ),
        name="password_change",
    ),
    path(
        "password-change/done/",
        auth_views.PasswordChangeDoneView.as_view(
            template_name="accounts/password_change_done.html"
        ),
        name="password_change_done",
    ),
    path(
        "password-reset/",
        auth_views.PasswordResetView.as_view(
            template_name="accounts/password_reset_form.html",
            email_template_name="accounts/password_reset_email.txt",
            subject_template_name="accounts/password_reset_subject.txt",
            form_class=StyledPasswordResetForm,
            success_url=reverse_lazy("accounts:password_reset_done"),
        ),
        name="password_reset",
    ),
    path(
        "password-reset/done/",
        auth_views.PasswordResetDoneView.as_view(
            template_name="accounts/password_reset_done.html"
        ),
        name="password_reset_done",
    ),
    path(
        "reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(
            template_name="accounts/password_reset_confirm.html",
            form_class=StyledSetPasswordForm,
            success_url=reverse_lazy("accounts:password_reset_complete"),
        ),
        name="password_reset_confirm",
    ),
    path(
        "reset/done/",
        auth_views.PasswordResetCompleteView.as_view(
            template_name="accounts/password_reset_complete.html"
        ),
        name="password_reset_complete",
    ),
    path("switch-organization/", views.switch_organization_view, name="switch_organization"),
    path("workspace/settings/", views.organization_settings_view, name="organization_settings"),
    path("workspace/team/", views.team_management_view, name="team_management"),
    path(
        "workspace/team/<object_id:membership_id>/update/",
        views.update_membership_view,
        name="update_membership",
    ),
    path(
        "workspace/invitations/<object_id:invitation_id>/revoke/",
        views.revoke_invitation_view,
        name="revoke_invitation",
    ),
    path("invitations/accept/<str:token>/", views.accept_invitation_view, name="accept_invitation"),
    path("platform/", views.super_admin_dashboard, name="super_admin_dashboard"),
    path(
        "platform/organizations/<object_id:org_id>/toggle/",
        views.toggle_organization_status_view,
        name="toggle_organization_status",
    ),
    path("platform/users/", views.super_admin_users_view, name="super_admin_users"),
    path(
        "platform/users/<object_id:user_id>/toggle/",
        views.toggle_user_status_view,
        name="toggle_user_status",
    ),
    path("org-logo/<path:file_name>", views.organization_logo_serve, name="org_logo_serve"),
]
