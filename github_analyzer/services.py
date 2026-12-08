from datetime import timedelta
from pathlib import Path

import requests
from django.conf import settings
from django.utils import timezone

from recruitment.models import CandidateTimelineEvent, ResumeDocument
from recruitment.services import record_timeline_event

from .analyzer import (
    MAX_SOURCE_FILE_BYTES,
    SOURCE_LANGUAGE_BY_EXT,
    analyze_non_python_source,
    analyze_python_source,
    inspect_manifest_dependencies,
    inspect_readme_technologies,
    is_manifest_path,
    is_readme_path,
    is_test_file_path,
    normalize_github_username,
    normalize_skill_key,
    verify_resume_skills,
)
from .models import GitHubAnalysis

MAX_REPOS_PER_ANALYSIS = 10
MAX_SOURCE_FILES_TOTAL = 20


class GitHubRateLimitError(Exception):
    """Raised when GitHub REST API rate limit is exceeded."""


class GitHubNotFoundError(Exception):
    """Raised when GitHub user or resource returns 404."""


class GitHubAPIError(Exception):
    """Raised on network/HTTP failures from GitHub REST API."""


class GitHubClient:
    """Thin GitHub REST API v3 client using optional server-side GITHUB_API_TOKEN."""

    def __init__(self, session: requests.Session | None = None):
        self.base_url = getattr(settings, "GITHUB_API_BASE_URL", "https://api.github.com").rstrip("/")
        self.timeout = getattr(settings, "GITHUB_REQUEST_TIMEOUT_SECONDS", 8)
        self.token = getattr(settings, "GITHUB_API_TOKEN", "")
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/vnd.github+json",
                "User-Agent": "HireLens-AI-Portfolio-Analyzer",
                "X-GitHub-Api-Version": "2022-11-28",
            }
        )
        if self.token:
            self.session.headers["Authorization"] = f"Bearer {self.token}"

    def _get(self, path: str, *, params=None, raw: bool = False):
        if not path.startswith("/") or ".." in path or "@" in path:
            raise GitHubAPIError("Rejected unsafe GitHub API path.")
        if not self.base_url.startswith("https://api.github.com"):
            raise GitHubAPIError("GitHub API base URL must stay pinned to https://api.github.com.")
        url = f"{self.base_url}{path}"
        headers = {"Accept": "application/vnd.github.raw+json"} if raw else {}
        try:
            resp = self.session.get(
                url,
                params=params,
                headers=headers,
                timeout=self.timeout,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise GitHubAPIError("Unable to connect to GitHub API.") from exc

        if 300 <= resp.status_code < 400:
            raise GitHubAPIError("Unexpected redirect from GitHub API blocked.")

        if resp.status_code == 404:
            raise GitHubNotFoundError("GitHub resource not found.")
        if resp.status_code in {403, 429}:
            remaining = resp.headers.get("X-RateLimit-Remaining")
            if remaining == "0" or resp.status_code == 429 or "rate limit" in resp.text.lower():
                raise GitHubRateLimitError(
                    "GitHub API rate limit reached. Try again later or configure GITHUB_API_TOKEN."
                )
            raise GitHubAPIError(f"GitHub API denied request (HTTP {resp.status_code}).")
        if resp.status_code == 409:
            # Empty repository (no commits/tree yet)
            return None
        if resp.status_code >= 400:
            raise GitHubAPIError(f"GitHub API returned HTTP {resp.status_code}.")

        return resp.text if raw else resp.json()

    def get_user(self, username: str) -> dict:
        return self._get(f"/users/{username}")

    def list_public_repos(self, username: str) -> list[dict]:
        data = self._get(
            f"/users/{username}/repos",
            params={"type": "public", "sort": "pushed", "per_page": 30},
        )
        return data or []

    def get_repo_languages(self, owner: str, repo_name: str) -> dict:
        return self._get(f"/repos/{owner}/{repo_name}/languages") or {}

    def get_recent_commits_count(self, owner: str, repo_name: str, since_iso: str) -> int:
        data = self._get(
            f"/repos/{owner}/{repo_name}/commits",
            params={"since": since_iso, "per_page": 30},
        )
        return len(data) if isinstance(data, list) else 0

    def get_repo_tree(self, owner: str, repo_name: str, branch: str) -> list[dict]:
        data = self._get(
            f"/repos/{owner}/{repo_name}/git/trees/{branch}",
            params={"recursive": 1},
        )
        if not isinstance(data, dict):
            return []
        return [item for item in data.get("tree", []) if item.get("type") == "blob"]

    def get_raw_file(self, owner: str, repo_name: str, file_path: str) -> str | None:
        return self._get(f"/repos/{owner}/{repo_name}/contents/{file_path}", raw=True)


def _resolve_candidate_github_input(candidate_profile=None, personal_profile=None, explicit_input: str = "") -> str:
    if explicit_input and explicit_input.strip():
        return explicit_input.strip()
    if candidate_profile is not None:
        if candidate_profile.github_url:
            return candidate_profile.github_url
        latest_resume = (
            ResumeDocument.objects.filter(
                organization=candidate_profile.organization,
                candidate_profile=candidate_profile,
            )
            .order_by("-version_number")
            .first()
        )
        if latest_resume and isinstance(latest_resume.parsed_data, dict):
            if gh := latest_resume.parsed_data.get("github_url"):
                return gh
    if personal_profile is not None:
        if personal_profile.github_url:
            return personal_profile.github_url
        latest_resume = (
            ResumeDocument.objects.filter(
                personal_profile=personal_profile,
                organization__isnull=True,
            )
            .order_by("-version_number")
            .first()
        )
        if latest_resume and isinstance(latest_resume.parsed_data, dict):
            if gh := latest_resume.parsed_data.get("github_url"):
                return gh
    return ""


def _record_org_timeline_if_applicable(organization, candidate_profile, analysis: GitHubAnalysis, triggered_by):
    if organization is None or candidate_profile is None:
        return
    record_timeline_event(
        organization=organization,
        candidate_profile=candidate_profile,
        event_type=CandidateTimelineEvent.EventType.GITHUB_ANALYZED,
        event_title=f"GitHub analysis: {analysis.github_username or 'No profile'} ({analysis.get_availability_status_display()})",
        event_description=analysis.status_message or analysis.neutral_notice,
        details={
            "analysis_id": str(analysis.pk),
            "github_username": analysis.github_username,
            "availability_status": analysis.availability_status,
            "skill_coverage": analysis.skill_coverage.get("display_value", "N/A"),
        },
        responsible_user=triggered_by,
        is_candidate_visible=False,
    )


def run_github_analysis(
    *,
    organization=None,
    candidate_profile=None,
    personal_profile=None,
    triggered_by=None,
    github_input: str = "",
    client: GitHubClient | None = None,
    respect_cooldown: bool = True,
) -> tuple[GitHubAnalysis, bool]:
    """
    Execute or return cached advisory GitHub analysis for a candidate/personal profile.
    Returns (GitHubAnalysis, used_cached_cooldown).
    """
    raw_github = _resolve_candidate_github_input(
        candidate_profile=candidate_profile,
        personal_profile=personal_profile,
        explicit_input=github_input,
    )
    resume_skills = []
    if candidate_profile is not None:
        resume_skills = list(candidate_profile.technical_skills or [])
    elif personal_profile is not None:
        resume_skills = list(personal_profile.technical_skills or [])

    username, profile_url = normalize_github_username(raw_github)

    # Cooldown / cached reuse check
    cooldown_seconds = getattr(settings, "GITHUB_REFRESH_COOLDOWN_SECONDS", 60)
    if respect_cooldown and cooldown_seconds > 0 and username:
        cutoff = timezone.now() - timedelta(seconds=cooldown_seconds)
        existing_qs = GitHubAnalysis.objects.filter(
            organization=organization,
            candidate_profile=candidate_profile,
            personal_profile=personal_profile,
            github_username__iexact=username,
            availability_status=GitHubAnalysis.AvailabilityStatus.ANALYZED,
            created_at__gte=cutoff,
        ).order_by("-created_at")
        if cached := existing_qs.first():
            return cached, True

    base_limitations = {
        "max_repos": MAX_REPOS_PER_ANALYSIS,
        "analyzed_repos_count": 0,
        "original_repos_count": 0,
        "fork_repos_count": 0,
        "commit_window_days": getattr(settings, "GITHUB_COMMIT_WINDOW_DAYS", 90),
        "max_source_files": MAX_SOURCE_FILES_TOTAL,
        "analyzed_files_count": 0,
        "max_file_kb": MAX_SOURCE_FILE_BYTES // 1024,
        "token_configured": bool(getattr(settings, "GITHUB_API_TOKEN", "")),
        "notes": "Public repositories only. Static analysis only; candidate code is never executed.",
    }

    if not username:
        rows, coverage = verify_resume_skills(
            resume_skills=resume_skills,
            source_languages_original={},
            source_languages_fork={},
            manifest_tech_repos={},
            readme_tech_repos={},
            availability_status=GitHubAnalysis.AvailabilityStatus.NO_USERNAME,
        )
        analysis = GitHubAnalysis.objects.create(
            organization=organization,
            candidate_profile=candidate_profile,
            personal_profile=personal_profile,
            triggered_by=triggered_by,
            availability_status=GitHubAnalysis.AvailabilityStatus.NO_USERNAME,
            status_message="No GitHub profile URL or username was provided.",
            skill_verification=rows,
            skill_coverage=coverage,
            coverage_limitations=base_limitations,
        )
        _record_org_timeline_if_applicable(organization, candidate_profile, analysis, triggered_by)
        return analysis, False

    gh = client or GitHubClient()
    commit_window_days = base_limitations["commit_window_days"]
    since_iso = (timezone.now() - timedelta(days=commit_window_days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    try:
        user_data = gh.get_user(username)
        raw_repos = gh.list_public_repos(username)
    except GitHubNotFoundError:
        rows, coverage = verify_resume_skills(
            resume_skills=resume_skills,
            source_languages_original={},
            source_languages_fork={},
            manifest_tech_repos={},
            readme_tech_repos={},
            availability_status=GitHubAnalysis.AvailabilityStatus.NOT_FOUND,
        )
        analysis = GitHubAnalysis.objects.create(
            organization=organization,
            candidate_profile=candidate_profile,
            personal_profile=personal_profile,
            triggered_by=triggered_by,
            github_username=username,
            normalized_profile_url=profile_url,
            availability_status=GitHubAnalysis.AvailabilityStatus.NOT_FOUND,
            status_message=f"GitHub user '{username}' was not found.",
            skill_verification=rows,
            skill_coverage=coverage,
            coverage_limitations=base_limitations,
        )
        _record_org_timeline_if_applicable(organization, candidate_profile, analysis, triggered_by)
        return analysis, False
    except GitHubRateLimitError as exc:
        rows, coverage = verify_resume_skills(
            resume_skills=resume_skills,
            source_languages_original={},
            source_languages_fork={},
            manifest_tech_repos={},
            readme_tech_repos={},
            availability_status=GitHubAnalysis.AvailabilityStatus.RATE_LIMITED,
        )
        analysis = GitHubAnalysis.objects.create(
            organization=organization,
            candidate_profile=candidate_profile,
            personal_profile=personal_profile,
            triggered_by=triggered_by,
            github_username=username,
            normalized_profile_url=profile_url,
            availability_status=GitHubAnalysis.AvailabilityStatus.RATE_LIMITED,
            status_message=str(exc),
            skill_verification=rows,
            skill_coverage=coverage,
            coverage_limitations=base_limitations,
        )
        _record_org_timeline_if_applicable(organization, candidate_profile, analysis, triggered_by)
        return analysis, False
    except GitHubAPIError as exc:
        rows, coverage = verify_resume_skills(
            resume_skills=resume_skills,
            source_languages_original={},
            source_languages_fork={},
            manifest_tech_repos={},
            readme_tech_repos={},
            availability_status=GitHubAnalysis.AvailabilityStatus.ERROR,
        )
        analysis = GitHubAnalysis.objects.create(
            organization=organization,
            candidate_profile=candidate_profile,
            personal_profile=personal_profile,
            triggered_by=triggered_by,
            github_username=username,
            normalized_profile_url=profile_url,
            availability_status=GitHubAnalysis.AvailabilityStatus.ERROR,
            status_message=str(exc),
            skill_verification=rows,
            skill_coverage=coverage,
            coverage_limitations=base_limitations,
        )
        _record_org_timeline_if_applicable(organization, candidate_profile, analysis, triggered_by)
        return analysis, False

    profile_summary = {
        "username": user_data.get("login", username),
        "profile_url": user_data.get("html_url", profile_url),
        "display_name": user_data.get("name") or user_data.get("login", username),
        "avatar_url": user_data.get("avatar_url") or "",
        "bio": user_data.get("bio") or "",
        "public_repos_count": user_data.get("public_repos", len(raw_repos)),
        "account_created_at": user_data.get("created_at") or "",
    }

    if not raw_repos:
        rows, coverage = verify_resume_skills(
            resume_skills=resume_skills,
            source_languages_original={},
            source_languages_fork={},
            manifest_tech_repos={},
            readme_tech_repos={},
            availability_status=GitHubAnalysis.AvailabilityStatus.NO_PUBLIC_REPOS,
        )
        analysis = GitHubAnalysis.objects.create(
            organization=organization,
            candidate_profile=candidate_profile,
            personal_profile=personal_profile,
            triggered_by=triggered_by,
            github_username=username,
            normalized_profile_url=profile_url,
            availability_status=GitHubAnalysis.AvailabilityStatus.NO_PUBLIC_REPOS,
            status_message="No public repositories found on this GitHub profile.",
            profile_summary=profile_summary,
            skill_verification=rows,
            skill_coverage=coverage,
            coverage_limitations=base_limitations,
        )
        _record_org_timeline_if_applicable(organization, candidate_profile, analysis, triggered_by)
        return analysis, False

    # Prioritize recently pushed non-fork repositories first, then forks, max 10
    non_forks = [r for r in raw_repos if not r.get("fork")]
    forks = [r for r in raw_repos if r.get("fork")]
    non_forks.sort(key=lambda r: r.get("pushed_at") or r.get("updated_at") or "", reverse=True)
    forks.sort(key=lambda r: r.get("pushed_at") or r.get("updated_at") or "", reverse=True)
    selected_repos = (non_forks + forks)[:MAX_REPOS_PER_ANALYSIS]

    analyzed_repos = []
    total_lang_bytes: dict[str, int] = {}
    source_languages_original: dict[str, list[str]] = {}
    source_languages_fork: dict[str, list[str]] = {}
    manifest_tech_repos: dict[str, list[dict]] = {}
    readme_tech_repos: dict[str, list[str]] = {}
    tech_evidence_records: list[dict] = []

    python_file_results = []
    non_python_file_results = []
    source_files_remaining = MAX_SOURCE_FILES_TOTAL
    rate_limit_hit_midway = False

    for repo in selected_repos:
        repo_name = repo.get("name", "")
        is_fork = bool(repo.get("fork"))
        is_archived = bool(repo.get("archived"))
        default_branch = repo.get("default_branch") or "main"

        langs = {}
        recent_commits = 0
        tree_entries = []
        try:
            langs = gh.get_repo_languages(username, repo_name)
            recent_commits = gh.get_recent_commits_count(username, repo_name, since_iso)
            tree_entries = gh.get_repo_tree(username, repo_name, default_branch)
        except GitHubRateLimitError:
            rate_limit_hit_midway = True
        except (GitHubNotFoundError, GitHubAPIError):
            pass

        for lang_name, byte_count in (langs or {}).items():
            total_lang_bytes[lang_name] = total_lang_bytes.get(lang_name, 0) + int(byte_count or 0)
            lang_key = normalize_skill_key(lang_name)
            target_map = source_languages_fork if is_fork else source_languages_original
            target_map.setdefault(lang_key, [])
            if repo_name not in target_map[lang_key]:
                target_map[lang_key].append(repo_name)

        has_readme = any(is_readme_path(e.get("path", "")) for e in tree_entries)
        has_tests = any(is_test_file_path(e.get("path", "")) for e in tree_entries)
        manifest_entries = [
            e for e in tree_entries
            if is_manifest_path(e.get("path", "")) and (e.get("size") or 0) <= MAX_SOURCE_FILE_BYTES
        ][:3]
        readme_entry = next(
            (
                e for e in tree_entries
                if is_readme_path(e.get("path", "")) and (e.get("size") or 0) <= MAX_SOURCE_FILE_BYTES
            ),
            None,
        )

        # Inspect manifests (dependency evidence)
        repo_manifests = []
        if not rate_limit_hit_midway:
            for m_entry in manifest_entries:
                m_path = m_entry.get("path", "")
                repo_manifests.append(m_path)
                try:
                    raw_content = gh.get_raw_file(username, repo_name, m_path)
                except GitHubRateLimitError:
                    rate_limit_hit_midway = True
                    break
                except (GitHubNotFoundError, GitHubAPIError):
                    raw_content = None
                if raw_content and len(raw_content.encode("utf-8", errors="ignore")) <= MAX_SOURCE_FILE_BYTES:
                    for tech in inspect_manifest_dependencies(m_path, raw_content):
                        t_key = normalize_skill_key(tech)
                        manifest_tech_repos.setdefault(t_key, []).append(
                            {"repo": repo_name, "file": m_path}
                        )
                        tech_evidence_records.append(
                            {
                                "technology": tech,
                                "evidence_source": "Dependency manifest",
                                "repository": repo_name,
                                "file_path": m_path,
                                "note": f"Listed in {m_path} (dependency declaration, not standalone code proof).",
                            }
                        )

        # Inspect README (mention only)
        if readme_entry and not rate_limit_hit_midway:
            r_path = readme_entry.get("path", "")
            try:
                readme_text = gh.get_raw_file(username, repo_name, r_path)
            except GitHubRateLimitError:
                rate_limit_hit_midway = True
                readme_text = None
            except (GitHubNotFoundError, GitHubAPIError):
                readme_text = None
            if readme_text and len(readme_text.encode("utf-8", errors="ignore")) <= MAX_SOURCE_FILE_BYTES:
                for tech in inspect_readme_technologies(readme_text):
                    t_key = normalize_skill_key(tech)
                    readme_tech_repos.setdefault(t_key, [])
                    if repo_name not in readme_tech_repos[t_key]:
                        readme_tech_repos[t_key].append(repo_name)
                    tech_evidence_records.append(
                        {
                            "technology": tech,
                            "evidence_source": "README mention",
                            "repository": repo_name,
                            "file_path": r_path,
                            "note": f"Mentioned in {r_path} only.",
                        }
                    )

        # Analyze eligible source files up to global cap (20 files total across selected repos)
        if source_files_remaining > 0 and not rate_limit_hit_midway:
            eligible_sources = [
                e for e in tree_entries
                if Path(e.get("path", "")).suffix.lower() in SOURCE_LANGUAGE_BY_EXT
                and 0 < (e.get("size") or 0) <= MAX_SOURCE_FILE_BYTES
            ]
            # Prioritize Python files and shallower paths within the repo
            eligible_sources.sort(
                key=lambda e: (
                    0 if e.get("path", "").lower().endswith(".py") else 1,
                    len(Path(e.get("path", "")).parts),
                )
            )
            per_repo_cap = min(source_files_remaining, 4)
            for s_entry in eligible_sources[:per_repo_cap]:
                s_path = s_entry.get("path", "")
                ext = Path(s_path).suffix.lower()
                lang_label = SOURCE_LANGUAGE_BY_EXT[ext]
                try:
                    source_text = gh.get_raw_file(username, repo_name, s_path)
                except GitHubRateLimitError:
                    rate_limit_hit_midway = True
                    break
                except (GitHubNotFoundError, GitHubAPIError):
                    source_text = None
                if not source_text:
                    continue
                if len(source_text.encode("utf-8", errors="ignore")) > MAX_SOURCE_FILE_BYTES:
                    continue

                source_files_remaining -= 1
                lang_key = normalize_skill_key(lang_label)
                target_map = source_languages_fork if is_fork else source_languages_original
                target_map.setdefault(lang_key, [])
                if repo_name not in target_map[lang_key]:
                    target_map[lang_key].append(repo_name)

                if ext == ".py":
                    py_res = analyze_python_source(source_text, f"{repo_name}/{s_path}")
                    python_file_results.append(py_res)
                else:
                    other_res = analyze_non_python_source(
                        source_text, lang_label, f"{repo_name}/{s_path}"
                    )
                    non_python_file_results.append(other_res)

        analyzed_repos.append(
            {
                "name": repo_name,
                "url": repo.get("html_url", f"{profile_url}/{repo_name}"),
                "description": repo.get("description") or "",
                "primary_language": repo.get("language") or "Unspecified",
                "languages": list((langs or {}).keys()),
                "created_at": repo.get("created_at") or "",
                "updated_at": repo.get("updated_at") or "",
                "pushed_at": repo.get("pushed_at") or "",
                "is_fork": is_fork,
                "is_archived": is_archived,
                "recent_commits_90d": recent_commits,
                "has_readme": has_readme,
                "has_tests": has_tests,
                "manifests": repo_manifests,
            }
        )

    # Language distribution percentages
    total_bytes_sum = sum(total_lang_bytes.values())
    languages_distribution = {}
    for lang, bcount in sorted(total_lang_bytes.items(), key=lambda x: x[1], reverse=True):
        pct = round((bcount / total_bytes_sum) * 100.0, 1) if total_bytes_sum > 0 else 0.0
        languages_distribution[lang] = {"bytes": bcount, "percent": pct}

    # Add source-language evidence records
    for lang_key, repos_list in source_languages_original.items():
        tech_evidence_records.append(
            {
                "technology": lang_key.title() if lang_key not in {"c++", "c#", "sql", "html", "css"} else lang_key.upper(),
                "evidence_source": "Source code (original repository)",
                "repository": ", ".join(repos_list[:3]),
                "file_path": "-",
                "note": "Actual source code files detected in non-fork repository.",
            }
        )

    # Aggregate Python code quality metrics separately from non-Python structural metrics
    valid_py = [f for f in python_file_results if f["syntax_valid"]]
    complexities = [f["avg_complexity"] for f in valid_py if f["avg_complexity"] is not None]
    mi_scores = [f["maintainability_index"] for f in valid_py if f["maintainability_index"] is not None]
    doc_present_total = sum(f["docstrings_present"] for f in valid_py)
    doc_targets_total = sum(f["docstring_targets"] for f in valid_py)

    code_quality_summary = {
        "analyzed_file_count": len(python_file_results) + len(non_python_file_results),
        "python_file_count": len(python_file_results),
        "non_python_file_count": len(non_python_file_results),
        "python_metrics": {
            "total_loc": sum(f["loc"] for f in python_file_results),
            "total_functions": sum(f["functions"] for f in valid_py),
            "total_classes": sum(f["classes"] for f in valid_py),
            "syntax_valid_files": len(valid_py),
            "syntax_error_files": len(python_file_results) - len(valid_py),
            "avg_complexity": round(sum(complexities) / len(complexities), 2) if complexities else None,
            "avg_maintainability_index": round(sum(mi_scores) / len(mi_scores), 2) if mi_scores else None,
            "docstring_coverage_percent": round((doc_present_total / doc_targets_total) * 100.0, 1) if doc_targets_total else None,
        },
        "non_python_structural": {
            "total_loc": sum(f["loc"] for f in non_python_file_results),
            "languages": sorted({f["language"] for f in non_python_file_results}),
            "note": "Structural line counts only; Python AST/Radon complexity metrics are not applied to non-Python files.",
        },
        "documentation_repos_count": sum(1 for r in analyzed_repos if r["has_readme"]),
        "test_repos_count": sum(1 for r in analyzed_repos if r["has_tests"]),
        "measured_test_coverage": "Not measured (static analysis only)",
        "files_detail": (python_file_results + non_python_file_results)[:20],
    }

    rows, coverage = verify_resume_skills(
        resume_skills=resume_skills,
        source_languages_original=source_languages_original,
        source_languages_fork=source_languages_fork,
        manifest_tech_repos=manifest_tech_repos,
        readme_tech_repos=readme_tech_repos,
        availability_status=GitHubAnalysis.AvailabilityStatus.ANALYZED,
    )

    limitations = {
        **base_limitations,
        "analyzed_repos_count": len(analyzed_repos),
        "original_repos_count": sum(1 for r in analyzed_repos if not r["is_fork"]),
        "fork_repos_count": sum(1 for r in analyzed_repos if r["is_fork"]),
        "analyzed_files_count": code_quality_summary["analyzed_file_count"],
        "rate_limit_partial": rate_limit_hit_midway,
    }

    status_msg = (
        f"Analyzed {len(analyzed_repos)} public repositories ({limitations['original_repos_count']} original, "
        f"{limitations['fork_repos_count']} forked) and {limitations['analyzed_files_count']} source files."
    )
    if rate_limit_hit_midway:
        status_msg += " Partial results saved because GitHub API rate limit was reached midway."

    analysis = GitHubAnalysis.objects.create(
        organization=organization,
        candidate_profile=candidate_profile,
        personal_profile=personal_profile,
        triggered_by=triggered_by,
        github_username=username,
        normalized_profile_url=profile_url,
        availability_status=GitHubAnalysis.AvailabilityStatus.ANALYZED,
        status_message=status_msg,
        profile_summary=profile_summary,
        repositories=analyzed_repos,
        languages_distribution=languages_distribution,
        detected_technologies=tech_evidence_records[:40],
        code_quality_summary=code_quality_summary,
        skill_verification=rows,
        skill_coverage=coverage,
        coverage_limitations=limitations,
    )
    _record_org_timeline_if_applicable(organization, candidate_profile, analysis, triggered_by)
    return analysis, False
