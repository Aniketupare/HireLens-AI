from types import SimpleNamespace

from django.contrib.auth.models import AnonymousUser
from django.core.paginator import Paginator
from django.template.loader import render_to_string
from django.test import Client, RequestFactory, SimpleTestCase
from django.urls import reverse

from core.context_processors import workspace_context


class PhaseOneSmokeTests(SimpleTestCase):
    """Smoke tests verifying initial URL routing, template rendering, and health check."""

    def test_health_endpoint_returns_ok(self):
        client = Client()
        response = client.get(reverse("core:health"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "service": "hirelens-ai"})

    def test_home_page_renders(self):
        client = Client()
        response = client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "HireLens AI")


class UIRedesignRegressionTests(SimpleTestCase):
    """Verify public/app shell separation, sidebar grouping context, and password toggle wiring."""

    def test_public_pages_render_clean_shell_without_sidebar(self):
        client = Client()
        for url_name in ("core:home", "accounts:login", "accounts:register_candidate", "accounts:register_organization"):
            response = client.get(reverse(url_name))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, 'class="public-shell"')
            self.assertNotContains(response, 'class="app-sidebar"')
            self.assertContains(response, "js/main.js")

    def test_workspace_context_maps_nav_groups(self):
        factory = RequestFactory()
        cases = {
            "hr_dashboard": "overview",
            "hr_job_list": "recruitment",
            "hr_interview_calendar": "interviews",
            "hr_ai_assistant": "ai",
            "hr_offer_detail": "hiring",
            "team_management": "settings",
            "notifications_list": "account",
        }
        for url_name, expected_group in cases.items():
            req = factory.get("/")
            req.user = AnonymousUser()
            req.resolver_match = SimpleNamespace(url_name=url_name)
            ctx = workspace_context(req)
            self.assertEqual(ctx["nav_group"], expected_group)

    def test_candidate_detail_template_contains_eight_accessible_tabs(self):
        html = render_to_string(
            "recruitment/hr_candidate_detail.html",
            {
                "candidate": SimpleNamespace(
                    pk="6b1800000000000000000001",
                    full_name="Synthetic Candidate",
                    email="syn@example.com",
                    phone="",
                    location="",
                    needs_manual_confirmation=False,
                    fields_requiring_confirmation=[],
                    get_source_display="Portal",
                    professional_summary="",
                    github_url="",
                    linkedin_url="",
                    portfolio_url="",
                    technical_skills=[],
                    experience=[],
                    education=[],
                    projects=[],
                    organization=SimpleNamespace(name="Demo Org"),
                ),
                "is_senior_hr": False,
                "applications": [],
                "resumes": [],
                "timeline_page": Paginator([], 10).page(1),
                "candidate_interviews": [],
                "candidate_decisions": [],
                "candidate_clarifications": [],
                "candidate_feedbacks": [],
                "candidate_appeals": [],
                "candidate_offers": [],
                "candidate_onboardings": [],
                "internal_notes": [],
                "note_form": {"content": ""},
                "resume_upload_form": {"file": ""},
                "github_form": {"github_input": ""},
                "talent_pool_form": [],
                "event_type_choices": [],
                "timeline_q": "",
                "event_type_filter": "",
            },
        )
        self.assertIn('role="tablist"', html)
        self.assertEqual(html.count('role="tab"'), 8)
        self.assertEqual(html.count('role="tabpanel"'), 8)
        self.assertIn('hidden="until-found"', html)
