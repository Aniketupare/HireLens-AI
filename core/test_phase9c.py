import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from accounts.models import Organization, OrganizationMembership, User
from core.storage import HireLensProtectedStorage, use_gridfs_storage
from interviews.decision_services import save_hiring_decision
from interviews.models import HiringDecision
from onboarding.models import JoiningDocument, OfferLetter
from onboarding.services import (
    approve_offer,
    initiate_onboarding,
    issue_offer,
    respond_to_offer,
    save_offer_draft,
    upload_joining_document_file,
)
from recruitment.models import CandidateProfile, Job, JobApplication, ResumeDocument
from recruitment.services import clone_personal_resume_for_org, save_personal_resume
from recruitment.tests import make_pdf_bytes


def make_png_bytes() -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (24, 24), color=(23, 43, 77))
    img.save(buf, format="PNG")
    return buf.getvalue()


class PhaseNineCGridFSAndDeploymentTests(TestCase):
    """Phase 9C tests for persistent GridFS storage, RBAC, versioning, erasure, migration, and prod config."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._temp_dir = tempfile.TemporaryDirectory()
        cls._override = override_settings(
            FILE_STORAGE_BACKEND="gridfs",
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
        connection.ensure_connection()
        connection.database["protected_files.files"].delete_many({})
        connection.database["protected_files.chunks"].delete_many({})
        connection.database["media_files.files"].delete_many({})
        connection.database["media_files.chunks"].delete_many({})

        self.pw = "Pass9C!2026"
        self.senior_a = User.objects.create_user("senior.a@gridfs.test", "Senior A", self.pw)
        self.senior_b = User.objects.create_user("senior.b@gridfs.test", "Senior B", self.pw)
        self.cand1 = User.objects.create_user("cand1@gridfs.test", "Candidate One", self.pw)
        self.cand2 = User.objects.create_user("cand2@gridfs.test", "Candidate Two", self.pw)

        logo_upload = SimpleUploadedFile("org_a_logo.png", make_png_bytes(), content_type="image/png")
        self.org_a = Organization.objects.create(
            name="Org Alpha",
            slug="org-alpha",
            company_email="hr@alpha.test",
            created_by=self.senior_a,
            logo=logo_upload,
        )
        self.org_b = Organization.objects.create(
            name="Org Beta",
            slug="org-beta",
            company_email="hr@beta.test",
            created_by=self.senior_b,
        )
        OrganizationMembership.objects.create(
            user=self.senior_a,
            organization=self.org_a,
            role=OrganizationMembership.Role.SENIOR_HR,
        )
        OrganizationMembership.objects.create(
            user=self.senior_b,
            organization=self.org_b,
            role=OrganizationMembership.Role.SENIOR_HR,
        )
        self.job_a = Job.objects.create(
            organization=self.org_a,
            created_by=self.senior_a,
            title="Cloud Platform Engineer",
            department="Platform",
            location="Remote",
            description="Build Django services with MongoDB.",
            responsibilities="Develop and test features.",
            required_skills=["Python", "Django", "MongoDB"],
            status=Job.Status.PUBLISHED,
        )

    def test_gridfs_logo_resumes_versions_and_cross_org_protection(self):
        # Org logo stored in GridFS media_files and served cleanly via org_logo_serve
        self.assertTrue(bool(self.org_a.logo))
        self.assertGreaterEqual(connection.database["media_files.files"].count_documents({}), 1)
        logo_resp = self.client.get(self.org_a.logo.url)
        self.assertEqual(logo_resp.status_code, 200)
        self.assertEqual(logo_resp["Content-Type"], "image/png")
        self.assertEqual(logo_resp["X-Content-Type-Options"], "nosniff")

        # Attempting to read non-logo path or protected path via org_logo_serve fails cleanly
        bad_logo = self.client.get("/accounts/org-logo/resumes/secret.pdf")
        self.assertEqual(bad_logo.status_code, 404)

        # Resume v1 & v2 preserved in GridFS protected_files with zero unrestricted public URL
        r1_bytes = make_pdf_bytes("Candidate One Resume V1 Python Django")
        r2_bytes = make_pdf_bytes("Candidate One Resume V2 Python Django MongoDB")
        r1, dup1 = save_personal_resume(
            self.cand1, SimpleUploadedFile("cv_v1.pdf", r1_bytes, content_type="application/pdf")
        )
        r2, dup2 = save_personal_resume(
            self.cand1, SimpleUploadedFile("cv_v2.pdf", r2_bytes, content_type="application/pdf")
        )
        self.assertFalse(dup1)
        self.assertFalse(dup2)
        self.assertEqual(r1.version_number, 1)
        self.assertEqual(r2.version_number, 2)
        self.assertGreaterEqual(
            connection.database["protected_files.files"].count_documents({}), 2
        )
        with self.assertRaises(NotImplementedError):
            _ = HireLensProtectedStorage().url(r2.file.name)

        # Both personal versions stay downloadable by owner and blocked for other users / Org B HR
        c = Client()
        c.login(email=self.cand1.email, password=self.pw)
        dl1 = c.get(reverse("recruitment:resume_download", args=[r1.pk]))
        dl2 = c.get(reverse("recruitment:resume_download", args=[r2.pk]))
        self.assertEqual(dl1.status_code, 200)
        self.assertEqual(b"".join(dl1.streaming_content), r1_bytes)
        self.assertEqual(dl2.status_code, 200)
        self.assertEqual(b"".join(dl2.streaming_content), r2_bytes)

        c.logout()
        c.login(email=self.cand2.email, password=self.pw)
        self.assertEqual(c.get(reverse("recruitment:resume_download", args=[r2.pk])).status_code, 403)
        c.logout()
        c.login(email=self.senior_b.email, password=self.pw)
        self.assertEqual(c.get(reverse("recruitment:resume_download", args=[r2.pk])).status_code, 403)

    def test_persistent_offer_pdf_and_joining_replacement_history_and_erasure(self):
        cp_a = CandidateProfile.objects.create(
            organization=self.org_a,
            user=self.cand1,
            full_name="Candidate One",
            email=self.cand1.email,
            technical_skills=["Python", "Django", "MongoDB"],
        )
        r_personal, _ = save_personal_resume(
            self.cand1,
            SimpleUploadedFile(
                "cand1.pdf", make_pdf_bytes("Candidate One Resume"), content_type="application/pdf"
            ),
        )
        r_org, _ = clone_personal_resume_for_org(
            personal_resume=r_personal,
            organization=self.org_a,
            candidate_profile=cp_a,
            uploaded_by=self.cand1,
        )
        app_a = JobApplication.objects.create(
            organization=self.org_a,
            job=self.job_a,
            candidate_profile=cp_a,
            resume_document=r_org,
            status=JobApplication.Status.SELECTED,
        )
        save_hiring_decision(
            application=app_a,
            decision=HiringDecision.Decision.SELECTED,
            decision_reason="Strong technical review.",
            actor=self.senior_a,
            actor_role=OrganizationMembership.Role.SENIOR_HR,
            action="approve",
        )

        # Draft, approve & issue Offer PDF in GridFS with org logo read from GridFS stream
        today = timezone.localdate()
        offer = save_offer_draft(
            application=app_a,
            actor=self.senior_a,
            actor_role=OrganizationMembership.Role.SENIOR_HR,
            job_title=self.job_a.title,
            department="Platform",
            employment_type=Job.EmploymentType.FULL_TIME,
            work_location="Remote",
            compensation_amount=135000,
            currency=OfferLetter.Currency.USD,
            compensation_period=OfferLetter.CompensationPeriod.ANNUAL,
            compensation_notes="",
            joining_date=today + timedelta(days=20),
            expiry_date=today + timedelta(days=7),
            reporting_manager="Senior A",
            terms_and_conditions="GridFS persistence verification offer.",
        )
        approve_offer(offer=offer, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)
        offer = issue_offer(offer=offer, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR)
        with offer.pdf_file.open("rb") as fh:
            issued_pdf_bytes = fh.read()
        self.assertTrue(issued_pdf_bytes.startswith(b"%PDF"))

        # Mutate org name after issuance; GridFS PDF stays immutable
        self.org_a.name = "Org Alpha Renamed"
        self.org_a.save()
        c = Client()
        c.login(email=self.cand1.email, password=self.pw)
        pdf_resp = c.get(reverse("onboarding:offer_pdf_download", args=[offer.pk]))
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(b"".join(pdf_resp.streaming_content), issued_pdf_bytes)

        # Cross-org Senior HR B cannot download Org A Offer PDF (scoped 404 prevents tenant enumeration)
        c.logout()
        c.login(email=self.senior_b.email, password=self.pw)
        self.assertIn(
            c.get(reverse("onboarding:offer_pdf_download", args=[offer.pk])).status_code,
            (403, 404),
        )

        # Accept offer -> Initiate onboarding -> Upload & replace joining doc preserving v1 in GridFS
        respond_to_offer(offer=offer, candidate_user=self.cand1, response_choice="accept")
        onboarding = initiate_onboarding(
            offer=offer, actor=self.senior_a, actor_role=OrganizationMembership.Role.SENIOR_HR
        )
        jdoc = onboarding.documents.first()
        doc_v1 = make_pdf_bytes("Degree v1 Demo")
        doc_v2 = make_pdf_bytes("Degree v2 Replacement Demo")
        upload_joining_document_file(
            doc=jdoc,
            uploaded_file=SimpleUploadedFile("deg_v1.pdf", doc_v1, content_type="application/pdf"),
            candidate_user=self.cand1,
        )
        jdoc.refresh_from_db()
        v1_storage_name = jdoc.file.name
        upload_joining_document_file(
            doc=jdoc,
            uploaded_file=SimpleUploadedFile("deg_v2.pdf", doc_v2, content_type="application/pdf"),
            candidate_user=self.cand1,
        )
        jdoc.refresh_from_db()
        self.assertEqual(jdoc.version_number, 2)
        self.assertEqual(len(jdoc.version_history), 1)
        self.assertEqual(jdoc.version_history[0]["storage_name"], v1_storage_name)
        self.assertTrue(HireLensProtectedStorage().exists(v1_storage_name))

        # Data exports include replacement history safely without errors
        c.logout()
        c.login(email=self.cand1.email, password=self.pw)
        cand_export = json.loads(c.get(reverse("recruitment:candidate_data_export")).content)
        exported_jd = cand_export["applications"][0]["onboarding"]["joining_documents"]
        self.assertTrue(any(d.get("version_number") == 2 and len(d.get("version_history", [])) == 1 for d in exported_jd))

        # Create Org B candidate + resume in GridFS to prove erasure stays isolated to Org A
        cp_b = CandidateProfile.objects.create(
            organization=self.org_b,
            user=self.cand1,
            full_name="Candidate One",
            email=self.cand1.email,
        )
        r_org_b, _ = clone_personal_resume_for_org(
            personal_resume=r_personal,
            organization=self.org_b,
            candidate_profile=cp_b,
            uploaded_by=self.cand1,
        )

        # Authorized erasure removes ALL Org A GridFS files (org resume, offer PDF, joining doc v1 & v2)
        c.logout()
        c.login(email=self.senior_a.email, password=self.pw)
        erase_resp = c.post(
            reverse("recruitment:hr_candidate_erase", args=[cp_a.pk]),
            {"confirm_erasure": self.cand1.email},
        )
        self.assertEqual(erase_resp.status_code, 302)
        storage = HireLensProtectedStorage()
        self.assertFalse(storage.exists(r_org.file.name))
        self.assertFalse(storage.exists(offer.pdf_file.name))
        self.assertFalse(storage.exists(v1_storage_name))
        self.assertFalse(storage.exists(jdoc.file.name))
        # Candidate personal resume and Org B resume remain intact in GridFS
        self.assertTrue(storage.exists(r_personal.file.name))
        self.assertTrue(storage.exists(r_org_b.file.name))

    def test_migrate_local_files_to_gridfs_verifies_checksum_and_preserves_sources(self):
        # Create a resume using local storage first, then verify migrate_local_files_to_gridfs copies safely
        with override_settings(FILE_STORAGE_BACKEND="local"):
            local_pdf = make_pdf_bytes("Local Source Resume")
            r_local, _ = save_personal_resume(
                self.cand2,
                SimpleUploadedFile("local_cv.pdf", local_pdf, content_type="application/pdf"),
            )
            local_path = Path(self._temp_dir.name) / "protected" / r_local.file.name
            self.assertTrue(local_path.is_file())

        storage = HireLensProtectedStorage()
        self.assertFalse(storage.exists(r_local.file.name))

        # Dry-run leaves GridFS untouched
        call_command("migrate_local_files_to_gridfs", dry_run=True)
        self.assertFalse(storage.exists(r_local.file.name))

        # Default copy writes & verifies SHA-256 while preserving local source file
        call_command("migrate_local_files_to_gridfs")
        self.assertTrue(storage.exists(r_local.file.name))
        self.assertTrue(local_path.is_file())
        with storage.open(r_local.file.name, "rb") as gfh:
            self.assertEqual(hashlib.sha256(gfh.read()).hexdigest(), hashlib.sha256(local_pdf).hexdigest())

        # Refuses cleanup without explicit --yes-i-verified flag
        call_command("migrate_local_files_to_gridfs", delete_verified_sources=True)
        self.assertTrue(local_path.is_file())

    def test_production_settings_guards_and_safe_error_pages(self):
        # Verify production settings enforcement cleanly in isolated subprocesses
        def _probe_settings(extra_env: dict[str, str]) -> subprocess.CompletedProcess:
            env = dict(os.environ)
            env.update(extra_env)
            return subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import django; django.setup(); from core.storage import use_gridfs_storage; print('GRIDFS=', use_gridfs_storage())",
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )

        # Reject localhost DB fallback when DEBUG=False
        bad_db = _probe_settings(
            {
                "DJANGO_SETTINGS_MODULE": "hirelens.settings",
                "DJANGO_DEBUG": "False",
                "DJANGO_SECRET_KEY": "prod-test-strong-secret-key-at-least-32-chars",
                "DJANGO_ALLOWED_HOSTS": "hirelens.onrender.com",
                "CSRF_TRUSTED_ORIGINS": "https://hirelens.onrender.com",
                "MONGODB_URI": "mongodb://localhost:27017/",
            }
        )
        self.assertNotEqual(bad_db.returncode, 0)

        # Reject wildcard ALLOWED_HOSTS when DEBUG=False
        bad_host = _probe_settings(
            {
                "DJANGO_SETTINGS_MODULE": "hirelens.settings",
                "DJANGO_DEBUG": "False",
                "DJANGO_SECRET_KEY": "prod-test-strong-secret-key-at-least-32-chars",
                "DJANGO_ALLOWED_HOSTS": "*",
                "CSRF_TRUSTED_ORIGINS": "https://hirelens.onrender.com",
                "MONGODB_URI": "mongodb+srv://demo:demo@cluster.example.mongodb.net/?retryWrites=true",
            }
        )
        self.assertNotEqual(bad_host.returncode, 0)

        # Valid prod config passes and automatically enables GridFS for FILE_STORAGE_BACKEND='auto'
        good_prod = _probe_settings(
            {
                "DJANGO_SETTINGS_MODULE": "hirelens.settings",
                "DJANGO_DEBUG": "False",
                "DJANGO_SECRET_KEY": "prod-test-strong-secret-key-at-least-32-chars",
                "DJANGO_ALLOWED_HOSTS": "hirelens.onrender.com",
                "CSRF_TRUSTED_ORIGINS": "https://hirelens.onrender.com",
                "MONGODB_URI": "mongodb+srv://demo:demo@cluster.example.mongodb.net/?retryWrites=true",
                "FILE_STORAGE_BACKEND": "auto",
            }
        )
        self.assertEqual(good_prod.returncode, 0, good_prod.stderr)
        self.assertIn("GRIDFS= True", good_prod.stdout)

        # Safe error pages render cleanly without exposing internals
        self.assertTrue(use_gridfs_storage())
        resp_404 = self.client.get("/nonexistent-page-check-9c/")
        self.assertEqual(resp_404.status_code, 404)
        self.assertContains(resp_404, "Page Not Found", status_code=404)

    def test_ensure_super_admin_idempotent_bootstrap(self):
        # Creates a Super Admin only when none exists and env vars are provided
        os.environ["BOOTSTRAP_ADMIN_EMAIL"] = "boot.admin@hirelens.test"
        os.environ["BOOTSTRAP_ADMIN_PASSWORD"] = "BootAdmin!2026"
        try:
            call_command("ensure_super_admin")
            admin_user = User.objects.filter(email="boot.admin@hirelens.test").first()
            self.assertIsNotNone(admin_user)
            self.assertTrue(admin_user.is_super_admin)

            # Second call is a safe idempotent no-op even with a different email
            os.environ["BOOTSTRAP_ADMIN_EMAIL"] = "second.admin@hirelens.test"
            call_command("ensure_super_admin")
            self.assertFalse(User.objects.filter(email="second.admin@hirelens.test").exists())
        finally:
            os.environ.pop("BOOTSTRAP_ADMIN_EMAIL", None)
            os.environ.pop("BOOTSTRAP_ADMIN_PASSWORD", None)
