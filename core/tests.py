from django.test import Client, SimpleTestCase
from django.urls import reverse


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
