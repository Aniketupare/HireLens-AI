# HireLens AI — Phase 9A Security Review

**Review Scope:** Multi-tenant isolation, RBAC, auth/session hardening, protected file storage, external API safeguards, admin lockdown, XSS/redirect defense, and production startup checks.

## 1. Authentication, Session & Production Startup Security
- **Custom User & Brute-Force Lockout (`accounts/models.py`):** Email-normalized auth with `AUTH_PASSWORD_VALIDATORS` and DB-backed `LoginAttempt` throttling (`5` failed attempts lockout window).
- **CSRF & Cookies (`hirelens/settings.py`):** `CsrfViewMiddleware` enabled globally; static audit confirmed zero `<form method="post">` templates missing `{% csrf_token %}`. `SESSION_COOKIE_HTTPONLY = True` enabled globally.
- **Production Startup Guard (Fixed in Phase 9A):** When `DJANGO_DEBUG=False`, [hirelens/settings.py](hirelens/settings.py) now raises `ImproperlyConfigured` if `DJANGO_SECRET_KEY` is missing, shorter than 32 characters, or starts with placeholder prefixes (`replace-with-`, `dev-only-`, `django-insecure-`, `change-me`, `<`), and enforces `SECURE_SSL_REDIRECT`, `SECURE_HSTS_SECONDS=31536000`, `SECURE_HSTS_INCLUDE_SUBDOMAINS`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `SECURE_CONTENT_TYPE_NOSNIFF`, `SECURE_REFERRER_POLICY="same-origin"`, and `X_FRAME_OPTIONS="DENY"`.

## 2. Multi-Tenancy, RBAC & ObjectId Manipulation
- **Tenant Isolation (`core/permissions.py`):** `scope_to_organization()` and `get_org_object_or_404()` filter all tenant records by `request.active_org` resolved strictly from verified active `OrganizationMembership` rows in session (`resolve_active_membership`), never trusting browser parameters.
- **ObjectId Safety:** URL routing uses `<object_id:...>` plus `parse_object_id()`, preventing malformed BSON `InvalidId` 500s; cross-tenant IDs consistently return `404`.
- **Senior HR Gates:** Final hiring approvals, appeal resolutions, offer approvals/issuances, feedback approvals/publications, team role changes, candidate dossier exports, and candidate data erasures enforce `OrganizationMembership.Role.SENIOR_HR` (`403` for Normal HR and Interviewers).
- **Interviewer Isolation:** Interviewers are restricted to assigned panel interviews and tagged clarification threads, and blocked (`403`) from Talent Pool, Offers/Compensation, Joining Documents, and Data Exports/Erasures.

## 3. Open Redirect & Notification URL Hardening (Fixed in Phase 9A)
- **Issue Discovered:** Three POST redirect handlers in `recruitment/views.py` (`hr_application_status_update`, `hr_shortlist_toggle`, `hr_talent_pool_archive`) passed `request.POST.get("next") or request.META.get("HTTP_REFERER")` directly to `redirect(...)`, and `core/views.py` `mark_notification_read` redirected to `notif.action_url` without host validation.
- **Fix Applied:** Added `_safe_next_url()` using Django's `url_has_allowed_host_and_scheme(..., allowed_hosts={request.get_host()}, require_https=request.is_secure())` in `recruitment/views.py` and applied the same validation in `core/views.py`. Verified by automated tests rejecting `https://evil.example.com` and `//evil.example.com`.

## 4. Protected File Storage & Upload Validation
- **Resumes, Offer PDFs & Joining Documents:** Stored in `PROTECTED_UPLOADS_ROOT` outside `MEDIA_ROOT`/`MEDIA_URL`, streamed strictly through authorized Django views (`FileResponse` with `X-Content-Type-Options: nosniff`).
- **Validation:** Extension allowlists (`.pdf`/`.docx` for resumes; `.pdf`/`.docx`/`.png`/`.jpg` for joining docs), 5 MB size cap, SHA-256 content hashes, and UUID filenames on disk prevent path traversal or executable uploads.
- **Data Deletion Cleanup:** `hr_candidate_erase` deletes physical `ResumeDocument`, `OfferLetter.pdf_file`, and `JoiningDocument` files from `PROTECTED_UPLOADS_ROOT` cleanly before deleting DB rows and invoking `CandidateTimelineEvent.objects.filter(...).authorized_erase()`, strictly scoped to `request.active_org`.

## 5. External API & AI Safeguards
- **GitHub API SSRF Prevention (`github_analyzer/services.py`):** Usernames/URLs normalized to strict `[A-Za-z0-9-]` rules against `github.com` only. Phase 9A hardened `GitHubClient._get()` with `allow_redirects=False`, pinned `https://api.github.com` base URL verification, and `..`/`@` path rejection.
- **Gemini AI Guardrails (`ai_assistant/sanitizers.py`, `gemini_service.py`):** Untrusted text normalized, stripped of control chars and API-key/bearer patterns (`redact_secrets`), wrapped in `<<<BEGIN_UNTRUSTED_*>>>` delimiters, constrained via `INJECTION_GUARD_INSTRUCTION`, and parsed against strict Pydantic JSON schemas (`store=False`). No AI output alters application statuses or hiring decisions automatically.
- **Video Meeting Privacy (`interviews/providers.py`):** Daily.co API keys and ephemeral meeting tokens remain server-side; `join_interview` enforces active participant authorization and scheduled time windows.
- **Secret Handling in Logs:** Static codebase scan found zero `logger.*` statements printing API keys, tokens, or passwords.

## 6. XSS & Django Admin Bypass Prevention
- **XSS Protection:** Static audit confirmed zero `|safe`, `mark_safe`, `format_html`, `innerHTML`, or `eval(` calls in templates or JavaScript; Django autoescaping neutralizes injected `<script>` tags in notes, cover letters, and job fields.
- **Django Admin Lockdown (Strengthened in Phase 9A):**
  - Read-only in Admin (`add=False, change=False, delete=False`): `CandidateTimelineEventAdmin`, `ClarificationThreadAdmin`, `CandidateFeedbackAdmin`, `HiringDecisionAdmin`, `CandidateAppealAdmin`, `OfferLetterAdmin`.
  - Phase 9A added read-only field locks on `JobApplicationAdmin` (`status`, `is_shortlisted`), `InterviewEvaluationAdmin` (`recommendation`, `recommendation_reason`, `is_draft`, `submitted_at`), and `OnboardingRecordAdmin` (`status`, `joining_confirmed_by`, `joining_confirmed_at`, `completed_by`, `completed_at`).
