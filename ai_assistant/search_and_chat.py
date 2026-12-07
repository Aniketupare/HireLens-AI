import re

from django.db.models import Q
from django.utils import timezone

from interviews.models import Interview, InterviewEvaluation
from recruitment.models import CandidateProfile, Job, JobApplication

from .gemini_service import GeminiClientService, GeminiError
from .models import AIArtifact, AssistantChatMessage
from .sanitizers import INJECTION_GUARD_INSTRUCTION, wrap_untrusted
from .schemas import RecruitmentAssistantResponseSchema, ResumeSearchFilterSchema

ALLOWLISTED_STOP_WORDS = {
    "find",
    "show",
    "search",
    "candidates",
    "candidate",
    "with",
    "and",
    "or",
    "for",
    "who",
    "have",
    "has",
    "skills",
    "skill",
    "experience",
    "in",
    "the",
    "developers",
    "developer",
    "engineers",
    "engineer",
}


def _fallback_parse_search_query(natural_query: str) -> dict:
    raw = (natural_query or "").strip()
    lowered = raw.lower()
    statuses = []
    shortlisted_only = False
    if "shortlisted" in lowered:
        shortlisted_only = True
        statuses.append("shortlisted")
    if "interview" in lowered:
        statuses.extend(["interview_scheduled", "interview_completed"])
    work_mode = None
    for mode in ("remote", "hybrid", "onsite"):
        if mode in lowered:
            work_mode = mode
            break

    tokens = [
        tok
        for tok in re.findall(r"[A-Za-z0-9+#.\-]{2,}", raw)
        if tok.lower() not in ALLOWLISTED_STOP_WORDS
        and tok.lower() not in {"shortlisted", "remote", "hybrid", "onsite"}
    ]
    return ResumeSearchFilterSchema(
        skills=tokens[:6],
        keywords=tokens[:6],
        application_statuses=list(dict.fromkeys(statuses)),
        shortlisted_only=shortlisted_only,
        work_mode=work_mode,
        has_github=True if "github" in lowered else None,
        explanation_summary=(
            f"Deterministic keyword & filter fallback parsed terms: {', '.join(tokens[:6]) or 'all candidates'}."
        ),
    ).model_dump()


def execute_validated_candidate_search(
    *,
    organization,
    filters: ResumeSearchFilterSchema,
) -> list[dict]:
    """
    Execute validated, allowlisted Django ORM queries strictly scoped to `organization`.
    Never executes AI-generated query syntax or accesses other organizations.
    """
    candidates_qs = CandidateProfile.objects.filter(organization=organization).prefetch_related(
        "applications__job"
    )
    if filters.location_contains:
        candidates_qs = candidates_qs.filter(
            location__icontains=filters.location_contains.strip()[:80]
        )
    if filters.has_github is True:
        candidates_qs = candidates_qs.exclude(github_url="")

    app_qs = JobApplication.objects.filter(organization=organization)
    if filters.shortlisted_only:
        app_qs = app_qs.filter(is_shortlisted=True)
    if filters.application_statuses:
        app_qs = app_qs.filter(status__in=filters.application_statuses)
    if filters.min_skill_match_percent is not None:
        app_qs = app_qs.filter(skill_match_percent__gte=filters.min_skill_match_percent)
    if filters.work_mode:
        app_qs = app_qs.filter(job__work_mode=filters.work_mode)
    if filters.job_title_contains:
        app_qs = app_qs.filter(job__title__icontains=filters.job_title_contains.strip()[:100])

    needs_app_filter = bool(
        filters.shortlisted_only
        or filters.application_statuses
        or filters.min_skill_match_percent is not None
        or filters.work_mode
        or filters.job_title_contains
    )
    if needs_app_filter:
        matching_candidate_ids = list(app_qs.values_list("candidate_profile_id", flat=True))
        candidates_qs = candidates_qs.filter(pk__in=matching_candidate_ids)

    candidates = list(candidates_qs.order_by("-updated_at")[:150])
    req_skills = [s.strip().lower() for s in filters.skills if s.strip()]
    keywords = [k.strip().lower() for k in filters.keywords if k.strip()]

    results = []
    for cand in candidates:
        cand_skills = [s.lower() for s in (cand.technical_skills or [])]
        searchable_blob = " ".join(
            [
                cand.full_name or "",
                cand.professional_summary or "",
                cand.location or "",
                " ".join(cand.technical_skills or []),
                " ".join(str(x) for x in (cand.experience or [])),
                " ".join(str(x) for x in (cand.projects or [])),
                " ".join(app.job.title for app in cand.applications.all()),
            ]
        ).lower()

        matched_skills = [
            s for s in filters.skills if any(s.lower() in cs or cs in s.lower() for cs in cand_skills) or s.lower() in searchable_blob
        ]
        matched_keywords = [k for k in keywords if k in searchable_blob]

        # Match policy: if skills requested, require all requested skills OR overlap when fallback used
        if req_skills and len(matched_skills) == 0 and not matched_keywords:
            continue
        if keywords and not req_skills and not matched_keywords:
            continue

        reasons = []
        if matched_skills:
            reasons.append(f"Skills match: {', '.join(matched_skills)}")
        elif matched_keywords:
            reasons.append(f"Keyword match: {', '.join(matched_keywords)}")
        apps = list(cand.applications.all())
        if apps:
            reasons.append(
                "Applications: "
                + ", ".join(f"{a.job.title} ({a.get_status_display()})" for a in apps[:3])
            )
        if cand.github_url:
            reasons.append("GitHub URL recorded")

        results.append(
            {
                "candidate": cand,
                "applications": apps,
                "matched_skills": matched_skills,
                "reasons": reasons or ["Matches organization application criteria."],
            }
        )

    # Sort deterministically by count of matched skills, then latest update (no AI ranking)
    results.sort(key=lambda r: (len(r["matched_skills"]), r["candidate"].updated_at), reverse=True)
    return results


def run_ai_resume_search(
    *,
    organization,
    natural_query: str,
    requested_by,
    gemini_service: GeminiClientService | None = None,
) -> tuple[AIArtifact, list[dict]]:
    cleaned_query = (natural_query or "").strip()
    if not cleaned_query:
        raise ValueError("Enter a search query.")

    system_instruction = (
        f"{INJECTION_GUARD_INSTRUCTION}\n"
        "TASK: Convert the HR user's natural-language candidate search query into a structured, allowlisted filter JSON object. "
        "NEVER output raw database queries, code, or demographic attributes."
    )
    user_input = wrap_untrusted("SEARCH_QUERY", cleaned_query, max_chars=500)
    service = gemini_service or GeminiClientService()

    try:
        validated, model_used = service.generate_structured(
            system_instruction=system_instruction,
            user_input=user_input,
            schema_cls=ResumeSearchFilterSchema,
            temperature=0.1,
        )
        gen_status = AIArtifact.GenerationStatus.GENERATED
        err_msg = ""
    except GeminiError as exc:
        validated = ResumeSearchFilterSchema.model_validate(_fallback_parse_search_query(cleaned_query))
        model_used = "deterministic-fallback"
        gen_status = AIArtifact.GenerationStatus.FALLBACK
        err_msg = str(exc)

    matches = execute_validated_candidate_search(organization=organization, filters=validated)
    payload = validated.model_dump()
    payload["result_count"] = len(matches)

    artifact = AIArtifact.objects.create(
        organization=organization,
        output_type=AIArtifact.OutputType.RESUME_SEARCH,
        generation_status=gen_status,
        review_status=AIArtifact.ReviewStatus.APPROVED,
        model_identifier=model_used,
        structured_output=payload,
        source_references={"query": cleaned_query[:300], "result_count": len(matches)},
        error_message=err_msg,
        requested_by=requested_by,
    )
    return artifact, matches


# ---------------------------------------------------------------------------
# Read-Only Organization Snapshot for AI Recruitment Assistant
# ---------------------------------------------------------------------------


def build_readonly_org_context(organization) -> dict:
    """Gather strictly organization-scoped, PII-minimized operational facts."""
    now = timezone.now()
    jobs = list(
        Job.objects.filter(organization=organization).order_by("-created_at")[:15]
    )
    apps_total = JobApplication.objects.filter(organization=organization).count()
    shortlisted_count = JobApplication.objects.filter(
        organization=organization, is_shortlisted=True
    ).count()
    upcoming_interviews = list(
        Interview.objects.select_related("candidate_profile", "application__job")
        .filter(
            organization=organization,
            status__in=Interview.ACTIVE_STATUSES,
            scheduled_start__gte=now,
        )
        .order_by("scheduled_start")[:10]
    )
    completed_without_eval = 0
    for iv in Interview.objects.filter(
        organization=organization, status=Interview.Status.COMPLETED
    )[:30]:
        if not InterviewEvaluation.objects.filter(interview=iv).exists():
            completed_without_eval += 1

    candidates_sample = list(
        CandidateProfile.objects.filter(organization=organization)
        .order_by("-updated_at")[:15]
    )

    return {
        "organization_name": organization.name,
        "jobs": [
            {
                "title": j.title,
                "status": j.status,
                "work_mode": j.work_mode,
                "required_skills": j.required_skills,
                "applications_count": j.applications.count(),
            }
            for j in jobs
        ],
        "applications_total": apps_total,
        "shortlisted_count": shortlisted_count,
        "upcoming_interviews": [
            {
                "title": iv.title,
                "candidate_name": iv.candidate_profile.full_name,
                "job_title": iv.application.job.title,
                "scheduled_start_utc": iv.scheduled_start.strftime("%Y-%m-%d %H:%M UTC"),
                "status": iv.status,
            }
            for iv in upcoming_interviews
        ],
        "pending_evaluation_interviews_count": completed_without_eval,
        "recent_candidates": [
            {
                "name": c.full_name,
                "skills": c.technical_skills[:8],
                "location": c.location,
            }
            for c in candidates_sample
        ],
    }


def run_recruitment_assistant_chat(
    *,
    organization,
    user,
    message_text: str,
    gemini_service: GeminiClientService | None = None,
) -> tuple[AssistantChatMessage, AssistantChatMessage]:
    cleaned_msg = (message_text or "").strip()
    if not cleaned_msg:
        raise ValueError("Please enter a question or drafting request.")

    user_msg = AssistantChatMessage.objects.create(
        organization=organization,
        user=user,
        role=AssistantChatMessage.Role.USER,
        content=cleaned_msg[:1500],
    )

    org_snapshot = build_readonly_org_context(organization)
    system_instruction = (
        f"{INJECTION_GUARD_INSTRUCTION}\n"
        "TASK: You are a read-only HR Recruitment Assistant for ONE organization only. "
        "Answer questions accurately using ONLY the provided ORGANIZATION_SNAPSHOT. "
        "You may draft job descriptions or interview question suggestions if explicitly asked. "
        "You MUST NOT claim to change application statuses, schedule interviews, reject candidates, send notifications, or access other organizations."
    )
    user_input = (
        f"ORGANIZATION_SNAPSHOT:\n{wrap_untrusted('ORG_DATA', str(org_snapshot), max_chars=5500)}\n\n"
        f"HR_USER_MESSAGE:\n{wrap_untrusted('HR_MSG', cleaned_msg, max_chars=1200)}"
    )

    service = gemini_service or GeminiClientService()
    try:
        validated, model_used = service.generate_structured(
            system_instruction=system_instruction,
            user_input=user_input,
            schema_cls=RecruitmentAssistantResponseSchema,
            temperature=0.25,
        )
        gen_status = AIArtifact.GenerationStatus.GENERATED
        payload = validated.model_dump()
        answer_text = validated.answer
    except GeminiError:
        gen_status = AIArtifact.GenerationStatus.FALLBACK
        model_used = "deterministic-fallback"
        jobs_list = ", ".join(
            f"{j['title']} ({j['status']}, {j['applications_count']} apps)"
            for j in org_snapshot["jobs"][:5]
        ) or "none"
        answer_text = (
            f"Gemini AI is currently unavailable; here is verified live data for {organization.name}: "
            f"{len(org_snapshot['jobs'])} recent job(s) [{jobs_list}], "
            f"{org_snapshot['applications_total']} total applications ({org_snapshot['shortlisted_count']} shortlisted), "
            f"{len(org_snapshot['upcoming_interviews'])} upcoming interview(s), and "
            f"{org_snapshot['pending_evaluation_interviews_count']} completed interview(s) awaiting evaluations."
        )
        payload = RecruitmentAssistantResponseSchema(
            answer=answer_text,
            draft_type="none",
            draft_content="",
            referenced_sections=["jobs", "applications", "interviews"],
        ).model_dump()

    assistant_msg = AssistantChatMessage.objects.create(
        organization=organization,
        user=user,
        role=AssistantChatMessage.Role.ASSISTANT,
        content=answer_text,
        structured_payload=payload,
        model_identifier=model_used,
        generation_status=gen_status,
    )
    return user_msg, assistant_msg
