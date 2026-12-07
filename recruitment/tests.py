import io
import shutil
import tempfile
from pathlib import Path

import docx
import pymupdf
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import Organization, OrganizationMembership, User
from recruitment.models import (
    CandidateProfile,
    CandidateTimelineEvent,
    InternalNote,
    Job,
    JobApplication,
    ResumeDocument,
)

TEST_PROTECTED_DIR = tempfile.mkdtemp(prefix="hirelens_test_protected_")


def make_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def make_docx_bytes(lines: list[str]) -> bytes:
    document = docx.Document()
    for line in lines:
        document.add_paragraph(line)
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


@override_settings(PROTECTED_UPLOADS_ROOT=Path(TEST_PROTECTED_DIR))
class RecruitmentPhaseThreeTests(TestCase):
    """Integration tests for Phase 3 jobs, ATS, resume parsing, history, and tenant isolation."""

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEST_PROTECTED_DIR, ignore_errors=True)

    def setUp(self):
        self.client = Client()
        self.password = "Phase3Pass!2026"

        # Organization A
        self.senior_a = User.objects.create_user(
            email="senior_a@orga.test",
            full_name="Alice Senior",
            password=self.password,
        )
        self.org_a = Organization.objects.create(
            name="Northstar Alpha",
            company_email="hr@orga.test",
            created_by=self.senior_a,
        )
        OrganizationMembership.objects.create(
            user=self.senior_a,
            organization=self.org_a,
            role=OrganizationMembership.Role.SENIOR_HR,
        )

        self.hr_a = User.objects.create_user(
            email="hr_a@orga.test",
            full_name="Bob HR",
            password=self.password,
        )
        OrganizationMembership.objects.create(
            user=self.hr_a,
            organization=self.org_a,
            role=OrganizationMembership.Role.HR,
        )

        self.interviewer_a = User.objects.create_user(
            email="int_a@orga.test",
            full_name="Carol Interviewer",
            password=self.password,
        )
        OrganizationMembership.objects.create(
            user=self.interviewer_a,
            organization=self.org_a,
            role=OrganizationMembership.Role.INTERVIEWER,
        )

        # Organization B
        self.senior_b = User.objects.create_user(
            email="senior_b@orgb.test",
            full_name="Dave Senior B",
            password=self.password,
        )
        self.org_b = Organization.objects.create(
            name="Beta Works",
            company_email="hr@orgb.test",
            created_by=self.senior_b,
        )
        OrganizationMembership.objects.create(
            user=self.senior_b,
            organization=self.org_b,
            role=OrganizationMembership.Role.SENIOR_HR,
        )

        # Candidates
        self.cand_user = User.objects.create_user(
            email="eve.cand@example.test",
            full_name="Eve Candidate",
            password=self.password,
            phone="555-0199",
        )
        self.other_cand = User.objects.create_user(
            email="other.cand@example.test",
            full_name="Frank Other",
            password=self.password,
        )

    def _login(self, email):
        return self.client.post(
            reverse("accounts:login"),
            {"email": email, "password": self.password},
        )

    def _create_published_job(self, org=None, owner=None, title="Python Backend Engineer"):
        job = Job.objects.create(
            organization=org or self.org_a,
            title=title,
            department="Engineering",
            employment_type=Job.EmploymentType.FULL_TIME,
            work_mode=Job.WorkMode.REMOTE,
            location="Remote",
            description="Develop Django and MongoDB services.",
            responsibilities="Build reliable APIs and tests.",
            required_skills=["Python", "Django", "MongoDB"],
            preferred_skills=["Docker"],
            min_experience_years=2,
            vacancies=2,
            created_by=owner or self.hr_a,
        )
        job.publish()
        job.save()
        return job

    def test_job_create_edit_publish_close(self):
        self._login(self.hr_a.email)
        create_res = self.client.post(
            reverse("recruitment:hr_job_create"),
            {
                "title": "Senior Django Engineer",
                "department": "Platform",
                "employment_type": Job.EmploymentType.FULL_TIME,
                "work_mode": Job.WorkMode.HYBRID,
                "location": "Austin, TX",
                "vacancies": 1,
                "min_experience_years": 3,
                "education_requirements": "B.S. CS",
                "salary_range": "",
                "application_deadline": "",
                "description": "Build backend systems.",
                "responsibilities": "Own APIs.",
                "required_skills_text": "Python, Django, MongoDB",
                "preferred_skills_text": "Docker",
                "action": "publish",
            },
        )
        self.assertRedirects(create_res, reverse("recruitment:hr_job_list"))
        job = Job.objects.get(organization=self.org_a, title="Senior Django Engineer")
        self.assertEqual(job.status, Job.Status.PUBLISHED)
        self.assertEqual(job.required_skills, ["Python", "Django", "MongoDB"])

        # Edit job
        edit_res = self.client.post(
            reverse("recruitment:hr_job_edit", args=[job.pk]),
            {
                "title": "Staff Django Engineer",
                "department": "Platform",
                "employment_type": Job.EmploymentType.FULL_TIME,
                "work_mode": Job.WorkMode.REMOTE,
                "location": "Remote",
                "vacancies": 2,
                "min_experience_years": 4,
                "education_requirements": "B.S. CS",
                "salary_range": "",
                "application_deadline": "",
                "description": "Updated description.",
                "responsibilities": "Updated responsibilities.",
                "required_skills_text": "Python, Django",
                "preferred_skills_text": "",
            },
        )
        self.assertRedirects(edit_res, reverse("recruitment:hr_job_list"))
        job.refresh_from_db()
        self.assertEqual(job.title, "Staff Django Engineer")

        # Close job
        close_res = self.client.post(reverse("recruitment:hr_job_close", args=[job.pk]))
        self.assertRedirects(close_res, reverse("recruitment:hr_job_list"))
        job.refresh_from_db()
        self.assertEqual(job.status, Job.Status.CLOSED)

    def test_candidate_browsing_apply_duplicate_and_closed_job_prevention(self):
        pub_job = self._create_published_job(title="Backend Python Developer")
        draft_job = Job.objects.create(
            organization=self.org_a,
            title="Secret Draft Role",
            department="R&D",
            location="NYC",
            description="Draft",
            responsibilities="Draft",
            created_by=self.hr_a,
            status=Job.Status.DRAFT,
        )
        closed_job = self._create_published_job(title="Closed Role")
        closed_job.close()
        closed_job.save()

        self._login(self.cand_user.email)

        # Browse & search published jobs (draft must not appear)
        board_res = self.client.get(
            reverse("recruitment:candidate_job_board"),
            {"q": "Python"},
        )
        self.assertEqual(board_res.status_code, 200)
        self.assertContains(board_res, "Backend Python Developer")
        self.assertNotContains(board_res, "Secret Draft Role")

        # Draft job detail returns 404
        self.assertEqual(
            self.client.get(reverse("recruitment:candidate_job_detail", args=[draft_job.pk])).status_code,
            404,
        )

        # Apply with valid PDF resume
        pdf_bytes = make_pdf_bytes(
            "Eve Candidate\neve.cand@example.test\nSkills\nPython Django MongoDB\nExperience\nDeveloper 2023-2025"
        )
        resume_file = SimpleUploadedFile("eve_resume.pdf", pdf_bytes, content_type="application/pdf")
        apply_res = self.client.post(
            reverse("recruitment:candidate_job_apply", args=[pub_job.pk]),
            {"resume_file": resume_file, "cover_note": "Excited to contribute."},
        )
        app = JobApplication.objects.get(job=pub_job, candidate_profile__user=self.cand_user)
        self.assertRedirects(
            apply_res, reverse("recruitment:candidate_application_detail", args=[app.pk])
        )
        self.assertEqual(app.status, JobApplication.Status.APPLIED)
        self.assertEqual(app.skill_match_percent, 100.0)

        # Duplicate application prevented
        dup_file = SimpleUploadedFile("eve_resume2.pdf", pdf_bytes, content_type="application/pdf")
        dup_res = self.client.post(
            reverse("recruitment:candidate_job_apply", args=[pub_job.pk]),
            {"resume_file": dup_file},
            follow=True,
        )
        self.assertContains(dup_res, "already applied")
        self.assertEqual(JobApplication.objects.filter(job=pub_job).count(), 1)

        # Closed job application prevented
        closed_file = SimpleUploadedFile("eve_closed.pdf", pdf_bytes, content_type="application/pdf")
        closed_res = self.client.post(
            reverse("recruitment:candidate_job_apply", args=[closed_job.pk]),
            {"resume_file": closed_file},
            follow=True,
        )
        self.assertContains(closed_res, "closed")
        self.assertEqual(JobApplication.objects.filter(job=closed_job).count(), 0)

    def test_candidate_profile_editing_and_personal_resume_versions(self):
        self._login(self.cand_user.email)
        res = self.client.post(
            reverse("recruitment:candidate_profile_edit"),
            {
                "form_type": "profile",
                "full_name": "Eve Candidate Updated",
                "phone": "555-7777",
                "location": "Boston, MA",
                "professional_summary": "Python backend engineer.",
                "technical_skills_text": "Python, Django, MongoDB",
                "education_text": "B.S. Computer Science",
                "experience_text": "Backend Engineer (2022-2025)",
                "projects_text": "Recruitment analytics tool",
                "github_url": "https://github.com/evecand",
                "linkedin_url": "",
                "portfolio_url": "",
            },
        )
        self.assertRedirects(res, reverse("recruitment:candidate_profile_edit"))
        self.cand_user.refresh_from_db()
        self.assertEqual(self.cand_user.full_name, "Eve Candidate Updated")
        self.assertEqual(self.cand_user.candidate_personal_profile.completion_percentage(), 100)

        # Upload DOCX v1 and PDF v2
        docx_bytes = make_docx_bytes(["Eve Candidate", "Python, Django", "Experience", "Engineer at Co"])
        self.client.post(
            reverse("recruitment:candidate_profile_edit"),
            {
                "form_type": "resume",
                "file": SimpleUploadedFile("cv_v1.docx", docx_bytes),
            },
        )
        pdf_bytes = make_pdf_bytes("Eve Candidate\nPython Django MongoDB\nExperience\nSenior Engineer")
        self.client.post(
            reverse("recruitment:candidate_profile_edit"),
            {
                "form_type": "resume",
                "file": SimpleUploadedFile("cv_v2.pdf", pdf_bytes),
            },
        )
        resumes = ResumeDocument.objects.filter(
            personal_profile=self.cand_user.candidate_personal_profile,
            organization__isnull=True,
        ).order_by("version_number")
        self.assertEqual(resumes.count(), 2)
        self.assertFalse(resumes[0].is_current)
        self.assertTrue(resumes[1].is_current)
        self.assertEqual(resumes[1].version_number, 2)

    def test_invalid_oversized_and_bulk_resume_partial_failures(self):
        self._login(self.hr_a.email)

        valid_pdf = SimpleUploadedFile(
            "alice_import.pdf",
            make_pdf_bytes(
                "Alice Import\nalice.import@example.test\nhttps://github.com/aliceimport\n"
                "Skills\nPython Django Git\nExperience\nPython Dev 2023"
            ),
        )
        valid_docx = SimpleUploadedFile(
            "bob_import.docx",
            make_docx_bytes(
                ["Bob Import", "bob.import@example.test", "Skills", "JavaScript React", "Education", "B.S. IT"]
            ),
        )
        corrupted_pdf = SimpleUploadedFile("broken.pdf", b"%PDF-1.4\ncorrupted-not-valid-pdf")
        fake_exe = SimpleUploadedFile("malware.exe", b"MZexecutable")
        oversized = SimpleUploadedFile("huge.pdf", b"%PDF-" + (b"0" * (5 * 1024 * 1024 + 10)))

        res = self.client.post(
            reverse("recruitment:hr_bulk_resume_upload"),
            {"files": [valid_pdf, valid_docx, corrupted_pdf, fake_exe, oversized]},
        )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Alice Import")
        self.assertContains(res, "Bob Import")
        self.assertContains(res, "Failed")
        # Both valid candidates imported without creating User login accounts
        self.assertTrue(
            CandidateProfile.objects.filter(
                organization=self.org_a, email="alice.import@example.test", user__isnull=True
            ).exists()
        )
        self.assertTrue(
            CandidateProfile.objects.filter(
                organization=self.org_a, email="bob.import@example.test", user__isnull=True
            ).exists()
        )
        self.assertFalse(User.objects.filter(email="alice.import@example.test").exists())

        # Over 10 files rejected
        eleven_files = [
            SimpleUploadedFile(f"f{i}.pdf", make_pdf_bytes(f"Person {i}\np{i}@test.local"))
            for i in range(11)
        ]
        over_limit_res = self.client.post(
            reverse("recruitment:hr_bulk_resume_upload"),
            {"files": eleven_files},
        )
        self.assertContains(over_limit_res, "at most 10")

    def test_protected_resume_download_and_cross_access_prevention(self):
        pub_job = self._create_published_job()
        self._login(self.cand_user.email)
        pdf_bytes = make_pdf_bytes("Eve Candidate\neve.cand@example.test\nPython")
        self.client.post(
            reverse("recruitment:candidate_job_apply", args=[pub_job.pk]),
            {"resume_file": SimpleUploadedFile("eve_secret.pdf", pdf_bytes)},
        )
        resume = ResumeDocument.objects.get(organization=self.org_a)

        # Not exposed under public /media/
        self.assertEqual(self.client.get(f"/media/{resume.file.name}").status_code, 404)

        # Candidate owner can preview & download
        self.assertEqual(
            self.client.get(reverse("recruitment:resume_preview", args=[resume.pk])).status_code, 200
        )
        dl_res = self.client.get(reverse("recruitment:resume_download", args=[resume.pk]))
        self.assertEqual(dl_res.status_code, 200)
        self.assertEqual(dl_res["X-Content-Type-Options"], "nosniff")
        dl_res.close()

        # Other candidate denied
        self.client.logout()
        self._login(self.other_cand.email)
        self.assertEqual(
            self.client.get(reverse("recruitment:resume_download", args=[resume.pk])).status_code, 403
        )

        # Interviewer in same org denied
        self.client.logout()
        self._login(self.interviewer_a.email)
        self.assertEqual(
            self.client.get(reverse("recruitment:resume_download", args=[resume.pk])).status_code, 403
        )

        # HR in Org B denied
        self.client.logout()
        self._login(self.senior_b.email)
        self.assertEqual(
            self.client.get(reverse("recruitment:resume_download", args=[resume.pk])).status_code, 403
        )

        # HR in Org A allowed
        self.client.logout()
        self._login(self.hr_a.email)
        ok_dl = self.client.get(reverse("recruitment:resume_download", args=[resume.pk]))
        self.assertEqual(ok_dl.status_code, 200)
        ok_dl.close()

    def test_ats_transitions_shortlisting_and_reapplication_history_preservation(self):
        job1 = self._create_published_job(title="Backend Engineer I")
        job2 = self._create_published_job(title="Backend Engineer II")

        # Candidate applies to job1 with resume v1
        self._login(self.cand_user.email)
        self.client.post(
            reverse("recruitment:candidate_job_apply", args=[job1.pk]),
            {"resume_file": SimpleUploadedFile("cv_v1.pdf", make_pdf_bytes("Eve Candidate\nPython"))},
        )
        cp = CandidateProfile.objects.get(organization=self.org_a, user=self.cand_user)
        app1 = JobApplication.objects.get(job=job1, candidate_profile=cp)

        # HR moves app1 -> under_review -> shortlisted, and blocks invalid Phase 5/7 status
        self.client.logout()
        self._login(self.hr_a.email)
        self.client.post(
            reverse("recruitment:hr_application_status_update", args=[app1.pk]),
            {"status": JobApplication.Status.UNDER_REVIEW, "note": "Initial screen"},
        )
        self.client.post(
            reverse("recruitment:hr_shortlist_toggle", args=[app1.pk]),
        )
        app1.refresh_from_db()
        self.assertEqual(app1.status, JobApplication.Status.SHORTLISTED)
        self.assertTrue(app1.is_shortlisted)

        # Attempt invalid jumps (hired, selected, or direct ATS rejected bypassing Senior HR decision gate)
        for blocked_status in (
            JobApplication.Status.HIRED,
            JobApplication.Status.SELECTED,
            JobApplication.Status.REJECTED,
        ):
            self.client.post(
                reverse("recruitment:hr_application_status_update", args=[app1.pk]),
                {"status": blocked_status},
            )
            app1.refresh_from_db()
            self.assertEqual(app1.status, JobApplication.Status.SHORTLISTED)

        # HR adds confidential internal note
        self.client.post(
            reverse("recruitment:hr_candidate_add_note", args=[cp.pk]),
            {"content": "Confidential HR salary expectation note."},
        )

        # Candidate reapplies to job2 with new resume v2
        self.client.logout()
        self._login(self.cand_user.email)
        self.client.post(
            reverse("recruitment:candidate_job_apply", args=[job2.pk]),
            {"resume_file": SimpleUploadedFile("cv_v2.pdf", make_pdf_bytes("Eve Candidate\nPython Django"))},
        )
        app2 = JobApplication.objects.get(job=job2, candidate_profile=cp)

        # Historical app1, resume v1, internal note, and timeline events are all preserved!
        app1.refresh_from_db()
        self.assertEqual(app1.status, JobApplication.Status.SHORTLISTED)
        self.assertEqual(app1.resume_document.version_number, 1)
        self.assertEqual(app2.resume_document.version_number, 2)
        self.assertEqual(ResumeDocument.objects.filter(organization=self.org_a, candidate_profile=cp).count(), 2)
        events = CandidateTimelineEvent.objects.filter(organization=self.org_a, candidate_profile=cp)
        self.assertGreaterEqual(events.count(), 6)

        # Timeline events are immutable (instance save, bulk update, instance delete, bulk delete)
        first_event = events.first()
        with self.assertRaises(ValidationError):
            first_event.event_title = "Tampered"
            first_event.save()
        with self.assertRaises(ValidationError):
            CandidateTimelineEvent.objects.filter(pk=first_event.pk).update(event_title="Tampered")
        with self.assertRaises(ValidationError):
            first_event.delete()
        with self.assertRaises(ValidationError):
            CandidateTimelineEvent.objects.filter(pk=first_event.pk).delete()

        # Authorized erasure path succeeds when explicitly invoked
        erasure_candidate = CandidateProfile.objects.create(
            organization=self.org_a, full_name="Erase Me", email="erase@example.test"
        )
        temp_ev = CandidateTimelineEvent.objects.create(
            organization=self.org_a,
            candidate_profile=erasure_candidate,
            event_type=CandidateTimelineEvent.EventType.CANDIDATE_IMPORTED,
            event_title="Temp event",
        )
        CandidateTimelineEvent.objects.filter(pk=temp_ev.pk).authorized_erase()
        self.assertFalse(CandidateTimelineEvent.objects.filter(pk=temp_ev.pk).exists())

        # Candidate cannot see internal HR notes or confidential timeline event
        cand_detail_res = self.client.get(
            reverse("recruitment:candidate_application_detail", args=[app1.pk])
        )
        self.assertNotContains(cand_detail_res, "Confidential HR salary expectation note.")
        self.assertNotContains(cand_detail_res, "Internal HR note added")

        # Senior HR sees complete recruitment history and internal notes
        self.client.logout()
        self._login(self.senior_a.email)
        hr_detail_res = self.client.get(
            reverse("recruitment:hr_candidate_detail", args=[cp.pk])
        )
        self.assertContains(hr_detail_res, "Confidential HR salary expectation note.")
        self.assertContains(hr_detail_res, "Shortlisted for Backend Engineer I")
        self.assertContains(hr_detail_res, "Applied for Backend Engineer II")

    def test_cross_organization_isolation_and_interviewer_restrictions(self):
        job_a = self._create_published_job(org=self.org_a, owner=self.hr_a, title="Org A Job")
        job_b = self._create_published_job(org=self.org_b, owner=self.senior_b, title="Org B Job")

        # Candidate applies to BOTH organizations -> separate isolated CandidateProfiles
        self._login(self.cand_user.email)
        self.client.post(
            reverse("recruitment:candidate_job_apply", args=[job_a.pk]),
            {"resume_file": SimpleUploadedFile("a.pdf", make_pdf_bytes("Eve\nPython"))},
        )
        self.client.post(
            reverse("recruitment:candidate_job_apply", args=[job_b.pk]),
            {"resume_file": SimpleUploadedFile("b.pdf", make_pdf_bytes("Eve\nDjango"))},
        )
        cp_a = CandidateProfile.objects.get(organization=self.org_a, user=self.cand_user)
        cp_b = CandidateProfile.objects.get(organization=self.org_b, user=self.cand_user)
        self.assertNotEqual(cp_a.pk, cp_b.pk)

        # Add internal note in Org A
        InternalNote.objects.create(
            organization=self.org_a,
            candidate_profile=cp_a,
            author=self.hr_a,
            author_name=self.hr_a.full_name,
            content="Org A private evaluation note.",
        )

        # Org B Senior HR cannot view/edit/close Org A job or Org A candidate
        self.client.logout()
        self._login(self.senior_b.email)
        self.assertEqual(
            self.client.get(reverse("recruitment:hr_job_edit", args=[job_a.pk])).status_code, 404
        )
        self.assertEqual(
            self.client.post(reverse("recruitment:hr_job_close", args=[job_a.pk])).status_code, 404
        )
        self.assertEqual(
            self.client.get(reverse("recruitment:hr_candidate_detail", args=[cp_a.pk])).status_code, 404
        )
        # Org B candidate detail shows zero Org A notes
        org_b_detail = self.client.get(reverse("recruitment:hr_candidate_detail", args=[cp_b.pk]))
        self.assertEqual(org_b_detail.status_code, 200)
        self.assertNotContains(org_b_detail, "Org A private evaluation note.")

        # Interviewer blocked from unrestricted recruitment & candidate routes
        self.client.logout()
        self._login(self.interviewer_a.email)
        for url in [
            reverse("recruitment:hr_job_list"),
            reverse("recruitment:hr_applicant_list"),
            reverse("recruitment:hr_candidate_list"),
            reverse("recruitment:hr_candidate_detail", args=[cp_a.pk]),
            reverse("recruitment:hr_bulk_resume_upload"),
            reverse("recruitment:hr_candidate_compare"),
        ]:
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_dashboard_statistics_accuracy(self):
        job_pub = self._create_published_job(title="Published Role")
        Job.objects.create(
            organization=self.org_a,
            title="Draft Role",
            department="Eng",
            location="Remote",
            description="D",
            responsibilities="R",
            created_by=self.hr_a,
            status=Job.Status.DRAFT,
        )
        self._login(self.cand_user.email)
        self.client.post(
            reverse("recruitment:candidate_job_apply", args=[job_pub.pk]),
            {"resume_file": SimpleUploadedFile("cv.pdf", make_pdf_bytes("Eve Candidate\nPython"))},
        )
        app = JobApplication.objects.get(job=job_pub)
        app.status = JobApplication.Status.SHORTLISTED
        app.is_shortlisted = True
        app.save()

        # Candidate dashboard shows 1 application
        cand_dash = self.client.get(reverse("core:candidate_dashboard"))
        self.assertEqual(cand_dash.context["total_applications_count"], 1)

        # HR dashboard shows 1 active job (not draft), 1 total app, 0 under review, 1 shortlisted
        self.client.logout()
        self._login(self.hr_a.email)
        hr_dash = self.client.get(reverse("core:hr_dashboard"))
        self.assertEqual(hr_dash.status_code, 200)
        self.assertEqual(hr_dash.context["active_jobs_count"], 1)
        self.assertEqual(hr_dash.context["total_applications_count"], 1)
        self.assertEqual(hr_dash.context["under_review_count"], 0)
        self.assertEqual(hr_dash.context["shortlisted_count"], 1)
