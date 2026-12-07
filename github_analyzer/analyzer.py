import ast
import json
import re
from pathlib import Path
from urllib.parse import urlparse

from radon.complexity import cc_visit
from radon.metrics import mi_visit
from radon.raw import analyze as radon_raw_analyze

MAX_SOURCE_FILE_BYTES = 100 * 1024  # 100 KB

GITHUB_USERNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")
RESERVED_GITHUB_PATHS = {
    "about",
    "collections",
    "contact",
    "explore",
    "features",
    "gist",
    "issues",
    "login",
    "logout",
    "marketplace",
    "new",
    "notifications",
    "orgs",
    "pricing",
    "pulls",
    "search",
    "security",
    "settings",
    "signup",
    "sponsors",
    "topics",
    "trending",
}

SOURCE_LANGUAGE_BY_EXT = {
    ".py": "Python",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".java": "Java",
    ".c": "C",
    ".h": "C",
    ".cpp": "C++",
    ".cc": "C++",
    ".hpp": "C++",
    ".cs": "C#",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".sql": "SQL",
}

MANIFEST_FILENAMES = {
    "requirements.txt",
    "pyproject.toml",
    "setup.py",
    "pipfile",
    "package.json",
    "pom.xml",
    "build.gradle",
    "go.mod",
    "cargo.toml",
}

# Explicit skill alias dictionary mapping resume variants -> canonical technology key
SKILL_ALIASES = {
    "py": "python",
    "python": "python",
    "python3": "python",
    "js": "javascript",
    "javascript": "javascript",
    "es6": "javascript",
    "ts": "typescript",
    "typescript": "typescript",
    "node": "node.js",
    "nodejs": "node.js",
    "node.js": "node.js",
    "mongo": "mongodb",
    "mongodb": "mongodb",
    "pymongo": "mongodb",
    "postgres": "postgresql",
    "postgresql": "postgresql",
    "psycopg2": "postgresql",
    "mysql": "mysql",
    "sqlite": "sqlite",
    "sql": "sql",
    "html": "html",
    "html5": "html",
    "css": "css",
    "css3": "css",
    "reactjs": "react",
    "react.js": "react",
    "react": "react",
    "expressjs": "express",
    "express.js": "express",
    "express": "express",
    "django": "django",
    "flask": "flask",
    "fastapi": "fastapi",
    "bootstrap": "bootstrap",
    "numpy": "numpy",
    "pandas": "pandas",
    "pytest": "pytest",
    "java": "java",
    "c": "c",
    "c++": "c++",
    "cpp": "c++",
    "c#": "c#",
    "csharp": "c#",
    "git": "git",
    "github": "github",
    "docker": "docker",
}

# Package / manifest keywords -> canonical technology display name
TECH_PATTERNS = {
    "django": ("Django", [r"\bdjango\b"]),
    "flask": ("Flask", [r"\bflask\b"]),
    "fastapi": ("FastAPI", [r"\bfastapi\b"]),
    "react": ("React", [r"\breact\b", r"\breact-dom\b"]),
    "node.js": ("Node.js", [r"\bnode\.?js\b", r"\"engines\"\s*:\s*\{[^}]*\"node\""]),
    "express": ("Express", [r"\bexpress\b"]),
    "mongodb": ("MongoDB", [r"\bpymongo\b", r"\bmongodb\b", r"\bmongoose\b", r"django-mongodb-backend"]),
    "postgresql": ("PostgreSQL", [r"\bpsycopg2?\b", r"\bpostgresql\b", r"\bpg\b"]),
    "bootstrap": ("Bootstrap", [r"\bbootstrap\b"]),
    "numpy": ("NumPy", [r"\bnumpy\b"]),
    "pandas": ("Pandas", [r"\bpandas\b"]),
    "pytest": ("Pytest", [r"\bpytest\b"]),
    "typescript": ("TypeScript", [r"\btypescript\b"]),
}


def normalize_skill_key(skill_name: str) -> str:
    cleaned = (skill_name or "").strip().lower()
    return SKILL_ALIASES.get(cleaned, cleaned)


def normalize_github_username(raw_input: str) -> tuple[str, str]:
    """
    Validate and normalize a GitHub username or profile URL.
    Returns (username, normalized_profile_url). Returns ("", "") if input is empty.
    Raises ValueError if input is non-empty and invalid.
    """
    raw = (raw_input or "").strip()
    if not raw:
        return "", ""

    if raw.startswith("@"):
        raw = raw[1:].strip()

    if "://" in raw or raw.lower().startswith(("github.com/", "www.github.com/")):
        candidate_url = raw if "://" in raw else f"https://{raw}"
        parsed = urlparse(candidate_url)
        host = (parsed.netloc or "").lower()
        if host not in {"github.com", "www.github.com"}:
            raise ValueError("URL must point to github.com.")
        parts = [p for p in parsed.path.split("/") if p]
        if not parts:
            raise ValueError("GitHub profile URL must include a username.")
        username = parts[0].strip()
    else:
        if "/" in raw or " " in raw:
            raise ValueError("Invalid GitHub username format.")
        username = raw

    if username.lower() in RESERVED_GITHUB_PATHS or not GITHUB_USERNAME_RE.fullmatch(username):
        raise ValueError("Invalid GitHub username.")

    return username, f"https://github.com/{username}"


def is_test_file_path(file_path: str) -> bool:
    p = Path(file_path.lower())
    name = p.name
    parts = set(p.parts)
    if "tests" in parts or "test" in parts or "__tests__" in parts:
        return True
    return (
        name.startswith("test_")
        or name.endswith("_test.py")
        or ".test." in name
        or ".spec." in name
        or name.endswith("test.java")
    )


def is_readme_path(file_path: str) -> bool:
    name = Path(file_path).name.lower()
    return name.startswith("readme")


def is_manifest_path(file_path: str) -> bool:
    return Path(file_path).name.lower() in MANIFEST_FILENAMES


def analyze_python_source(source_text: str, file_path: str) -> dict:
    """Static AST + Radon analysis of Python source text (never executed/imported)."""
    raw_lines = source_text.splitlines()
    result = {
        "file_path": file_path,
        "language": "Python",
        "size_bytes": len(source_text.encode("utf-8", errors="ignore")),
        "loc": len(raw_lines),
        "sloc": 0,
        "functions": 0,
        "classes": 0,
        "docstrings_present": 0,
        "docstring_targets": 0,
        "avg_complexity": None,
        "max_complexity": None,
        "maintainability_index": None,
        "syntax_valid": True,
    }

    try:
        tree = ast.parse(source_text)
    except SyntaxError:
        result["syntax_valid"] = False
        return result

    func_count = 0
    class_count = 0
    doc_present = 0
    doc_targets = 1  # module itself
    if ast.get_docstring(tree):
        doc_present += 1

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            func_count += 1
            doc_targets += 1
            if ast.get_docstring(node):
                doc_present += 1
        elif isinstance(node, ast.ClassDef):
            class_count += 1
            doc_targets += 1
            if ast.get_docstring(node):
                doc_present += 1

    result["functions"] = func_count
    result["classes"] = class_count
    result["docstrings_present"] = doc_present
    result["docstring_targets"] = doc_targets

    try:
        raw_metrics = radon_raw_analyze(source_text)
        result["loc"] = raw_metrics.loc
        result["sloc"] = raw_metrics.sloc
    except Exception:
        pass

    try:
        blocks = cc_visit(source_text)
        if blocks:
            complexities = [b.complexity for b in blocks]
            result["avg_complexity"] = round(sum(complexities) / len(complexities), 2)
            result["max_complexity"] = max(complexities)
    except Exception:
        pass

    try:
        result["maintainability_index"] = round(float(mi_visit(source_text, multi=True)), 2)
    except Exception:
        pass

    return result


def analyze_non_python_source(source_text: str, language: str, file_path: str) -> dict:
    """Structural-only analysis for non-Python source files (no Python complexity metrics)."""
    lines = source_text.splitlines()
    non_empty = sum(1 for line in lines if line.strip())
    return {
        "file_path": file_path,
        "language": language,
        "size_bytes": len(source_text.encode("utf-8", errors="ignore")),
        "loc": len(lines),
        "non_empty_lines": non_empty,
    }


def inspect_manifest_dependencies(file_path: str, content: str) -> list[str]:
    """Extract canonical technology names declared in a dependency/config manifest."""
    detected = []
    name = Path(file_path).name.lower()
    text_to_scan = content

    if name == "package.json":
        try:
            pkg = json.loads(content)
            deps = {}
            for key in ("dependencies", "devDependencies", "peerDependencies"):
                section = pkg.get(key)
                if isinstance(section, dict):
                    deps.update(section)
            text_to_scan = " ".join(str(k) for k in deps.keys()) + " " + content[:2000]
        except Exception:
            pass

    for key, (label, patterns) in TECH_PATTERNS.items():
        if any(re.search(pat, text_to_scan, flags=re.IGNORECASE) for pat in patterns):
            detected.append(label)
    return detected


def inspect_readme_technologies(content: str) -> list[str]:
    """Identify technology mentions in README text (tagged separately from code/manifests)."""
    snippet = content[:8000]
    mentioned = []
    for _, (label, patterns) in TECH_PATTERNS.items():
        if any(re.search(pat, snippet, flags=re.IGNORECASE) for pat in patterns):
            mentioned.append(label)
    return mentioned


def verify_resume_skills(
    *,
    resume_skills: list[str],
    source_languages_original: dict[str, list[str]],
    source_languages_fork: dict[str, list[str]],
    manifest_tech_repos: dict[str, list[dict]],
    readme_tech_repos: dict[str, list[str]],
    availability_status: str,
) -> tuple[list[dict], dict]:
    """
    Compare resume-listed skills against GitHub evidence using explicit aliases and
    neutral explanations. Returns (skill_verification_rows, skill_coverage_summary).
    """
    unique_skills = []
    seen = set()
    for s in resume_skills or []:
        cleaned = (s or "").strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            unique_skills.append(cleaned)

    if availability_status != "analyzed":
        rows = [
            {
                "skill": skill,
                "evidence_status": "Analysis unavailable",
                "matching_repositories": [],
                "evidence_source": "Unavailable",
                "explanation": "GitHub repository analysis was unavailable; resume skill cannot be compared.",
            }
            for skill in unique_skills
        ]
        coverage = {
            "numerator": 0,
            "denominator": len(unique_skills),
            "percentage": None,
            "display_value": "N/A",
            "explanation": "N/A — GitHub analysis did not return analyzable public repositories.",
        }
        return rows, coverage

    rows = []
    verified_count = 0

    for skill in unique_skills:
        key = normalize_skill_key(skill)
        orig_repos = source_languages_original.get(key, [])
        fork_repos = source_languages_fork.get(key, [])
        manifest_refs = manifest_tech_repos.get(key, [])
        readme_repos = readme_tech_repos.get(key, [])

        if orig_repos:
            verified_count += 1
            rows.append(
                {
                    "skill": skill,
                    "evidence_status": "Repository evidence found",
                    "matching_repositories": orig_repos[:5],
                    "evidence_source": "Source code (original repository)",
                    "explanation": f"Source language/files matching {skill} found in original public repository.",
                }
            )
        elif manifest_refs or fork_repos or readme_repos:
            sources = []
            repos = []
            if manifest_refs:
                sources.append("Dependency manifest")
                repos.extend(ref["repo"] for ref in manifest_refs)
            if fork_repos:
                sources.append("Forked repository source")
                repos.extend(fork_repos)
            if readme_repos:
                sources.append("README mention")
                repos.extend(readme_repos)
            dedup_repos = list(dict.fromkeys(repos))[:5]
            rows.append(
                {
                    "skill": skill,
                    "evidence_status": "Partial evidence",
                    "matching_repositories": dedup_repos,
                    "evidence_source": ", ".join(sources),
                    "explanation": (
                        f"Mentioned in {', '.join(sources).lower()}, without standalone original source-language proof."
                    ),
                }
            )
        else:
            rows.append(
                {
                    "skill": skill,
                    "evidence_status": "Not verified",
                    "matching_repositories": [],
                    "evidence_source": "None observed",
                    "explanation": (
                        "No public GitHub evidence observed. Missing evidence does not indicate dishonesty; "
                        "relevant work may be private, offline, or hosted elsewhere."
                    ),
                }
            )

    denominator = len(unique_skills)
    if denominator == 0:
        coverage = {
            "numerator": 0,
            "denominator": 0,
            "percentage": None,
            "display_value": "N/A",
            "explanation": "N/A — No comparable technical skills listed on resume/profile.",
        }
    else:
        pct = round((verified_count / denominator) * 100.0, 1)
        coverage = {
            "numerator": verified_count,
            "denominator": denominator,
            "percentage": pct,
            "display_value": f"{verified_count} / {denominator} ({pct}%)",
            "explanation": (
                f"{verified_count} of {denominator} comparable resume skills have direct original-repository "
                "source evidence. Advisory coverage indicator only, not a qualification probability."
            ),
        }

    return rows, coverage
