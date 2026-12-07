from unittest.mock import MagicMock, patch

from django.test import Client, TestCase
from django.urls import reverse

from accounts.models import Organization, OrganizationMembership, User
from github_analyzer.analyzer import (
    MAX_SOURCE_FILE_BYTES,
    analyze_non_python_source,
    analyze_python_source,
    inspect_manifest_dependencies,
    normalize_github_username,
)
from github_analyzer.models import GitHubAnalysis
from github_analyzer.services import GitHubNotFoundError, GitHubRateLimitError, run_github_analysis
from recruitment.models import CandidateProfile, CandidateTimelineEvent


class FakeGitHubClient:
    """In-memory mock of GitHubClient for deterministic offline tests."""

    def __init__(self, *, user_data=None, repos=None, trees=None, files=None, languages=None, commits=None, raise_on_user=None):
        self.user_data = user_data or {
            "login": "alexdev",
            "html_url": "https://github.com/alexdev",
            "name": "Alex Dev",
            "avatar_url": "https://avatars.githubusercontent.com/u/1?v=4",
            "bio": "Python and web developer",
            "public_repos": 2,
            "created_at": "2020-01-15T10:00:00Z",
        }
        self.repos = repos if repos is not None else []
        self.trees = trees or {}
        self.files = files or {}
        self.languages = languages or {}
        self.commits = commits or {}
        self.raise_on_user = raise_on_user
        self.calls = []

    def get_user(self, username):
        self.calls.append(("get_user", username))
        if self.raise_on_user:
            raise self.raise_on_user
        return self.user_data

    def list_public_repos(self, username):
        self.calls.append(("list_public_repos", username))
        return self.repos

    def get_repo_languages(self, owner, repo_name):
        return self.languages.get(repo_name, {})

    def get_recent_commits_count(self, owner, repo_name, since_iso):
        return self.commits.get(repo_name, 0)

    def get_repo_tree(self, owner, repo_name, branch):
        return self.trees.get(repo_name, [])

    def get_raw_file(self, owner, repo_name, file_path):
        return self.files.get((repo_name, file_path))


class GitHubAnalyzerStaticTests(TestCase):
    """Unit tests for URL normalization, AST/Radon static analysis, and manifest parsing."""

    def test_username_and_url_normalization(self):
        self.assertEqual(normalize_github_username("octocat"), ("octocat", "https://github.com/octocat"))
        self.assertEqual(normalize_github_username("@octocat"), ("octocat", "https://github.com/octocat"))
        self.assertEqual(
            normalize_github_username("https://www.github.com/octocat/?tab=repositories"),
            ("octocat", "https://github.com/octocat"),
        )
        self.assertEqual(normalize_github_username(""), ("", ""))
        for bad in ["https://gitlab.com/octocat", "https://github.com/settings", "bad user", "-leading"]:
            with self.assertRaises(ValueError):
                normalize_github_username(bad)

    def test_python_ast_radon_and_non_python_structural_separation(self):
        py_code = (
            '"""Sample module."""\n'
            "def compute(x: int) -> int:\n"
            '    """Double positive values."""\n'
            "    if x > 0:\n"
            "        return x * 2\n"
            "    return 0\n"
        )
        py_res = analyze_python_source(py_code, "app/calc.py")
        self.assertTrue(py_res["syntax_valid"])
        self.assertEqual(py_res["functions"], 1)
        self.assertEqual(py_res["classes"], 0)
        self.assertIsNotNone(py_res["avg_complexity"])
        self.assertIsNotNone(py_res["maintainability_index"])
        self.assertEqual(py_res["docstrings_present"], 2)

        bad_py = analyze_python_source("def broken(:\n    pass\n", "app/broken.py")
        self.assertFalse(bad_py["syntax_valid"])

        js_res = analyze_non_python_source("export const x = 1;\n\nconsole.log(x);\n", "JavaScript", "web/index.js")
        self.assertEqual(js_res["language"], "JavaScript")
        self.assertEqual(js_res["loc"], 3)
        self.assertEqual(js_res["non_empty_lines"], 2)
        self.assertNotIn("avg_complexity", js_res)
        self.assertNotIn("maintainability_index", js_res)

    def test_manifest_dependency_inspection(self):
        reqs = "Django==6.1.4\npymongo==4.20.2\npandas>=2.0\n"
        detected = inspect_manifest_dependencies("requirements.txt", reqs)
        self.assertIn("Django", detected)
        self.assertIn("MongoDB", detected)
        self.assertIn("Pandas", detected)

        pkg_json = '{"dependencies": {"react": "^19.0.0", "express": "^5.0.0"}}'
        js_detected = inspect_manifest_dependencies("package.json", pkg_json)
        self.assertIn("React", js_detected)
        self.assertIn("Express", js_detected)


class GitHubAnalyzerIntegrationTests(TestCase):
    """Integration tests for GitHub analysis, limits, skill verification, and RBAC."""

    def setUp(self):
        self.client = Client()
        self.password = "Phase4Pass!2026"

        self.hr_a = User.objects.create_user(
            email="hr_a@orga.test", full_name="Alice HR", password=self.password
        )
        self.org_a = Organization.objects.create(
            name="Org Alpha", company_email="hr@orga.test", created_by=self.hr_a
        )
        OrganizationMembership.objects.create(
            user=self.hr_a, organization=self.org_a, role=OrganizationMembership.Role.HR
        )

        self.interviewer_a = User.objects.create_user(
            email="int_a@orga.test", full_name="Carl Int", password=self.password
        )
        OrganizationMembership.objects.create(
            user=self.interviewer_a, organization=self.org_a, role=OrganizationMembership.Role.INTERVIEWER
        )

        self.hr_b = User.objects.create_user(
            email="hr_b@orgb.test", full_name="Bob HR B", password=self.password
        )
        self.org_b = Organization.objects.create(
            name="Org Beta", company_email="hr@orgb.test", created_by=self.hr_b
        )
        OrganizationMembership.objects.create(
            user=self.hr_b, organization=self.org_b, role=OrganizationMembership.Role.SENIOR_HR
        )

        self.cand_user = User.objects.create_user(
            email="alex@candidate.test", full_name="Alex Dev", password=self.password
        )
        self.cand_a = CandidateProfile.objects.create(
            organization=self.org_a,
            user=self.cand_user,
            full_name="Alex Dev",
            email="alex@candidate.test",
            technical_skills=["Python", "JS", "Mongo", "Django", "Rust"],
            github_url="https://github.com/alexdev",
        )

    def _login(self, email):
        return self.client.post(
            reverse("accounts:login"),
            {"email": email, "password": self.password},
        )

    def test_full_analysis_aliases_limits_cooldown_and_timeline(self):
        # Create 12 repos (2 forks, 10 originals) + oversized file >100KB to verify limits
        repos = [
            {
                "name": "api-service",
                "html_url": "https://github.com/alexdev/api-service",
                "description": "Backend API",
                "language": "Python",
                "fork": False,
                "archived": False,
                "default_branch": "main",
                "created_at": "2024-01-01T00:00:00Z",
                "updated_at": "2026-11-01T00:00:00Z",
                "pushed_at": "2026-11-20T00:00:00Z",
            },
            {
                "name": "forked-ui",
                "html_url": "https://github.com/alexdev/forked-ui",
                "description": "Forked frontend",
                "language": "JavaScript",
                "fork": True,
                "archived": False,
                "default_branch": "main",
                "pushed_at": "2026-12-01T00:00:00Z",
            },
        ]
        for i in range(10):
            repos.append(
                {
                    "name": f"extra-repo-{i}",
                    "html_url": f"https://github.com/alexdev/extra-repo-{i}",
                    "language": "Python",
                    "fork": False,
                    "archived": False,
                    "default_branch": "main",
                    "pushed_at": f"2026-10-0{i % 9 + 1}T00:00:00Z",
                }
            )

        fake_client = FakeGitHubClient(
            repos=repos,
            languages={
                "api-service": {"Python": 5000, "HTML": 500},
                "forked-ui": {"JavaScript": 3000},
            },
            commits={"api-service": 8, "forked-ui": 1},
            trees={
                "api-service": [
                    {"path": "README.md", "type": "blob", "size": 400},
                    {"path": "requirements.txt", "type": "blob", "size": 120},
                    {"path": "app.py", "type": "blob", "size": 300},
                    {"path": "tests/test_app.py", "type": "blob", "size": 250},
                    {"path": "huge.py", "type": "blob", "size": MAX_SOURCE_FILE_BYTES + 100},
                ],
                "forked-ui": [
                    {"path": "index.js", "type": "blob", "size": 200},
                ],
            },
            files={
                ("api-service", "README.md"): "# API Service\nBuilt with Django and MongoDB.",
                ("api-service", "requirements.txt"): "Django==6.1.4\npymongo==4.20.2\n",
                ("api-service", "app.py"): '"""App."""\ndef hello():\n    return "hi"\n',
                ("api-service", "tests/test_app.py"): "def test_ok():\n    assert True\n",
                ("forked-ui", "index.js"): "console.log('hi');\n",
            },
        )

        analysis, used_cache = run_github_analysis(
            organization=self.org_a,
            candidate_profile=self.cand_a,
            triggered_by=self.hr_a,
            client=fake_client,
        )
        self.assertFalse(used_cache)
        self.assertEqual(analysis.availability_status, GitHubAnalysis.AvailabilityStatus.ANALYZED)
        # Max 10 repos enforced, prioritizing non-forks over forks
        self.assertEqual(len(analysis.repositories), 10)
        self.assertEqual(analysis.coverage_limitations["original_repos_count"], 10)
        self.assertEqual(analysis.coverage_limitations["fork_repos_count"], 0)
        # Oversized huge.py skipped; 2 valid Python files analyzed
        self.assertEqual(analysis.code_quality_summary["python_file_count"], 2)
        self.assertEqual(
            analysis.code_quality_summary["measured_test_coverage"],
            "Not measured (static analysis only)",
        )

        # Check resume skill verification labels & aliases
        by_skill = {row["skill"]: row for row in analysis.skill_verification}
        self.assertEqual(by_skill["Python"]["evidence_status"], "Repository evidence found")
        self.assertEqual(by_skill["Django"]["evidence_status"], "Partial evidence")
        self.assertEqual(by_skill["Mongo"]["evidence_status"], "Partial evidence")
        self.assertEqual(by_skill["Rust"]["evidence_status"], "Not verified")
        self.assertIn("does not indicate dishonesty", by_skill["Rust"]["explanation"])

        # Coverage numerator/denominator (1 / 5 = 20.0%)
        self.assertEqual(analysis.skill_coverage["numerator"], 1)
        self.assertEqual(analysis.skill_coverage["denominator"], 5)
        self.assertEqual(analysis.skill_coverage["percentage"], 20.0)

        # Timeline event created
        self.assertTrue(
            CandidateTimelineEvent.objects.filter(
                organization=self.org_a,
                candidate_profile=self.cand_a,
                event_type=CandidateTimelineEvent.EventType.GITHUB_ANALYZED,
            ).exists()
        )

        # Second call within cooldown returns cached analysis without calling GitHub API
        fake_client.calls.clear()
        cached_analysis, used_cache_2 = run_github_analysis(
            organization=self.org_a,
            candidate_profile=self.cand_a,
            triggered_by=self.hr_a,
            client=fake_client,
        )
        self.assertTrue(used_cache_2)
        self.assertEqual(cached_analysis.pk, analysis.pk)
        self.assertEqual(fake_client.calls, [])

    def test_missing_not_found_empty_and_rate_limited_handled_neutrally(self):
        # Missing username
        cand_no_gh = CandidateProfile.objects.create(
            organization=self.org_a,
            full_name="No GitHub Candidate",
            email="nogh@example.test",
            technical_skills=["Python"],
        )
        a1, _ = run_github_analysis(
            organization=self.org_a,
            candidate_profile=cand_no_gh,
            triggered_by=self.hr_a,
        )
        self.assertEqual(a1.availability_status, GitHubAnalysis.AvailabilityStatus.NO_USERNAME)
        self.assertEqual(a1.skill_coverage["display_value"], "N/A")
        self.assertEqual(a1.skill_verification[0]["evidence_status"], "Analysis unavailable")

        # 404 Not Found
        a2, _ = run_github_analysis(
            organization=self.org_a,
            candidate_profile=self.cand_a,
            triggered_by=self.hr_a,
            client=FakeGitHubClient(raise_on_user=GitHubNotFoundError("not found")),
            respect_cooldown=False,
        )
        self.assertEqual(a2.availability_status, GitHubAnalysis.AvailabilityStatus.NOT_FOUND)
        self.assertEqual(a2.skill_coverage["display_value"], "N/A")

        # Empty public repos
        a3, _ = run_github_analysis(
            organization=self.org_a,
            candidate_profile=self.cand_a,
            triggered_by=self.hr_a,
            client=FakeGitHubClient(repos=[]),
            respect_cooldown=False,
        )
        self.assertEqual(a3.availability_status, GitHubAnalysis.AvailabilityStatus.NO_PUBLIC_REPOS)
        self.assertEqual(a3.skill_coverage["display_value"], "N/A")

        # Rate limited
        a4, _ = run_github_analysis(
            organization=self.org_a,
            candidate_profile=self.cand_a,
            triggered_by=self.hr_a,
            client=FakeGitHubClient(raise_on_user=GitHubRateLimitError("Rate limit exceeded")),
            respect_cooldown=False,
        )
        self.assertEqual(a4.availability_status, GitHubAnalysis.AvailabilityStatus.RATE_LIMITED)
        self.assertEqual(a4.skill_coverage["display_value"], "N/A")

    def test_rbac_and_multi_tenant_isolation_on_github_views(self):
        # Org A HR triggers via mocked GitHubClient
        self._login(self.hr_a.email)
        with patch("github_analyzer.services.GitHubClient", return_value=FakeGitHubClient(repos=[])):
            res = self.client.post(
                reverse("github_analyzer:hr_trigger_github_analysis", args=[self.cand_a.pk]),
                {"github_input": "alexdev"},
            )
            self.assertRedirects(
                res, reverse("github_analyzer:hr_github_report", args=[self.cand_a.pk])
            )

        # Org B Senior HR gets 404 on Org A candidate's GitHub report and trigger
        self.client.logout()
        self._login(self.hr_b.email)
        self.assertEqual(
            self.client.get(reverse("github_analyzer:hr_github_report", args=[self.cand_a.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                reverse("github_analyzer:hr_trigger_github_analysis", args=[self.cand_a.pk]),
                {"github_input": "alexdev"},
            ).status_code,
            404,
        )

        # Interviewer gets 403 on HR GitHub endpoints
        self.client.logout()
        self._login(self.interviewer_a.email)
        self.assertEqual(
            self.client.get(reverse("github_analyzer:hr_github_report", args=[self.cand_a.pk])).status_code,
            403,
        )

        # Candidate cannot access HR endpoint (403) but can trigger/view their own personal report
        self.client.logout()
        self._login(self.cand_user.email)
        self.assertEqual(
            self.client.get(reverse("github_analyzer:hr_github_report", args=[self.cand_a.pk])).status_code,
            403,
        )
        with patch("github_analyzer.services.GitHubClient", return_value=FakeGitHubClient(repos=[])):
            cand_res = self.client.post(
                reverse("github_analyzer:candidate_trigger_github_analysis"),
                {"github_input": "https://github.com/alexdev"},
            )
            self.assertRedirects(cand_res, reverse("github_analyzer:candidate_github_report"))
        self.assertTrue(
            GitHubAnalysis.objects.filter(
                personal_profile=self.cand_user.candidate_personal_profile,
                organization__isnull=True,
            ).exists()
        )

    def test_previous_github_reports_preserved_and_viewable(self):
        first, _ = run_github_analysis(
            organization=self.org_a,
            candidate_profile=self.cand_a,
            triggered_by=self.hr_a,
            client=FakeGitHubClient(repos=[]),
            respect_cooldown=False,
        )
        second, _ = run_github_analysis(
            organization=self.org_a,
            candidate_profile=self.cand_a,
            triggered_by=self.hr_a,
            client=FakeGitHubClient(raise_on_user=GitHubRateLimitError("Limited")),
            respect_cooldown=False,
        )
        self._login(self.hr_a.email)
        res = self.client.get(
            reverse("github_analyzer:hr_github_report", args=[self.cand_a.pk]),
            {"report": str(first.pk)},
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.context["analysis"].pk, first.pk)
        self.assertEqual(len(res.context["history"]), 2)
        self.assertContains(res, "Saved GitHub Analysis History (2)")
        self.assertNotEqual(first.pk, second.pk)
