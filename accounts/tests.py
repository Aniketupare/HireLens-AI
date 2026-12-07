from datetime import timedelta

from django.core import mail
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import (
    Invitation,
    LoginAttempt,
    Organization,
    OrganizationMembership,
    User,
)


class AccountsAndMultiTenantTests(TestCase):
    """Integration tests for Phase 2 auth, RBAC, invitations, and tenant isolation."""

    def setUp(self):
        self.client = Client()
        self.password = "StrongPass!2026"

        self.super_admin = User.objects.create_superuser(
            email="super@hirelens.test",
            full_name="Platform Super Admin",
            password=self.password,
        )

        # Organization A
        self.org_a_owner = User.objects.create_user(
            email="senior_a@orga.test",
            full_name="Alice Senior HR",
            password=self.password,
        )
        self.org_a = Organization.objects.create(
            name="Alpha Corp",
            company_email="hr@orga.test",
            created_by=self.org_a_owner,
        )
        self.mem_a_senior = OrganizationMembership.objects.create(
            user=self.org_a_owner,
            organization=self.org_a,
            role=OrganizationMembership.Role.SENIOR_HR,
        )

        self.org_a_hr = User.objects.create_user(
            email="hr_a@orga.test",
            full_name="Bob HR",
            password=self.password,
        )
        self.mem_a_hr = OrganizationMembership.objects.create(
            user=self.org_a_hr,
            organization=self.org_a,
            role=OrganizationMembership.Role.HR,
        )

        self.org_a_interviewer = User.objects.create_user(
            email="int_a@orga.test",
            full_name="Carol Interviewer",
            password=self.password,
        )
        self.mem_a_int = OrganizationMembership.objects.create(
            user=self.org_a_interviewer,
            organization=self.org_a,
            role=OrganizationMembership.Role.INTERVIEWER,
        )

        # Organization B
        self.org_b_owner = User.objects.create_user(
            email="senior_b@orgb.test",
            full_name="Dave Senior HR",
            password=self.password,
        )
        self.org_b = Organization.objects.create(
            name="Beta Systems",
            company_email="hr@orgb.test",
            created_by=self.org_b_owner,
        )
        self.mem_b_senior = OrganizationMembership.objects.create(
            user=self.org_b_owner,
            organization=self.org_b,
            role=OrganizationMembership.Role.SENIOR_HR,
        )

        self.candidate = User.objects.create_user(
            email="candidate@example.test",
            full_name="Eve Candidate",
            password=self.password,
        )

    def _login(self, email, password=None):
        return self.client.post(
            reverse("accounts:login"),
            {"email": email, "password": password or self.password},
        )

    def test_candidate_registration_and_password_hashing(self):
        response = self.client.post(
            reverse("accounts:register_candidate"),
            {
                "full_name": "New Candidate",
                "email": "New.Candidate@Example.TEST",
                "phone": "555-0100",
                "password1": self.password,
                "password2": self.password,
                # Attempted role escalation fields must have zero effect
                "platform_role": User.PlatformRole.SUPER_ADMIN,
                "is_superuser": "on",
                "is_staff": "on",
            },
        )
        self.assertRedirects(response, reverse("core:candidate_dashboard"))
        user = User.objects.get(email="new.candidate@example.test")
        self.assertEqual(user.platform_role, User.PlatformRole.STANDARD)
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_super_admin)
        self.assertNotEqual(user.password, self.password)
        self.assertTrue(user.check_password(self.password))
        self.assertEqual(user.memberships.count(), 0)

    def test_duplicate_email_prevention_case_insensitive(self):
        response = self.client.post(
            reverse("accounts:register_candidate"),
            {
                "full_name": "Duplicate Candidate",
                "email": "CANDIDATE@EXAMPLE.TEST",
                "password1": self.password,
                "password2": self.password,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already exists")
        self.assertEqual(User.objects.filter(email="candidate@example.test").count(), 1)

    def test_organization_registration_creates_senior_hr_for_new_org_only(self):
        response = self.client.post(
            reverse("accounts:register_organization"),
            {
                "full_name": "Org Founder",
                "email": "founder@gamma.test",
                "password1": self.password,
                "password2": self.password,
                "organization_name": "Gamma Labs",
                "company_email": "hello@gamma.test",
                "industry": "Software",
            },
        )
        self.assertRedirects(response, reverse("core:hr_dashboard"))
        founder = User.objects.get(email="founder@gamma.test")
        org = Organization.objects.get(name="Gamma Labs")
        membership = OrganizationMembership.objects.get(user=founder, organization=org)
        self.assertEqual(membership.role, OrganizationMembership.Role.SENIOR_HR)
        self.assertFalse(founder.is_super_admin)
        self.assertEqual(founder.memberships.count(), 1)

    def test_login_logout_and_lockout_protection(self):
        # Successful login & POST logout
        res = self._login(self.candidate.email)
        self.assertRedirects(res, reverse("core:dashboard"), fetch_redirect_response=False)
        out = self.client.post(reverse("accounts:logout"))
        self.assertRedirects(out, reverse("accounts:login"))

        # Brute force protection after MAX_FAILURES
        for _ in range(LoginAttempt.MAX_FAILURES):
            fail_res = self.client.post(
                reverse("accounts:login"),
                {"email": self.candidate.email, "password": "WrongPassword123!"},
            )
        self.assertEqual(fail_res.status_code, 429)
        # Even with correct password while locked, login is blocked
        locked_res = self._login(self.candidate.email)
        self.assertEqual(locked_res.status_code, 429)

    def test_csrf_protection_enforced(self):
        csrf_client = Client(enforce_csrf_checks=True)
        res = csrf_client.post(
            reverse("accounts:login"),
            {"email": self.candidate.email, "password": self.password},
        )
        self.assertEqual(res.status_code, 403)

    def test_dashboard_redirection_by_role(self):
        cases = [
            (self.super_admin.email, reverse("accounts:super_admin_dashboard")),
            (self.org_a_owner.email, reverse("core:hr_dashboard")),
            (self.org_a_hr.email, reverse("core:hr_dashboard")),
            (self.org_a_interviewer.email, reverse("core:interviewer_dashboard")),
            (self.candidate.email, reverse("core:candidate_dashboard")),
        ]
        for email, expected_url in cases:
            self.client.logout()
            self._login(email)
            res = self.client.get(reverse("core:dashboard"))
            self.assertRedirects(res, expected_url)

    def test_senior_hr_vs_normal_hr_permissions(self):
        self._login(self.org_a_hr.email)
        # Normal HR can view HR dashboard
        self.assertEqual(self.client.get(reverse("core:hr_dashboard")).status_code, 200)
        # Normal HR cannot access Senior HR-only organization settings or team/invitations
        self.assertEqual(
            self.client.get(reverse("accounts:organization_settings")).status_code, 403
        )
        self.assertEqual(
            self.client.get(reverse("accounts:team_management")).status_code, 403
        )
        self.assertEqual(
            self.client.post(
                reverse("accounts:team_management"),
                {"email": "new@orga.test", "role": OrganizationMembership.Role.INTERVIEWER},
            ).status_code,
            403,
        )

    def test_interviewer_and_candidate_access_restrictions(self):
        self._login(self.org_a_interviewer.email)
        self.assertEqual(self.client.get(reverse("core:interviewer_dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("core:hr_dashboard")).status_code, 403)
        self.assertEqual(self.client.get(reverse("accounts:team_management")).status_code, 403)
        self.assertEqual(self.client.get(reverse("accounts:super_admin_dashboard")).status_code, 403)

        self.client.logout()
        self._login(self.candidate.email)
        self.assertEqual(self.client.get(reverse("core:candidate_dashboard")).status_code, 200)
        self.assertEqual(self.client.get(reverse("core:hr_dashboard")).status_code, 403)
        self.assertEqual(self.client.get(reverse("core:interviewer_dashboard")).status_code, 403)
        self.assertEqual(self.client.get(reverse("accounts:super_admin_dashboard")).status_code, 403)

    def test_profile_update_cannot_escalate_role(self):
        self._login(self.candidate.email)
        self.client.post(
            reverse("accounts:profile"),
            {
                "full_name": "Eve Updated",
                "phone": "555-9999",
                "timezone": "UTC",
                "platform_role": User.PlatformRole.SUPER_ADMIN,
                "is_superuser": "on",
            },
        )
        self.candidate.refresh_from_db()
        self.assertEqual(self.candidate.full_name, "Eve Updated")
        self.assertEqual(self.candidate.platform_role, User.PlatformRole.STANDARD)
        self.assertFalse(self.candidate.is_superuser)

    def test_duplicate_membership_prevented(self):
        with self.assertRaises(ValidationError):
            OrganizationMembership.objects.create(
                user=self.org_a_hr,
                organization=self.org_a,
                role=OrganizationMembership.Role.INTERVIEWER,
            )

    def test_invitation_accept_new_user_and_single_use(self):
        self._login(self.org_a_owner.email)
        res = self.client.post(
            reverse("accounts:team_management"),
            {"email": "invitee@orga.test", "role": OrganizationMembership.Role.HR},
        )
        self.assertEqual(res.status_code, 200)
        inv = Invitation.objects.get(organization=self.org_a, email="invitee@orga.test")
        self.client.logout()

        # New user accepts invitation
        accept_url = reverse("accounts:accept_invitation", args=[inv.token])
        accept_res = self.client.post(
            accept_url,
            {
                "full_name": "Invitee HR",
                "password1": self.password,
                "password2": self.password,
            },
        )
        self.assertRedirects(accept_res, reverse("core:dashboard"), fetch_redirect_response=False)
        invited_user = User.objects.get(email="invitee@orga.test")
        membership = OrganizationMembership.objects.get(user=invited_user, organization=self.org_a)
        self.assertEqual(membership.role, OrganizationMembership.Role.HR)

        # Reused invitation is rejected
        self.client.logout()
        reuse_res = self.client.get(accept_url)
        self.assertEqual(reuse_res.status_code, 400)
        self.assertContains(reuse_res, "already been used", status_code=400)

    def test_expired_and_revoked_invitations_rejected(self):
        expired_inv = Invitation.objects.create(
            organization=self.org_a,
            email="expired@orga.test",
            role=OrganizationMembership.Role.INTERVIEWER,
            invited_by=self.org_a_owner,
            expires_at=timezone.now() - timedelta(hours=1),
        )
        res = self.client.get(reverse("accounts:accept_invitation", args=[expired_inv.token]))
        self.assertEqual(res.status_code, 400)
        self.assertContains(res, "expired", status_code=400)

        revoked_inv = Invitation.objects.create(
            organization=self.org_a,
            email="revoked@orga.test",
            role=OrganizationMembership.Role.INTERVIEWER,
            invited_by=self.org_a_owner,
            status=Invitation.Status.REVOKED,
        )
        res2 = self.client.get(reverse("accounts:accept_invitation", args=[revoked_inv.token]))
        self.assertEqual(res2.status_code, 400)
        self.assertContains(res2, "revoked", status_code=400)

    def test_invitation_email_mismatch_blocked(self):
        inv = Invitation.objects.create(
            organization=self.org_a,
            email="target@orga.test",
            role=OrganizationMembership.Role.INTERVIEWER,
            invited_by=self.org_a_owner,
        )
        self._login(self.candidate.email)
        res = self.client.post(reverse("accounts:accept_invitation", args=[inv.token]))
        self.assertEqual(res.status_code, 403)
        self.assertFalse(
            OrganizationMembership.objects.filter(
                organization=self.org_a, user=self.candidate
            ).exists()
        )

    def test_cross_organization_access_prevented(self):
        org_b_inv = Invitation.objects.create(
            organization=self.org_b,
            email="someone@orgb.test",
            role=OrganizationMembership.Role.HR,
            invited_by=self.org_b_owner,
        )

        # Org A Senior HR cannot switch to Org B, revoke Org B's invite, or alter Org B's membership
        self._login(self.org_a_owner.email)
        switch_res = self.client.post(
            reverse("accounts:switch_organization"),
            {"organization_id": str(self.org_b.pk)},
        )
        self.assertEqual(switch_res.status_code, 403)

        revoke_res = self.client.post(
            reverse("accounts:revoke_invitation", args=[org_b_inv.pk])
        )
        self.assertEqual(revoke_res.status_code, 404)

        mem_res = self.client.post(
            reverse("accounts:update_membership", args=[self.mem_b_senior.pk]),
            {"action": "toggle_active"},
        )
        self.assertEqual(mem_res.status_code, 404)

    def test_organization_switching_for_multi_org_user(self):
        # Give org_a_hr an Interviewer membership in Org B
        OrganizationMembership.objects.create(
            user=self.org_a_hr,
            organization=self.org_b,
            role=OrganizationMembership.Role.INTERVIEWER,
        )
        self._login(self.org_a_hr.email)
        switch_res = self.client.post(
            reverse("accounts:switch_organization"),
            {"organization_id": str(self.org_b.pk)},
        )
        self.assertRedirects(switch_res, reverse("core:dashboard"), fetch_redirect_response=False)
        # Now active role in Org B is Interviewer: HR dashboard denied, Interviewer dashboard allowed
        self.assertEqual(self.client.get(reverse("core:hr_dashboard")).status_code, 403)
        self.assertEqual(self.client.get(reverse("core:interviewer_dashboard")).status_code, 200)

    def test_inactive_account_membership_and_organization_restrictions(self):
        # Deactivated membership denies HR access
        self.mem_a_hr.is_active = False
        self.mem_a_hr.save()
        self._login(self.org_a_hr.email)
        self.assertEqual(self.client.get(reverse("core:hr_dashboard")).status_code, 403)
        self.client.logout()

        # Deactivated organization denies Senior HR access
        self.org_a.is_active = False
        self.org_a.save()
        self._login(self.org_a_owner.email)
        self.assertEqual(self.client.get(reverse("core:hr_dashboard")).status_code, 403)
        self.client.logout()

        # Inactive user cannot sign in
        self.candidate.is_active = False
        self.candidate.save()
        login_res = self._login(self.candidate.email)
        self.assertEqual(login_res.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_super_admin_can_toggle_organization_status(self):
        self._login(self.super_admin.email)
        res = self.client.post(
            reverse("accounts:toggle_organization_status", args=[self.org_a.pk])
        )
        self.assertRedirects(res, reverse("accounts:super_admin_dashboard"))
        self.org_a.refresh_from_db()
        self.assertFalse(self.org_a.is_active)

    def test_password_reset_flow(self):
        res = self.client.post(
            reverse("accounts:password_reset"),
            {"email": self.candidate.email},
        )
        self.assertRedirects(res, reverse("accounts:password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        reset_path = [
            line.strip() for line in body.splitlines() if "/accounts/reset/" in line
        ][0]
        # Follow reset link (strips scheme+domain)
        path_only = "/" + reset_path.split("://", 1)[1].split("/", 1)[1]
        confirm_get = self.client.get(path_only, follow=True)
        self.assertEqual(confirm_get.status_code, 200)
        new_pw = "NewStrongPass!2026"
        confirm_post = self.client.post(
            confirm_get.request["PATH_INFO"],
            {"new_password1": new_pw, "new_password2": new_pw},
        )
        self.assertRedirects(confirm_post, reverse("accounts:password_reset_complete"))
        self.candidate.refresh_from_db()
        self.assertTrue(self.candidate.check_password(new_pw))
