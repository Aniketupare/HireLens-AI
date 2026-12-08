from datetime import timedelta
from decimal import Decimal
import json
import os
import subprocess
import sys
import tempfile
from unittest.mock import MagicMock

from django.contrib import admin
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Organization, OrganizationMembership, User
from core.models import Notification
from github_analyzer.services import GitHubAPIError, GitHubClient
from interviews.decision_services import review_candidate_appeal, save_hiring_decision
from interviews.models import CandidateAppeal, HiringDecision, InterviewEvaluation
from onboarding.models import JoiningDocument, OfferLetter, OnboardingRecord
from onboarding.services import (
    approve_offer,
    confirm_candidate_joining,
    initiate_onboarding,
    issue_offer,
    respond_to_offer,
    review_joining_document,
    save_offer_draft,
    upload_joining_document_file,
)
from recruitment.models import (
    CandidatePersonalProfile,
    CandidateProfile,
    CandidateTimelineEvent,
    InternalNote,
    Job,
    JobApplication,
    ResumeDocument,
    TalentPoolEntry,
)
from recruitment.tests import make_pdf_bytes


class PhaseEightTalentPoolOfferOnboardingTests(TestCase):
    """Comprehensive tests for Phase 8 Talent Pool, Digital Offer Letters, Onboarding, RBAC, and Dashboards."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._temp_dir = tempfile.TemporaryDirectory()
        cls._override = override_settings(
            PROTECTED_UPLOADS_ROOT=cls._temp_dir.name + "/protected",
            MEDIA_ROOT=cls._temp_dir.name + "/media",
        )
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        cls._temp_dir.cleanup()
        super().tearDownClass()

    def setUp(self):
        self.client = Client()
        self.password = "Phase8Pass!2026"

        self.super_admin = User.objects.create_superuser(
            email="super@hirelens.test", full_name="Super Admin", password=self.password
        )

        # Organization A
        self.senior_a = User.objects.create_user(
            email="senior_a@orga.test", full_name="Maya Lin (Senior HR)", password=self.password
        )
        self.hr_a = User.objects.create_user(
            email="hr_a@orga.test", full_name="Liam Brooks (HR)", password=self.password
        )
        self.int_a = User.objects.create_user(
            email="int_a@orga.test", full_name="Noah Patel (Interviewer)", password=self.password
        )
        self.org_a = Organization.objects.create(
            name="Northstar Engineering", company_email="talent@northstar.test", created_by=self.senior_a
        )
        OrganizationMembership.objects.create(
            user=self.senior_a, organization=self.org_a, role=OrganizationMembership.Role.SENIOR_HR
        )
        OrganizationMembership.objects.create(
            user=self.hr_a, organization=self.org_a, role=OrganizationMembership.Role.HR
        )
        OrganizationMembership.objects.create(
            user=self.int_a, organization=self.org_a, role=OrganizationMembership.Role.INTERVIEWER
        )

        # Organization B
        self.senior_b = User.objects.create_user(
            email="senior_b@orgb.test", full_name="Priya Nair (Senior HR)", password=self.password
        )
        self.org_b = Organization.objects.create(
            name="Verdant HealthTech", company_email="talent@verdant.test", created_by=self.senior_b
        )
        OrganizationMembership.objects.create(
            user=self.senior_b, organization=self.org_b, role=OrganizationMembership.Role.SENIOR_HR
        )

        # Candidates
        self.cand1 = User.objects.create_user(
            email="alex@cand.test", full_name="Alex Rivera", password=self.password
        )
        self.cand2 = User.objects.create_user(
            email="jordan@cand.test", full_name="Jordan Kim", password=self.password
        )

        self.job_a = Job.objects.create(
            organization=self.org_a,
            title="Senior Python Engineer",
            department="Platform",
            employment_type=Job.EmploymentType.FULL_TIME,
            work_mode=Job.WorkMode.HYBRID,
            location="Austin, TX",
            description="Build backend Django and MongoDB services.",
            required_skills=["Python", "Django", "MongoDB"],
            min_experience_years=3,
            status=Job.Status.PUBLISHED,
            created_by=self.senior_a,
        )
        self.job_a2 = Job.objects.create(
            organization=self.org_a,
            title="Staff Reliability Engineer",
            department="Infrastructure",
            employment_type=Job.EmploymentType.FULL_TIME,
            work_mode=Job.WorkMode.REMOTE,
            location="Remote",
            description="Lead observability and deployment systems.",
            required_skills=["Python", "Linux"],
            min_experience_years=4,
            status=Job.Status.PUBLISHED,
            created_by=self.senior_a,
        )
        self.job_b = Job.objects.create(
            organization=self.org_b,
            title="Clinical Backend Engineer",
            department="Engineering",
            employment_type=Job.EmploymentType.FULL_TIME,
            work_mode=Job.WorkMode.REMOTE,
            location="Remote",
            description="Health data APIs.",
            required_skills=["Python"],
            min_experience_years=2,
            status=Job.Status.PUBLISHED,
            created_by=self.senior_b,
        )

        self.cp1 = CandidateProfile.objects.create(
            organization=self.org_a,
            user=self.cand1,
            full_name="Alex Rivera",
            email="alex@cand.test",
            technical_skills=["Python", "Django", "MongoDB", "Docker"],
            experience=["Engineer (2021-2025)", "Developer (2019-2021)"],
            source=CandidateProfile.Source.CANDIDATE_PORTAL,
        )
        self.cp2 = CandidateProfile.objects.create(
            organization=self.org_a,
            user=self.cand2,
            full_name="Jordan Kim",
            email="jordan@cand.test",
            technical_skills=["JavaScript", "React"],
            experience=["Frontend Dev (2023-2025)"],
            source=CandidateProfile.Source.CANDIDATE_PORTAL,
        )
        self.cp_b = CandidateProfile.objects.create(
            organization=self.org_b,
            user=self.cand1,
            full_name="Alex Rivera",
            email="alex@cand.test",
            technical_skills=["Python"],
            source=CandidateProfile.Source.CANDIDATE_PORTAL,
        )

        self.app1 = JobApplication.objects.create(
            organization=self.org_a,
            job=self.job_a,
            candidate_profile=self.cp1,
            status=JobApplication.Status.SHORTLISTED,
            is_shortlisted=True,
        )
        self.app2 = JobApplication.objects.create(
            organization=self.org_a,
            job=self.job_a,
            candidate_profile=self.cp2,
            status=JobApplication.Status.UNDER_REVIEW,
        )
        self.app_b = JobApplication.objects.create(
            organization=self.org_b,
            job=self.job_b,
            candidate_profile=self.cp_b,
            status=JobApplication.Status.SHORTLISTED,
        )

    def _approve_selected_decision(self, application):
        return save_hiring_decision(
            application=application,
            actor=self.senior_a,
            actor_role=OrganizationMembership.Role.SENIOR_HR,
            decision=HiringDecision.Decision.SELECTED,
            decision_reason="Consistent architectural strength and backend depth.",
            action="approve",
        )

    def _login(self, email):
        ok = self.client.login(email=email, password=self.password)
        self.assertTrue(ok)

    # 1. Talent Pool management, filtering, duplicate prevention & tenant isolation
    def test_talent_pool_add_filter_duplicate_archive_and_isolation(self):
        self._login(self.hr_a.email)
        cand_detail_url = reverse("recruitment:hr_candidate_detail", args=[self.cp1.pk])
        add_url = reverse("recruitment:hr_talent_pool_add", args=[self.cp1.pk])

        # Determine form field names rendered on hr_candidate_detail
        detail_resp = self.client.get(cand_detail_url)
        self.assertEqual(detail_resp.status_code, 200)
        tp_form = detail_resp.context["talent_pool_form"]
        post_data = {"reason": "Excellent Django architecture experience."}
        if "skill_tags_text" in tp_form.fields:
            post_data["skill_tags_text"] = "Python, Django, MongoDB"
        elif "skill_tags_input" in tp_form.fields:
            post_data["skill_tags_input"] = "Python, Django, MongoDB"
        elif "skill_tags" in tp_form.fields:
            post_data["skill_tags"] = "Python, Django, MongoDB"
        if "internal_notes" in tp_form.fields:
            post_data["internal_notes"] = "Strong fit for Q3 Platform hiring."

        apps_before = JobApplication.objects.filter(candidate_profile=self.cp1).count()
        resp = self.client.post(add_url, post_data, follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(TalentPoolEntry.objects.filter(organization=self.org_a, status=TalentPoolEntry.Status.ACTIVE).count(), 1)
        # Never auto-creates new job application
        self.assertEqual(JobApplication.objects.filter(candidate_profile=self.cp1).count(), apps_before)

        entry = TalentPoolEntry.objects.get(organization=self.org_a, candidate_profile=self.cp1)
        # Duplicate active entry blocked cleanly via clean() and view
        dup = TalentPoolEntry(
            organization=self.org_a,
            candidate_profile=self.cp1,
            reason="Duplicate attempt",
            added_by=self.hr_a,
        )
        with self.assertRaises(ValidationError):
            dup.full_clean()

        # Search and filter on Talent Pool list
        list_url = reverse("recruitment:hr_talent_pool_list")
        resp_match = self.client.get(list_url, {"skill": "Django", "role": "Python", "min_exp": "1", "status": "active"})
        self.assertContains(resp_match, "Alex Rivera")
        resp_miss = self.client.get(list_url, {"skill": "Rust"})
        self.assertNotContains(resp_miss, "Alex Rivera")

        # Cross-org isolation: Org B HR gets 404 on Org A candidate/entry
        self._login(self.senior_b.email)
        self.assertEqual(self.client.post(reverse("recruitment:hr_talent_pool_add", args=[self.cp1.pk]), post_data).status_code, 404)
        self.assertEqual(self.client.post(reverse("recruitment:hr_talent_pool_archive", args=[entry.pk])).status_code, 404)

        # Interviewer cannot mutate talent pool
        self._login(self.int_a.email)
        self.assertEqual(self.client.get(list_url).status_code, 403)

        # Archive & reactivate allowed for Org A HR
        self._login(self.hr_a.email)
        self.client.post(reverse("recruitment:hr_talent_pool_archive", args=[entry.pk]))
        entry.refresh_from_db()
        self.assertEqual(entry.status, TalentPoolEntry.Status.ARCHIVED)

    # 2. Offer eligibility gate: only Senior-HR-approved Selected decision
    def test_offer_requires_senior_hr_approved_selected_decision(self):
        today = timezone.localdate()
        # Missing decision -> blocked
        with self.assertRaises(ValidationError):
            save_offer_draft(
                application=self.app2,
                actor=self.hr_a,
                actor_role=OrganizationMembership.Role.HR,
                job_title=self.job_a.title,
                department="Platform",
                employment_type=Job.EmploymentType.FULL_TIME,
                work_location="Austin",
                compensation_amount=120000.0,
                currency="USD",
                compensation_period=OfferLetter.CompensationPeriod.ANNUAL,
                joining_date=today + timedelta(days=20),
                expiry_date=today + timedelta(days=7),
                terms_and_conditions="Standard terms.",
            )

        # Unapproved selected proposal -> blocked
        dec = HiringDecision.objects.create(
            organization=self.org_a,
            candidate_profile=self.cp2,
            application=self.app2,
            decision=HiringDecision.Decision.SELECTED,
            decision_reason="Strong interview.",
            status=HiringDecision.WorkflowStatus.PROPOSED,
            proposed_by=self.hr_a,
            proposed_at=timezone.now(),
        )
        self._login(self.hr_a.email)
        create_resp = self.client.get(reverse("onboarding:hr_offer_create", args=[self.app2.pk]))
        self.assertEqual(create_resp.status_code, 302)

        # Rejected approved decision -> blocked even for Senior HR
        dec.decision = HiringDecision.Decision.REJECTED
        dec.status = HiringDecision.WorkflowStatus.APPROVED
        dec.approved_by = self.senior_a
        dec.approved_at = timezone.now()
        dec.save()
        with self.assertRaises(ValidationError):
            save_offer_draft(
                application=self.app2,
                actor=self.senior_a,
                actor_role=OrganizationMembership.Role.SENIOR_HR,
                job_title=self.job_a.title,
                department="Platform",
                employment_type=Job.EmploymentType.FULL_TIME,
                work_location="Austin",
                compensation_amount=120000.0,
                currency="USD",
                compensation_period=OfferLetter.CompensationPeriod.ANNUAL,
                joining_date=today + timedelta(days=20),
                expiry_date=today + timedelta(days=7),
                terms_and_conditions="Standard terms.",
            )

    # 3. Senior HR approval gate, post-approval edit invalidation & duplicate active offer block
    def test_offer_senior_hr_gate_edit_invalidation_and_duplicate_block(self):
        self._approve_selected_decision(self.app1)
        today = timezone.localdate()

        # Normal HR can prepare draft
        offer = save_offer_draft(
            application=self.app1,
            actor=self.hr_a,
            actor_role=OrganizationMembership.Role.HR,
            job_title="Senior Python Engineer",
            department="Platform",
            employment_type=Job.EmploymentType.FULL_TIME,
            work_location="Austin, TX",
            compensation_amount=135000.0,
            currency="USD",
            compensation_period=OfferLetter.CompensationPeriod.ANNUAL,
            joining_date=today + timedelta(days=30),
            expiry_date=today + timedelta(days=10),
            terms_and_conditions="Standard fictional employment terms.",
        )
        self.assertEqual(offer.status, OfferLetter.Status.DRAFT)
        self.assertTrue(offer.reference_number.startswith("OFR-"))

        # Normal HR CANNOT approve or issue via service or HTTP POST
        with self.assertRaises(PermissionDenied):
            approve_offer(offer=offer, actor=self.hr_a, actor_role=OrganizationMembership.Role.HR)
        with self.assertRaises(PermissionDenied):
            issue_offer(offer=offer, actor=self.hr_a, actor_role=OrganizationMembership.Role.HR)

        self._login(self.hr_a.email)
        detail_url = reverse("onboarding:hr_offer_detail", args=[offer.pk])
        self.assertEqual(self.client.post(detail_url, {"form_type": "approve_offer"}).status_code, 403)
        self.assertEqual(self.client.post(detail_url, {"form_type": "issue_offer"}).status_code, 403)

        # Duplicate active offer for same application blocked
        with self.assertRaises(ValidationError):
            save_offer_draft(
                application=self.app1,
                actor=self.hr_a,
                actor_role=OrganizationMembership.Role.HR,
                job_title="Duplicate",
                department="Platform",
                employment_type=Job.EmploymentType.FULL_TIME,
                work_location="Austin, TX",
                compensation_amount=140000.0,
                currency="USD",
                compensation_period=OfferLetter.CompensationPeriod.ANNUAL,
                joining_date=today + timedelta(days=30),
                expiry_date=today + timedelta(days=10),
                terms_and_conditions="Standard fictional terms.",
            )

        # Senior HR approves
        offer = approve_offer(offer=offer, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)
        self.assertEqual(offer.status, OfferLetter.Status.APPROVED)
        self.assertEqual(offer.approved_by, self.senior_a)

        # Subsequent edit invalidates prior approval and increments version_number
        offer = save_offer_draft(
            application=self.app1,
            actor=self.hr_a,
            actor_role=OrganizationMembership.Role.HR,
            job_title="Senior Python Engineer",
            department="Platform",
            employment_type=Job.EmploymentType.FULL_TIME,
            work_location="Austin, TX",
            compensation_amount=142000.0,
            currency="USD",
            compensation_period=OfferLetter.CompensationPeriod.ANNUAL,
            joining_date=today + timedelta(days=30),
            expiry_date=today + timedelta(days=10),
            terms_and_conditions="Updated fictional employment terms.",
            existing_offer=offer,
        )
        self.assertEqual(offer.status, OfferLetter.Status.DRAFT)
        self.assertIsNone(offer.approved_by)
        self.assertEqual(offer.version_number, 2)

        # Re-approve after edit & issue
        offer = approve_offer(offer=offer, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)
        offer = issue_offer(offer=offer, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)
        self.assertEqual(offer.status, OfferLetter.Status.ISSUED)

    # 4. ReportLab PDF generation, frozen snapshot immutability & protected file RBAC
    def test_offer_pdf_generation_snapshot_immutability_and_protected_access(self):
        self._approve_selected_decision(self.app1)
        today = timezone.localdate()
        offer = save_offer_draft(
            application=self.app1,
            actor=self.hr_a,
            actor_role=OrganizationMembership.Role.HR,
            job_title="Senior Python Engineer",
            department="Platform",
            employment_type=Job.EmploymentType.FULL_TIME,
            work_location="Austin, TX",
            compensation_amount=140000.0,
            currency="USD",
            compensation_period=OfferLetter.CompensationPeriod.ANNUAL,
            joining_date=today + timedelta(days=20),
            expiry_date=today + timedelta(days=7),
            terms_and_conditions="Standard fictional employment terms.",
        )
        offer = approve_offer(offer=offer, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)
        offer = issue_offer(offer=offer, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)

        self.assertTrue(bool(offer.pdf_file))
        with offer.pdf_file.open("rb") as fh:
            pdf_bytes = fh.read()
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))
        self.assertEqual(offer.immutable_snapshot.get("company_name"), "Northstar Engineering")
        self.assertEqual(offer.immutable_snapshot.get("candidate_name"), "Alex Rivera")

        # Mutate organization and candidate names AFTER issue: snapshot stays immutable
        self.org_a.name = "Renamed Corp"
        self.org_a.save(update_fields=["name"])
        self.cp1.full_name = "Alex Changed"
        self.cp1.save(update_fields=["full_name"])
        offer.refresh_from_db()
        self.assertEqual(offer.immutable_snapshot.get("company_name"), "Northstar Engineering")
        self.assertEqual(offer.immutable_snapshot.get("candidate_name"), "Alex Rivera")

        # Protected download/preview RBAC
        dl_url = reverse("onboarding:offer_pdf_download", args=[offer.pk])
        pv_url = reverse("onboarding:offer_pdf_preview", args=[offer.pk])

        # Authorized candidate & HR can download
        self._login(self.cand1.email)
        r_cand = self.client.get(dl_url)
        self.assertEqual(r_cand.status_code, 200)
        self.assertTrue(b"".join(r_cand.streaming_content).startswith(b"%PDF"))

        self._login(self.hr_a.email)
        self.assertEqual(self.client.get(pv_url).status_code, 200)

        # Interviewer in same org blocked (403)
        self._login(self.int_a.email)
        self.assertEqual(self.client.get(dl_url).status_code, 403)
        self.assertEqual(self.client.get(reverse("onboarding:hr_offers_list")).status_code, 403)

        # Another candidate blocked (403)
        self._login(self.cand2.email)
        self.assertEqual(self.client.get(dl_url).status_code, 403)

        # Cross-org HR gets 404
        self._login(self.senior_b.email)
        self.assertEqual(self.client.get(dl_url).status_code, 404)

    # 5. Candidate accept / decline / expiry / withdrawal / appeal invalidation
    def test_candidate_offer_accept_decline_expiry_and_invalidation(self):
        self._approve_selected_decision(self.app1)
        today = timezone.localdate()

        # Expired offer cannot be accepted (issue while valid, then pass expiry date)
        exp_offer = save_offer_draft(
            application=self.app1,
            actor=self.senior_a,
            actor_role=OrganizationMembership.Role.SENIOR_HR,
            job_title="Senior Python Engineer",
            department="Platform",
            employment_type=Job.EmploymentType.FULL_TIME,
            work_location="Austin, TX",
            compensation_amount=130000.0,
            currency="USD",
            compensation_period=OfferLetter.CompensationPeriod.ANNUAL,
            joining_date=today + timedelta(days=14),
            expiry_date=today + timedelta(days=2),
            terms_and_conditions="Standard fictional employment terms.",
        )
        exp_offer = approve_offer(offer=exp_offer, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)
        exp_offer = issue_offer(offer=exp_offer, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)
        exp_offer.expiry_date = today - timedelta(days=1)
        exp_offer.save(update_fields=["expiry_date"])

        with self.assertRaises(ValidationError):
            respond_to_offer(offer=exp_offer, candidate_user=self.cand1, response_choice="accept")
        exp_offer.refresh_from_db()
        self.assertEqual(exp_offer.status, OfferLetter.Status.EXPIRED)

        # New offer after expiry can be drafted, approved, issued, and declined
        offer2 = save_offer_draft(
            application=self.app1,
            actor=self.senior_a,
            actor_role=OrganizationMembership.Role.SENIOR_HR,
            job_title="Senior Python Engineer",
            department="Platform",
            employment_type=Job.EmploymentType.FULL_TIME,
            work_location="Austin, TX",
            compensation_amount=145000.0,
            currency="USD",
            compensation_period=OfferLetter.CompensationPeriod.ANNUAL,
            joining_date=today + timedelta(days=20),
            expiry_date=today + timedelta(days=7),
            terms_and_conditions="Standard fictional employment terms.",
        )
        offer2 = approve_offer(offer=offer2, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)
        offer2 = issue_offer(offer=offer2, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)

        # Wrong candidate blocked
        with self.assertRaises(PermissionDenied):
            respond_to_offer(offer=offer2, candidate_user=self.cand2, response_choice="accept")

        # Decline via HTTP
        self._login(self.cand1.email)
        self.client.post(
            reverse("onboarding:candidate_offer_detail", args=[offer2.pk]),
            {"action": "decline", "decline_reason": "Accepted another local role."},
        )
        offer2.refresh_from_db()
        self.assertEqual(offer2.status, OfferLetter.Status.DECLINED)
        self.assertEqual(offer2.decline_reason, "Accepted another local role.")

        # Offer #3 issued & accepted -> status ACCEPTED, application OFFERED (NOT HIRED yet)
        offer3 = save_offer_draft(
            application=self.app1,
            actor=self.senior_a,
            actor_role=OrganizationMembership.Role.SENIOR_HR,
            job_title="Senior Python Engineer",
            department="Platform",
            employment_type=Job.EmploymentType.FULL_TIME,
            work_location="Austin, TX",
            compensation_amount=150000.0,
            currency="USD",
            compensation_period=OfferLetter.CompensationPeriod.ANNUAL,
            joining_date=today + timedelta(days=20),
            expiry_date=today + timedelta(days=7),
            terms_and_conditions="Standard fictional employment terms.",
        )
        offer3 = approve_offer(offer=offer3, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)
        offer3 = issue_offer(offer=offer3, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)

        self.client.post(reverse("onboarding:candidate_offer_detail", args=[offer3.pk]), {"action": "accept"})
        offer3.refresh_from_db()
        self.app1.refresh_from_db()
        self.assertEqual(offer3.status, OfferLetter.Status.ACCEPTED)
        self.assertEqual(self.app1.status, JobApplication.Status.OFFERED)
        self.assertNotEqual(self.app1.status, JobApplication.Status.HIRED)
        self.assertTrue(
            Notification.objects.filter(
                organization=self.org_a,
                category=Notification.Category.OFFER_RESPONDED,
            ).exists()
        )

    def test_appeal_or_withdrawal_invalidates_active_unaccepted_offer(self):
        # Offer draft invalidated if Senior HR revises decision away from selected on appeal
        today = timezone.localdate()
        decision = self._approve_selected_decision(self.app1)
        offer = save_offer_draft(
            application=self.app1,
            actor=self.senior_a,
            actor_role=OrganizationMembership.Role.SENIOR_HR,
            job_title="Senior Python Engineer",
            department="Platform",
            employment_type=Job.EmploymentType.FULL_TIME,
            work_location="Austin, TX",
            compensation_amount=130000.0,
            currency="USD",
            compensation_period=OfferLetter.CompensationPeriod.ANNUAL,
            joining_date=today + timedelta(days=20),
            expiry_date=today + timedelta(days=7),
            terms_and_conditions="Standard fictional employment terms.",
        )
        offer = approve_offer(offer=offer, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)
        offer = issue_offer(offer=offer, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)

        appeal = CandidateAppeal.objects.create(
            organization=self.org_a,
            candidate_profile=self.cp1,
            application=self.app1,
            hiring_decision=decision,
            appeal_reason="Review clarification record.",
        )
        review_candidate_appeal(
            appeal=appeal,
            reviewer=self.senior_a,
            reviewer_role=OrganizationMembership.Role.SENIOR_HR,
            status=CandidateAppeal.Status.RESOLVED,
            resolution_outcome=CandidateAppeal.ResolutionOutcome.REVISED,
            revised_decision=HiringDecision.Decision.ON_HOLD,
            hr_response="Reopened for further review.",
        )
        offer.refresh_from_db()
        self.assertEqual(offer.status, OfferLetter.Status.WITHDRAWN)

    # 6. Full Onboarding Workflow: initiation gate, joining docs review, checklist, joining confirmation -> HIRED & multi-app timeline
    def test_onboarding_end_to_end_protected_docs_and_timeline_preserved(self):
        self._approve_selected_decision(self.app1)
        today = timezone.localdate()
        offer = save_offer_draft(
            application=self.app1,
            actor=self.hr_a,
            actor_role=OrganizationMembership.Role.HR,
            job_title="Senior Python Engineer",
            department="Platform",
            employment_type=Job.EmploymentType.FULL_TIME,
            work_location="Austin, TX",
            compensation_amount=148000.0,
            currency="USD",
            compensation_period=OfferLetter.CompensationPeriod.ANNUAL,
            joining_date=today + timedelta(days=14),
            expiry_date=today + timedelta(days=7),
            terms_and_conditions="Standard fictional employment terms.",
        )
        offer = approve_offer(offer=offer, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)
        offer = issue_offer(offer=offer, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)

        # Cannot initiate onboarding before candidate accepts
        with self.assertRaises(ValidationError):
            initiate_onboarding(offer=offer, actor=self.hr_a, actor_role=OrganizationMembership.Role.HR)

        offer = respond_to_offer(offer=offer, candidate_user=self.cand1, response_choice="accept")
        onboarding = initiate_onboarding(
            offer=offer,
            actor=self.hr_a,
            actor_role=OrganizationMembership.Role.HR,
            instructions="Complete all demo verification items.",
        )
        self.assertTrue(len(onboarding.checklist_items) >= 5)
        docs = list(onboarding.documents.all())
        self.assertTrue(len(docs) >= 2)
        doc = docs[0]

        # Reject invalid extension
        bad_file = SimpleUploadedFile("script.exe", b"MZ...", content_type="application/octet-stream")
        with self.assertRaises(ValidationError):
            upload_joining_document_file(doc=doc, uploaded_file=bad_file, candidate_user=self.cand1)

        # Candidate uploads valid demo PDF
        good_file = SimpleUploadedFile("demo_transcript.pdf", make_pdf_bytes("Demo Transcript"), content_type="application/pdf")
        doc = upload_joining_document_file(doc=doc, uploaded_file=good_file, candidate_user=self.cand1)
        self.assertEqual(doc.review_status, JoiningDocument.ReviewStatus.SUBMITTED)
        self.assertEqual(doc.version_number, 1)

        # Protected document access RBAC
        doc_dl = reverse("onboarding:joining_document_download", args=[doc.pk])
        self._login(self.int_a.email)
        self.assertEqual(self.client.get(doc_dl).status_code, 403)
        self._login(self.senior_b.email)
        self.assertEqual(self.client.get(doc_dl).status_code, 404)
        self._login(self.hr_a.email)
        self.assertEqual(self.client.get(doc_dl).status_code, 200)

        # HR requests correction, candidate re-uploads (v2), HR verifies
        doc = review_joining_document(
            doc=doc,
            reviewer=self.hr_a,
            reviewer_role=OrganizationMembership.Role.HR,
            decision_status=JoiningDocument.ReviewStatus.CORRECTION_REQUESTED,
            comment="Please include second semester page.",
        )
        self.assertEqual(doc.review_status, JoiningDocument.ReviewStatus.CORRECTION_REQUESTED)

        good_file_v2 = SimpleUploadedFile("demo_transcript_v2.pdf", make_pdf_bytes("Demo Transcript v2"), content_type="application/pdf")
        doc = upload_joining_document_file(doc=doc, uploaded_file=good_file_v2, candidate_user=self.cand1)
        self.assertEqual(doc.version_number, 2)

        doc = review_joining_document(
            doc=doc,
            reviewer=self.hr_a,
            reviewer_role=OrganizationMembership.Role.HR,
            decision_status=JoiningDocument.ReviewStatus.VERIFIED,
            comment="Verified cleanly.",
        )
        self.assertEqual(doc.review_status, JoiningDocument.ReviewStatus.VERIFIED)

        # Candidate toggles checklist item via HTTP
        self._login(self.cand1.email)
        first_item_id = onboarding.checklist_items[0]["id"]
        self.client.post(
            reverse("onboarding:candidate_onboarding_detail", args=[onboarding.pk]),
            {"form_type": "toggle_checklist", "item_id": first_item_id},
        )
        onboarding.refresh_from_db()
        self.assertGreater(onboarding.progress_percent(), 0)

        # Verify all HR and Candidate Phase 8 pages render cleanly with live records
        self.assertEqual(self.client.get(reverse("onboarding:candidate_offers_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("onboarding:candidate_offer_detail", args=[offer.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("onboarding:candidate_onboarding_detail", args=[onboarding.pk])).status_code, 200)
        self._login(self.hr_a.email)
        self.assertEqual(self.client.get(reverse("onboarding:hr_offers_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("onboarding:hr_offer_detail", args=[offer.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("onboarding:hr_onboarding_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("onboarding:hr_onboarding_detail", args=[onboarding.pk])).status_code, 200)

        # HR confirms candidate joining -> JobApplication.status becomes HIRED
        onboarding = confirm_candidate_joining(
            onboarding=onboarding,
            actor=self.hr_a,
            actor_role=OrganizationMembership.Role.HR,
            mark_completed=True,
        )
        self.app1.refresh_from_db()
        self.assertEqual(self.app1.status, JobApplication.Status.HIRED)
        self.assertEqual(onboarding.status, OnboardingRecord.Status.COMPLETED)
        self.assertIsNotNone(onboarding.joining_confirmed_at)

        # Timeline preservation across additional reapplication on job_a2
        JobApplication.objects.create(
            organization=self.org_a,
            job=self.job_a2,
            candidate_profile=self.cp1,
            status=JobApplication.Status.APPLIED,
        )
        event_types = set(
            CandidateTimelineEvent.objects.filter(candidate_profile=self.cp1).values_list("event_type", flat=True)
        )
        self.assertIn(CandidateTimelineEvent.EventType.OFFER_DRAFTED, event_types)
        self.assertIn(CandidateTimelineEvent.EventType.OFFER_ISSUED, event_types)
        self.assertIn(CandidateTimelineEvent.EventType.OFFER_ACCEPTED, event_types)
        self.assertIn(CandidateTimelineEvent.EventType.CANDIDATE_JOINING_CONFIRMED, event_types)
        self.assertIn(CandidateTimelineEvent.EventType.ONBOARDING_COMPLETED, event_types)

    # 7. Admin immutability & final dashboards across all roles
    def test_admin_readonly_offer_and_all_role_dashboards_render_cleanly(self):
        offer_admin = admin.site._registry.get(OfferLetter)
        self.assertIsNotNone(offer_admin)
        dummy_request = self.client.request().wsgi_request
        dummy_request.user = self.super_admin
        self.assertFalse(offer_admin.has_add_permission(dummy_request))
        self.assertFalse(offer_admin.has_change_permission(dummy_request))
        self.assertFalse(offer_admin.has_delete_permission(dummy_request))

        # Verify all role dashboards return HTTP 200 without Phase 8 placeholder strings
        self._login(self.super_admin.email)
        r_sa = self.client.get(reverse("accounts:super_admin_dashboard"))
        self.assertEqual(r_sa.status_code, 200)
        self.assertNotContains(r_sa, "Planned in Phase 8")

        self._login(self.senior_a.email)
        r_hr = self.client.get(reverse("core:hr_dashboard"))
        self.assertEqual(r_hr.status_code, 200)
        self.assertContains(r_hr, "Talent Pool")
        self.assertContains(r_hr, "Offers Awaiting Response")
        self.assertNotContains(r_hr, "Planned in Phase 8")

        self._login(self.int_a.email)
        r_int = self.client.get(reverse("core:interviewer_dashboard"))
        self.assertEqual(r_int.status_code, 200)
        self.assertNotContains(r_int, "Planned in Phase 8")

        self._login(self.cand1.email)
        r_cand = self.client.get(reverse("core:candidate_dashboard"))
        self.assertEqual(r_cand.status_code, 200)
        self.assertContains(r_cand, "My Offer Letters")
        self.assertNotContains(r_cand, "Planned in Phase 8")

        # HR candidate detail also has no Planned in Phase 8 placeholder
        self._login(self.hr_a.email)
        r_cd = self.client.get(reverse("recruitment:hr_candidate_detail", args=[self.cp1.pk]))
        self.assertEqual(r_cd.status_code, 200)
        self.assertNotContains(r_cd, "Planned in Phase 8")

    # 8. Phase 9A Security, Open Redirect, Data Export, Authorized Erasure & Bug Regressions
    def test_open_redirect_blocked_and_notification_url_validated(self):
        self._login(self.hr_a.email)
        r_shortlist = self.client.post(
            reverse("recruitment:hr_shortlist_toggle", args=[self.app2.pk]),
            {"next": "https://evil.example.com/phish"},
        )
        self.assertEqual(r_shortlist.status_code, 302)
        self.assertFalse(r_shortlist.url.startswith("https://evil.example.com"))

        r_status = self.client.post(
            reverse("recruitment:hr_application_status_update", args=[self.app2.pk]),
            {"status": JobApplication.Status.UNDER_REVIEW, "next": "//evil.example.com/p"},
        )
        self.assertEqual(r_status.status_code, 302)
        self.assertFalse(r_status.url.startswith("//evil.example.com"))

        entry = TalentPoolEntry.objects.create(
            organization=self.org_a,
            candidate_profile=self.cp1,
            reason="Future role",
            added_by=self.hr_a,
        )
        r_tp = self.client.post(
            reverse("recruitment:hr_talent_pool_archive", args=[entry.pk]),
            {"next": "https://evil.example.com/tp"},
        )
        self.assertEqual(r_tp.status_code, 302)
        self.assertFalse(r_tp.url.startswith("https://evil.example.com"))

        notif = Notification.objects.create(
            organization=self.org_a,
            recipient=self.hr_a,
            category=Notification.Category.GENERAL,
            title="Test",
            message="Msg",
            action_url="https://evil.example.com/notif",
        )
        r_notif = self.client.post(reverse("core:mark_notification_read", args=[notif.pk]))
        self.assertEqual(r_notif.status_code, 302)
        self.assertEqual(r_notif.url, reverse("core:notifications_list"))

    def test_candidate_and_senior_hr_data_export_privacy(self):
        InternalNote.objects.create(
            organization=self.org_a,
            candidate_profile=self.cp1,
            application=self.app1,
            author=self.hr_a,
            author_name=self.hr_a.full_name,
            content="CONFIDENTIAL_INTERNAL_COMP_NOTE",
        )
        CandidateTimelineEvent.objects.create(
            organization=self.org_a,
            candidate_profile=self.cp1,
            application=self.app1,
            event_type=CandidateTimelineEvent.EventType.INTERNAL_NOTE_ADDED,
            event_title="CONFIDENTIAL_HIDDEN_EVENT",
            is_candidate_visible=False,
        )
        CandidateTimelineEvent.objects.create(
            organization=self.org_a,
            candidate_profile=self.cp1,
            application=self.app1,
            event_type=CandidateTimelineEvent.EventType.CANDIDATE_APPLIED,
            event_title="Applied publicly visible",
            is_candidate_visible=True,
        )

        # Candidate export includes own data & visible timeline, hides internal notes/events
        self._login(self.cand1.email)
        r_cand = self.client.get(reverse("recruitment:candidate_data_export"))
        self.assertEqual(r_cand.status_code, 200)
        self.assertIn("application/json", r_cand["Content-Type"])
        payload = json.loads(r_cand.content.decode("utf-8"))
        self.assertEqual(payload["account"]["email"], self.cand1.email)
        raw_json = r_cand.content.decode("utf-8")
        self.assertNotIn("CONFIDENTIAL_INTERNAL_COMP_NOTE", raw_json)
        self.assertNotIn("CONFIDENTIAL_HIDDEN_EVENT", raw_json)
        self.assertIn("Applied publicly visible", raw_json)

        # Normal HR and Interviewer blocked from Senior HR dossier export (403); Org B Senior HR gets 404
        export_url = reverse("recruitment:hr_candidate_export", args=[self.cp1.pk])
        self._login(self.hr_a.email)
        self.assertEqual(self.client.get(export_url).status_code, 403)
        self._login(self.int_a.email)
        self.assertEqual(self.client.get(export_url).status_code, 403)
        self._login(self.senior_b.email)
        self.assertEqual(self.client.get(export_url).status_code, 404)

        self._login(self.senior_a.email)
        r_shr = self.client.get(export_url)
        self.assertEqual(r_shr.status_code, 200)
        self.assertIn("CONFIDENTIAL_INTERNAL_COMP_NOTE", r_shr.content.decode("utf-8"))

    def test_authorized_senior_hr_candidate_erasure_removes_protected_files_only_in_org(self):
        CandidatePersonalProfile.objects.get_or_create(user=self.cand1)
        resume_file = SimpleUploadedFile("cand1.pdf", make_pdf_bytes("Alex Rivera\nPython"))
        self._login(self.hr_a.email)
        self.client.post(
            reverse("recruitment:hr_candidate_upload_resume", args=[self.cp1.pk]),
            {"file": resume_file},
        )
        resume = ResumeDocument.objects.filter(organization=self.org_a, candidate_profile=self.cp1).first()
        self.assertIsNotNone(resume)
        storage = resume.file.storage
        stored_name = resume.file.name
        self.assertTrue(storage.exists(stored_name))

        erase_url = reverse("recruitment:hr_candidate_erase", args=[self.cp1.pk])

        # Normal HR & Interviewer blocked (403); Org B Senior HR blocked (404)
        self._login(self.hr_a.email)
        self.assertEqual(self.client.post(erase_url, {"confirm_erasure": self.cp1.email}).status_code, 403)
        self._login(self.int_a.email)
        self.assertEqual(self.client.post(erase_url, {"confirm_erasure": self.cp1.email}).status_code, 403)
        self._login(self.senior_b.email)
        self.assertEqual(self.client.post(erase_url, {"confirm_erasure": self.cp1.email}).status_code, 404)

        # Wrong confirmation string does not erase
        self._login(self.senior_a.email)
        self.client.post(erase_url, {"confirm_erasure": "wrong@email.test"})
        self.assertTrue(CandidateProfile.objects.filter(pk=self.cp1.pk).exists())

        # Valid confirmation erases Org A data & protected file while preserving User & Org B data
        r_ok = self.client.post(erase_url, {"confirm_erasure": self.cp1.email})
        self.assertEqual(r_ok.status_code, 302)
        self.assertFalse(CandidateProfile.objects.filter(pk=self.cp1.pk).exists())
        self.assertFalse(JobApplication.objects.filter(pk=self.app1.pk).exists())
        self.assertFalse(ResumeDocument.objects.filter(pk=resume.pk).exists())
        self.assertFalse(CandidateTimelineEvent.objects.filter(organization=self.org_a, candidate_profile_id=self.cp1.pk).exists())
        self.assertFalse(storage.exists(stored_name))
        # Candidate user, personal profile, and Org B profile/application remain intact
        self.assertTrue(User.objects.filter(pk=self.cand1.pk).exists())
        self.assertTrue(CandidateProfile.objects.filter(pk=self.cp_b.pk).exists())
        self.assertTrue(JobApplication.objects.filter(pk=self.app_b.pk).exists())

    def test_security_ssrf_xss_admin_lock_timeline_search_and_dashboards(self):
        # 1. SSRF / redirect block in GitHubClient
        bad_client = GitHubClient()
        bad_client.base_url = "http://169.254.169.254/latest"
        with self.assertRaises(GitHubAPIError):
            bad_client.get_user("octocat")

        client_obj = GitHubClient()
        with self.assertRaises(GitHubAPIError):
            client_obj._get("/users/..%2fadmin")

        mock_sess = MagicMock()
        redir_resp = MagicMock(status_code=302)
        mock_sess.get.return_value = redir_resp
        redir_client = GitHubClient(session=mock_sess)
        with self.assertRaises(GitHubAPIError):
            redir_client.get_user("octocat")
        self.assertIs(mock_sess.get.call_args.kwargs.get("allow_redirects"), False)

        # 2. Admin workflow field locks
        app_admin = admin.site._registry[JobApplication]
        self.assertIn("status", app_admin.readonly_fields)
        ob_admin = admin.site._registry[OnboardingRecord]
        self.assertIn("status", ob_admin.readonly_fields)
        ev_admin = admin.site._registry[InterviewEvaluation]
        self.assertIn("recommendation", ev_admin.readonly_fields)

        # 3. XSS escaping, clean dashboard titles, no raw "[]" on HR dashboard, timeline_q search
        InternalNote.objects.create(
            organization=self.org_a,
            candidate_profile=self.cp1,
            author=self.hr_a,
            author_name=self.hr_a.full_name,
            content="<script>window.__xss=1</script>",
        )
        CandidateTimelineEvent.objects.create(
            organization=self.org_a,
            candidate_profile=self.cp1,
            event_type=CandidateTimelineEvent.EventType.INTERNAL_NOTE_ADDED,
            event_title="UNIQUE_SEARCH_MARKER_9A",
            is_candidate_visible=False,
        )
        self._login(self.senior_a.email)
        r_cd = self.client.get(
            reverse("recruitment:hr_candidate_detail", args=[self.cp1.pk]),
            {"timeline_q": "UNIQUE_SEARCH_MARKER_9A"},
        )
        self.assertNotContains(r_cd, "<script>window.__xss=1</script>")
        self.assertContains(r_cd, "&lt;script&gt;window.__xss=1&lt;/script&gt;")
        self.assertContains(r_cd, "UNIQUE_SEARCH_MARKER_9A")

        r_hr_dash = self.client.get(reverse("core:hr_dashboard"))
        self.assertNotContains(r_hr_dash, "[]")

        self._login(self.cand1.email)
        r_cand_dash = self.client.get(reverse("core:candidate_dashboard"))
        self.assertContains(r_cand_dash, "<title>Candidate Dashboard | HireLens AI</title>", html=False)

    def test_production_startup_rejects_weak_secret_key(self):
        env = dict(os.environ)
        env["DJANGO_DEBUG"] = "False"
        env["DJANGO_SECRET_KEY"] = "replace-with-a-long-random-secret-key"
        proc = subprocess.run(
            [sys.executable, "-c", "import hirelens.settings"],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("DJANGO_SECRET_KEY", proc.stderr)
