import hashlib
import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import docx
import pymupdf
from django.utils.text import get_valid_filename

MAX_RESUME_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_BULK_RESUME_FILES = 10
ALLOWED_RESUME_EXTENSIONS = {".pdf", ".docx"}

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+?\d[\d\s\-().]{7,18}\d)")
GITHUB_RE = re.compile(r"https?://(?:www\.)?github\.com/[A-Za-z0-9_.\-]+/?", re.IGNORECASE)
LINKEDIN_RE = re.compile(
    r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/in/[A-Za-z0-9_.\-]+/?", re.IGNORECASE
)

# Curated deterministic technical skill list (only matched if literally present)
KNOWN_SKILLS = [
    "Python",
    "Django",
    "Flask",
    "FastAPI",
    "JavaScript",
    "TypeScript",
    "React",
    "Angular",
    "Vue",
    "Node.js",
    "HTML",
    "HTML5",
    "CSS",
    "CSS3",
    "Bootstrap",
    "Tailwind CSS",
    "MongoDB",
    "PostgreSQL",
    "MySQL",
    "SQLite",
    "SQL",
    "Redis",
    "Docker",
    "Kubernetes",
    "Git",
    "GitHub",
    "Linux",
    "AWS",
    "Azure",
    "GCP",
    "Google Cloud",
    "Java",
    "Spring Boot",
    "C++",
    "C#",
    ".NET",
    "Go",
    "Rust",
    "REST API",
    "GraphQL",
    "Pandas",
    "NumPy",
    "Scikit-learn",
    "PyTorch",
    "TensorFlow",
    "PyMuPDF",
    "ReportLab",
    "Pytest",
    "CI/CD",
]

NON_NAME_HEADINGS = {
    "resume",
    "curriculum vitae",
    "cv",
    "profile",
    "summary",
    "professional summary",
    "objective",
    "experience",
    "work experience",
    "education",
    "skills",
    "technical skills",
    "projects",
    "contact",
    "contact information",
}

SECTION_ALIASES = {
    "education": {"education", "academic background", "academics", "qualifications"},
    "experience": {
        "experience",
        "work experience",
        "professional experience",
        "employment",
        "employment history",
    },
    "projects": {"projects", "key projects", "personal projects", "academic projects"},
    "skills": {"skills", "technical skills", "core competencies", "technologies"},
    "summary": {"summary", "professional summary", "profile", "objective", "about"},
}


class ResumeValidationError(Exception):
    """Raised when an uploaded resume fails size, extension, or content checks."""


@dataclass
class ParsedResumeResult:
    safe_filename: str
    file_type: str
    file_size_bytes: int
    file_hash: str
    extracted_text: str
    full_name: str = ""
    email: str = ""
    phone: str = ""
    github_url: str = ""
    linkedin_url: str = ""
    skills: list[str] = field(default_factory=list)
    education: list[str] = field(default_factory=list)
    experience: list[str] = field(default_factory=list)
    projects: list[str] = field(default_factory=list)
    fields_requiring_confirmation: list[str] = field(default_factory=list)

    def to_parsed_dict(self) -> dict:
        return {
            "full_name": self.full_name,
            "email": self.email,
            "phone": self.phone,
            "github_url": self.github_url,
            "linkedin_url": self.linkedin_url,
            "skills": self.skills,
            "education": self.education,
            "experience": self.experience,
            "projects": self.projects,
            "fields_requiring_confirmation": self.fields_requiring_confirmation,
        }


def _extract_pdf_text(file_bytes: bytes) -> str:
    if not file_bytes.startswith(b"%PDF"):
        raise ResumeValidationError("Invalid PDF file signature.")
    try:
        doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    except Exception as exc:
        raise ResumeValidationError("Could not open PDF document. File may be corrupted.") from exc

    try:
        if doc.is_encrypted:
            raise ResumeValidationError("Encrypted PDF documents are not supported.")
        pages = [page.get_text("text") or "" for page in doc]
    finally:
        doc.close()

    text = "\n".join(pages).strip()
    if not text:
        raise ResumeValidationError(
            "PDF contains no extractable text (empty or image-only document)."
        )
    return text


def _extract_docx_text(file_bytes: bytes) -> str:
    if not file_bytes.startswith(b"PK"):
        raise ResumeValidationError("Invalid DOCX archive signature.")
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            if "word/document.xml" not in zf.namelist():
                raise ResumeValidationError("Invalid DOCX structure (missing document body).")
        document = docx.Document(io.BytesIO(file_bytes))
    except ResumeValidationError:
        raise
    except Exception as exc:
        raise ResumeValidationError("Could not read DOCX document. File may be corrupted.") from exc

    lines = [p.text.strip() for p in document.paragraphs if p.text and p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            row_cells = [cell.text.strip() for cell in row.cells if cell.text and cell.text.strip()]
            if row_cells:
                lines.append(" | ".join(row_cells))

    text = "\n".join(lines).strip()
    if not text:
        raise ResumeValidationError("DOCX document contains no readable text.")
    return text


def _detect_section(line: str) -> str | None:
    cleaned = re.sub(r"[:\-–|]+$", "", line.strip()).strip().lower()
    if len(cleaned) > 40:
        return None
    for section_key, aliases in SECTION_ALIASES.items():
        if cleaned in aliases:
            return section_key
    return None


def _extract_candidate_name(lines: list[str]) -> str:
    for raw_line in lines[:6]:
        line = raw_line.strip()
        if not line or len(line) > 60:
            continue
        lowered = line.lower().strip(":-")
        if lowered in NON_NAME_HEADINGS:
            continue
        if EMAIL_RE.search(line) or PHONE_RE.search(line) or "http" in lowered or "www." in lowered:
            continue
        words = line.split()
        if 2 <= len(words) <= 4 and all(
            re.fullmatch(r"[A-Za-z][A-Za-z.'\-]{0,29}", word) for word in words
        ):
            return line
    return ""


def _extract_skills(text: str) -> list[str]:
    found = []
    for skill in KNOWN_SKILLS:
        escaped = re.escape(skill)
        # Allow punctuation boundaries around symbols like C++, C#, .NET, Node.js
        pattern = rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])"
        if re.search(pattern, text, flags=re.IGNORECASE):
            found.append(skill)
    return found


def parse_resume_upload(uploaded_file) -> ParsedResumeResult:
    """Validate and deterministically extract factual fields from an uploaded PDF or DOCX."""
    raw_name = Path(getattr(uploaded_file, "name", "resume")).name
    safe_name = get_valid_filename(raw_name) or "resume"
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_RESUME_EXTENSIONS:
        raise ResumeValidationError("Unsupported file extension. Only PDF and DOCX files are allowed.")

    size = getattr(uploaded_file, "size", None)
    if size is not None and size > MAX_RESUME_SIZE_BYTES:
        raise ResumeValidationError("File exceeds the maximum allowed size of 5 MB.")
    if size == 0:
        raise ResumeValidationError("Uploaded file is empty.")

    uploaded_file.seek(0)
    file_bytes = uploaded_file.read()
    uploaded_file.seek(0)

    if not file_bytes:
        raise ResumeValidationError("Uploaded file is empty.")
    if len(file_bytes) > MAX_RESUME_SIZE_BYTES:
        raise ResumeValidationError("File exceeds the maximum allowed size of 5 MB.")

    file_hash = hashlib.sha256(file_bytes).hexdigest()
    file_type = "pdf" if ext == ".pdf" else "docx"
    extracted_text = (
        _extract_pdf_text(file_bytes) if file_type == "pdf" else _extract_docx_text(file_bytes)
    )

    lines = [line.strip() for line in extracted_text.splitlines() if line.strip()]
    email_match = EMAIL_RE.search(extracted_text)
    email = email_match.group(0).strip().lower() if email_match else ""

    phone = ""
    for m in PHONE_RE.finditer(extracted_text):
        digits = re.sub(r"\D", "", m.group(0))
        if 8 <= len(digits) <= 15:
            phone = m.group(0).strip()
            break

    github_match = GITHUB_RE.search(extracted_text)
    github_url = github_match.group(0).rstrip("/") if github_match else ""

    linkedin_match = LINKEDIN_RE.search(extracted_text)
    linkedin_url = linkedin_match.group(0).rstrip("/") if linkedin_match else ""

    full_name = _extract_candidate_name(lines)
    skills = _extract_skills(extracted_text)

    sections: dict[str, list[str]] = {"education": [], "experience": [], "projects": []}
    current_section: str | None = None
    for line in lines:
        detected = _detect_section(line)
        if detected is not None:
            current_section = detected if detected in sections else None
            continue
        if current_section in sections and len(sections[current_section]) < 20:
            sections[current_section].append(line[:240])

    confirmation_needed = []
    if not full_name:
        confirmation_needed.append("full_name")
    if not email:
        confirmation_needed.append("email")
    if not phone:
        confirmation_needed.append("phone")
    if not skills:
        confirmation_needed.append("technical_skills")
    if not sections["education"]:
        confirmation_needed.append("education")
    if not sections["experience"]:
        confirmation_needed.append("experience")

    return ParsedResumeResult(
        safe_filename=safe_name,
        file_type=file_type,
        file_size_bytes=len(file_bytes),
        file_hash=file_hash,
        extracted_text=extracted_text,
        full_name=full_name,
        email=email,
        phone=phone,
        github_url=github_url,
        linkedin_url=linkedin_url,
        skills=skills,
        education=sections["education"],
        experience=sections["experience"],
        projects=sections["projects"],
        fields_requiring_confirmation=confirmation_needed,
    )
