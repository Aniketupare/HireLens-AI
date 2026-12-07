import copy
from typing import Any

from django.core.exceptions import PermissionDenied
from django.utils import timezone

from github_analyzer.models import GitHubAnalysis
from interviews.models import (
    Interview,
    InterviewAssignment,
    InterviewEvaluation,
    InterviewNote,
    InterviewTemplate,
)
from recruitment.models import (
    CandidateProfile,
    CandidateTimelineEvent,
    Job,
    JobApplication,
    ResumeDocument,
)
from recruitment.services import compute_skill_overlap, normalize_skill_list, record_timeline_event

from .gemini_service import GeminiClientService, GeminiError, is_ai_configured
from .models import AIArtifact
from .sanitizers import INJECTION_GUARD_INSTRUCTION, compute_context_fingerprint, wrap_untrusted
from .schemas import (
    CandidateOverviewSchema,
    FeedbackDraftSchema,
    FollowupSuggestionsSchema,
    InterviewSummarySchema,
    QuestionSuggestionsSchema,
    ResumeExtractionSchema,
)


def _get_gemini_service(gemini_service: GeminiClientService | None = None) -> GeminiClientService:
    return gemini_service or GeminiClientService()


def _reuse_cached_artifact(
    *,
    organization,
    output_type: str,
    fingerprint: str,
    candidate_profile=None,
    personal_profile=None,
    resume_document=None,
    interview=None,
) -> AIArtifact | None:
    if not fingerprint:
        return None
    qs = AIArtifact.objects.filter(
        output_type=output_type,
        input_fingerprint=fingerprint,
        generation_status=AIArtifact.GenerationStatus.GENERATED,
    )
    if organization is not None:
        qs = qs.filter(organization=organization)
    else:
        qs = qs.filter(organization__isnull=True)
    if candidate_profile is not None:
        qs = qs.filter(candidate_profile=candidate_profile)
    if personal_profile is not None:
        qs = qs.filter(personal_profile=personal_profile)
    if resume_document is not None:
        qs = qs.filter(resume_document=resume_document)
    if interview is not None:
        qs = qs.filter(interview=interview)
    return qs.order_by("-generated_at").first()


def _archive_previous_artifact(existing: AIArtifact) -> list[dict]:
    history = list(existing.revision_history or [])
    history.append(
        {
            "archived_at": timezone.now().isoformat(),
            "generation_status": existing.generation_status,
            "review_status": existing.review_status,
            "model_identifier": existing.model_identifier,
            "structured_output": copy.deepcopy(existing.structured_output),
            "human_edited_output": copy.deepcopy(existing.human_edited_output),
            "reviewed_by_name": (
                existing.reviewed_by.full_name if existing.reviewed_by else ""
            ),
        }
    )
    return history[-15:]


# ---------------------------------------------------------------------------
# 1. AI Resume Analysis (with Deterministic Fallback)
# ---------------------------------------------------------------------------


def _build_resume_fallback_output(resume: ResumeDocument) -> dict:
    parsed = dict(resume.parsed_data or {})
    return ResumeExtractionSchema(
        professional_summary="",
        technical_skills=list(parsed.get("skills") or []),
        education=list(parsed.get("education") or []),
        experience=list(parsed.get("experience") or []),
        projects=list(parsed.get("projects") or []),
        certifications=[],
        github_url=parsed.get("github_url", ""),
        portfolio_url=parsed.get("portfolio_url", ""),
        extraction_notes="Extracted via deterministic rule-based parser (Gemini AI unavailable or skipped).",
    ).model_dump()


def run_ai_resume_analysis(
    resume: ResumeDocument,
    *,
    requested_by=None,
    force_refresh: bool = False,
    gemini_service: GeminiClientService | None = None,
) -> AIArtifact:
    """
    Optionally extract structured resume fields via Gemini without overwriting
    or fabricating missing information, falling back cleanly to deterministic parsing.
    """
    fingerprint = compute_context_fingerprint(
        "resume_analysis",
        {"resume_id": str(resume.pk), "file_hash": resume.file_hash},
    )
    if not force_refresh:
        cached = _reuse_cached_artifact(
            organization=resume.organization,
            output_type=AIArtifact.OutputType.RESUME_ANALYSIS,
            fingerprint=fingerprint,
            resume_document=resume,
        )
        if cached:
            return cached

    service = _get_gemini_service(gemini_service)
    system_instruction = (
        f"{INJECTION_GUARD_INSTRUCTION}\n"
        "TASK: Extract ONLY facts explicitly stated in the resume text into JSON. "
        "Include professional_summary, technical_skills, education, experience, projects, certifications, github_url, and portfolio_url. "
        "Leave fields empty if not clearly present in the resume."
    )
    user_input = wrap_untrusted("RESUME_TEXT", resume.extracted_text or "", max_chars=7000)

    source_refs = {
        "resume_id": str(resume.pk),
        "version_number": resume.version_number,
        "original_filename": resume.original_filename,
    }

    try:
        validated, model_used = service.generate_structured(
            system_instruction=system_instruction,
            user_input=user_input,
            schema_cls=ResumeExtractionSchema,
        )
        payload = validated.model_dump()
        payload["technical_skills"] = normalize_skill_list(payload.get("technical_skills", []))
        gen_status = AIArtifact.GenerationStatus.GENERATED
        err_msg = ""

        # Merge AI structured fields safely into ResumeDocument.parsed_data
        parsed_data = dict(resume.parsed_data or {})
        parsed_data["extraction_method"] = "ai_gemini"
        parsed_data["professional_summary"] = payload.get("professional_summary", "")
        parsed_data["certifications"] = payload.get("certifications", [])
        if payload.get("technical_skills"):
            parsed_data["skills"] = normalize_skill_list(
                list(parsed_data.get("skills") or []) + list(payload["technical_skills"])
            )
        for list_field in ("education", "experience", "projects"):
            if not parsed_data.get(list_field) and payload.get(list_field):
                parsed_data[list_field] = payload[list_field]
        if not parsed_data.get("github_url") and payload.get("github_url"):
            parsed_data["github_url"] = payload["github_url"]
        if not parsed_data.get("portfolio_url") and payload.get("portfolio_url"):
            parsed_data["portfolio_url"] = payload["portfolio_url"]

        resume.parsed_data = parsed_data
        resume.extraction_source = ResumeDocument.ExtractionSource.AI_GEMINI
        resume.save(update_fields=["parsed_data", "extraction_source"])

        # Populate empty fields on linked CandidateProfile / PersonalProfile without overwriting HR edits
        if resume.candidate_profile_id:
            cp = resume.candidate_profile
            changed = False
            if not cp.professional_summary and payload.get("professional_summary"):
                cp.professional_summary = payload["professional_summary"]
                changed = True
            if not cp.technical_skills and payload.get("technical_skills"):
                cp.technical_skills = payload["technical_skills"]
                changed = True
            if not cp.education and payload.get("education"):
                cp.education = payload["education"]
                changed = True
            if not cp.experience and payload.get("experience"):
                cp.experience = payload["experience"]
                changed = True
            if not cp.projects and payload.get("projects"):
                cp.projects = payload["projects"]
                changed = True
            if not cp.portfolio_url and payload.get("portfolio_url"):
                cp.portfolio_url = payload["portfolio_url"]
                changed = True
            if changed:
                cp.needs_manual_confirmation = True
                cp.save()

    except GeminiError as exc:
        payload = _build_resume_fallback_output(resume)
        model_used = "deterministic-fallback"
        gen_status = AIArtifact.GenerationStatus.FALLBACK
        err_msg = str(exc)
        parsed_data = dict(resume.parsed_data or {})
        parsed_data["extraction_method"] = "fallback_deterministic"
        resume.parsed_data = parsed_data
        resume.extraction_source = ResumeDocument.ExtractionSource.FALLBACK_DETERMINISTIC
        resume.save(update_fields=["parsed_data", "extraction_source"])

    return AIArtifact.objects.create(
        organization=resume.organization,
        candidate_profile=resume.candidate_profile,
        personal_profile=resume.personal_profile,
        resume_document=resume,
        output_type=AIArtifact.OutputType.RESUME_ANALYSIS,
        generation_status=gen_status,
        review_status=AIArtifact.ReviewStatus.DRAFT,
        model_identifier=model_used,
        input_fingerprint=fingerprint,
        structured_output=payload,
        source_references=source_refs,
        error_message=err_msg,
        requested_by=requested_by,
    )


# ---------------------------------------------------------------------------
# 2. AI Candidate Overview
# ---------------------------------------------------------------------------


def _build_candidate_overview_fallback(
    candidate: CandidateProfile,
    applications: list[JobApplication],
    latest_resume: ResumeDocument | None,
    latest_github: GitHubAnalysis | None,
) -> dict:
    primary_app = applications[0] if applications else None
    matched = list(primary_app.matched_skills or []) if primary_app else []
    missing = list(primary_app.missing_required_skills or []) if primary_app else []
    skills = list(candidate.technical_skills or [])

    if latest_github and latest_github.availability_status == GitHubAnalysis.AvailabilityStatus.ANALYZED:
        repo_summary = (
            f"Public GitHub analyzed ({latest_github.skill_coverage.get('display_value', 'N/A')} verified skill coverage across "
            f"{len(latest_github.repositories or [])} inspected public repositories)."
        )
    elif latest_github:
        repo_summary = latest_github.status_message or "No public repository evidence analyzed."
    else:
        repo_summary = "No GitHub analysis has been run for this candidate."

    bg = candidate.professional_summary or (
        f"Candidate lists {len(skills)} skills ({', '.join(skills[:6]) or 'none listed'}) across {len(applications)} application(s)."
    )
    return CandidateOverviewSchema(
        candidate_background=bg[:1100],
        job_relevant_strengths=matched or skills[:5],
        skills_requiring_assessment=missing or ["Verify core role competencies during technical interview."],
        relevant_projects=[str(p)[:180] for p in (candidate.projects or [])[:4]],
        repository_evidence_summary=repo_summary,
        suggested_interview_focus=[
            f"Assess depth in {skill}." for skill in (missing[:3] or skills[:3] or ["problem solving"])
        ],
        missing_github_notice=(
            latest_github.neutral_notice
            if latest_github and latest_github.neutral_notice
            else "Missing or private GitHub evidence is treated neutrally and does not imply dishonesty."
        ),
    ).model_dump()


def generate_candidate_overview(
    *,
    organization,
    candidate_profile: CandidateProfile,
    requested_by,
    application: JobApplication | None = None,
    force_refresh: bool = False,
    gemini_service: GeminiClientService | None = None,
) -> AIArtifact:
    latest_resume = (
        ResumeDocument.objects.filter(
            organization=organization, candidate_profile=candidate_profile
        )
        .order_by("-version_number")
        .first()
    )
    apps = list(
        JobApplication.objects.select_related("job")
        .filter(organization=organization, candidate_profile=candidate_profile)
        .order_by("-applied_at")
    )
    if application is not None and application.organization_id == organization.id:
        apps = [application] + [a for a in apps if a.pk != application.pk]

    latest_github = (
        GitHubAnalysis.objects.filter(
            organization=organization, candidate_profile=candidate_profile
        )
        .order_by("-created_at")
        .first()
    )

    fingerprint = compute_context_fingerprint(
        "candidate_overview",
        {
            "candidate_id": str(candidate_profile.pk),
            "skills": candidate_profile.technical_skills,
            "resume_id": str(latest_resume.pk) if latest_resume else "",
            "github_id": str(latest_github.pk) if latest_github else "",
            "app_id": str(apps[0].pk) if apps else "",
        },
    )
    if not force_refresh:
        cached = _reuse_cached_artifact(
            organization=organization,
            output_type=AIArtifact.OutputType.CANDIDATE_OVERVIEW,
            fingerprint=fingerprint,
            candidate_profile=candidate_profile,
        )
        if cached:
            return cached

    primary_job = apps[0].job if apps else None
    job_context = (
        f"Title: {primary_job.title}\nRequired skills: {', '.join(primary_job.required_skills or [])}\n"
        f"Preferred skills: {', '.join(primary_job.preferred_skills or [])}"
        if primary_job
        else "General organization candidate review (no single target job selected)."
    )
    gh_context = (
        f"Status: {latest_github.availability_status}; Coverage: {latest_github.skill_coverage.get('display_value', 'N/A')}; "
        f"Notice: {latest_github.neutral_notice}; "
        f"Verified skills: {latest_github.skill_verification[:8]}"
        if latest_github
        else "No GitHub analysis performed. Missing GitHub evidence must be treated neutrally."
    )
    resume_excerpt = latest_resume.extracted_text if latest_resume else ""
    cand_context = (
        f"Confirmed skills: {', '.join(candidate_profile.technical_skills or [])}\n"
        f"Summary: {candidate_profile.professional_summary}\n"
        f"Experience: {candidate_profile.experience[:6]}\n"
        f"Projects: {candidate_profile.projects[:5]}\n"
        f"Applications: {[f'{a.job.title} ({a.status}, match {a.skill_match_percent}%)' for a in apps[:4]]}"
    )

    system_instruction = (
        f"{INJECTION_GUARD_INSTRUCTION}\n"
        "TASK: Produce a concise factual Candidate Overview for an HR reviewer or interviewer. "
        "Do NOT make hiring decisions (select/reject) and do NOT infer demographic attributes."
    )
    user_input = (
        f"TARGET_JOB:\n{wrap_untrusted('JOB', job_context, max_chars=1500)}\n\n"
        f"CANDIDATE_RECORD:\n{wrap_untrusted('CANDIDATE', cand_context, max_chars=2500)}\n\n"
        f"RESUME_EXCERPT:\n{wrap_untrusted('RESUME', resume_excerpt, max_chars=3500)}\n\n"
        f"GITHUB_EVIDENCE:\n{wrap_untrusted('GITHUB', gh_context, max_chars=1500)}"
    )

    service = _get_gemini_service(gemini_service)
    try:
        validated, model_used = service.generate_structured(
            system_instruction=system_instruction,
            user_input=user_input,
            schema_cls=CandidateOverviewSchema,
        )
        payload = validated.model_dump()
        gen_status = AIArtifact.GenerationStatus.GENERATED
        err_msg = ""
    except GeminiError as exc:
        payload = _build_candidate_overview_fallback(
            candidate_profile, apps, latest_resume, latest_github
        )
        model_used = "deterministic-fallback"
        gen_status = AIArtifact.GenerationStatus.FALLBACK
        err_msg = str(exc)

    artifact = AIArtifact.objects.create(
        organization=organization,
        candidate_profile=candidate_profile,
        application=apps[0] if apps else None,
        resume_document=latest_resume,
        job=primary_job,
        output_type=AIArtifact.OutputType.CANDIDATE_OVERVIEW,
        generation_status=gen_status,
        review_status=AIArtifact.ReviewStatus.DRAFT,
        model_identifier=model_used,
        input_fingerprint=fingerprint,
        structured_output=payload,
        source_references={
            "resume_id": str(latest_resume.pk) if latest_resume else None,
            "github_analysis_id": str(latest_github.pk) if latest_github else None,
            "application_ids": [str(a.pk) for a in apps[:4]],
        },
        error_message=err_msg,
        requested_by=requested_by,
    )

    record_timeline_event(
        organization=organization,
        candidate_profile=candidate_profile,
        application=apps[0] if apps else None,
        event_type=CandidateTimelineEvent.EventType.AI_OVERVIEW_GENERATED,
        event_title="AI candidate overview generated",
        event_description=f"Generated via {model_used} ({artifact.get_generation_status_display()}).",
        details={"artifact_id": str(artifact.pk), "model": model_used, "status": gen_status},
        responsible_user=requested_by,
        is_candidate_visible=False,
    )
    return artifact


# ---------------------------------------------------------------------------
# 3. AI Interview Question Generator (Custom Interview Builder)
# ---------------------------------------------------------------------------


def _build_question_suggestions_fallback(
    *,
    job: Job | None,
    candidate_profile: CandidateProfile | None,
    categories: list[str],
    difficulty: str,
    count: int,
) -> dict:
    cats = categories or ["technical", "project_based", "behavioral"]
    skills = list(job.required_skills or []) if job else []
    if not skills and candidate_profile:
        skills = list(candidate_profile.technical_skills or [])
    if not skills:
        skills = ["software engineering", "debugging", "system reliability"]

    suggestions = []
    for i in range(max(1, min(count, 6))):
        cat = cats[i % len(cats)]
        skill = skills[i % len(skills)]
        if cat == "project_based":
            prompt = f"Walk through an architecture trade-off you made in a project involving {skill}."
        elif cat == "resume_based":
            prompt = f"Describe a concrete challenge listed on your resume where you used {skill} and how you verified the outcome."
        elif cat == "behavioral":
            prompt = "Describe a time you received critical technical feedback and how you applied it."
        elif cat == "coding_discussion":
            prompt = f"How would you structure error handling, validation, and tests for a module built with {skill}?"
        else:
            prompt = f"Explain core design considerations and failure modes when working with {skill}."

        suggestions.append(
            {
                "category": cat,
                "difficulty": difficulty,
                "prompt": prompt,
                "expected_points": f"Clear reasoning grounded in real experience with {skill} and awareness of edge cases.",
                "evaluation_criteria": "Technical clarity, trade-off awareness, practical verification.",
            }
        )
    return QuestionSuggestionsSchema(questions=suggestions).model_dump()


def generate_interview_question_suggestions(
    *,
    organization,
    template: InterviewTemplate,
    requested_by,
    job: Job | None = None,
    candidate_profile: CandidateProfile | None = None,
    categories: list[str] | None = None,
    difficulty: str = "medium",
    count: int = 4,
    gemini_service: GeminiClientService | None = None,
) -> AIArtifact:
    valid_categories = [
        c
        for c in (categories or ["technical", "project_based", "behavioral"])
        if c
        in {
            "technical",
            "project_based",
            "resume_based",
            "behavioral",
            "coding_discussion",
        }
    ] or ["technical", "project_based", "behavioral"]
    safe_difficulty = difficulty if difficulty in {"easy", "medium", "hard"} else "medium"
    safe_count = max(1, min(int(count or 4), 6))

    latest_github = None
    latest_resume = None
    if candidate_profile is not None:
        latest_resume = (
            ResumeDocument.objects.filter(
                organization=organization, candidate_profile=candidate_profile
            )
            .order_by("-version_number")
            .first()
        )
        latest_github = (
            GitHubAnalysis.objects.filter(
                organization=organization, candidate_profile=candidate_profile
            )
            .order_by("-created_at")
            .first()
        )

    job_text = (
        f"Job Title: {job.title}\nRequired Skills: {', '.join(job.required_skills or [])}\n"
        f"Description: {job.description}\nResponsibilities: {job.responsibilities}"
        if job
        else f"Template Name: {template.name}\nRound Type: {template.get_round_type_display()}\nCriteria: {template.evaluation_criteria}"
    )
    cand_text = (
        f"Skills: {', '.join(candidate_profile.technical_skills or [])}\n"
        f"Projects: {candidate_profile.projects[:4]}\n"
        f"Resume text excerpt: {(latest_resume.extracted_text if latest_resume else '')[:2000]}\n"
        f"GitHub languages: {latest_github.languages_distribution if latest_github else 'N/A'}"
        if candidate_profile
        else "No specific candidate selected; align questions to the job requirements."
    )

    system_instruction = (
        f"{INJECTION_GUARD_INSTRUCTION}\n"
        "TASK: Generate job-specific interview question suggestions for human interviewers to review and approve. "
        f"Generate exactly {safe_count} questions across categories {valid_categories} at difficulty '{safe_difficulty}'. "
        "Include prompt, category, difficulty, expected_points, and evaluation_criteria."
    )
    user_input = (
        f"JOB_AND_TEMPLATE_CONTEXT:\n{wrap_untrusted('JOB_TEMPLATE', job_text, max_chars=2500)}\n\n"
        f"CANDIDATE_CONTEXT:\n{wrap_untrusted('CANDIDATE', cand_text, max_chars=2500)}"
    )

    service = _get_gemini_service(gemini_service)
    try:
        validated, model_used = service.generate_structured(
            system_instruction=system_instruction,
            user_input=user_input,
            schema_cls=QuestionSuggestionsSchema,
            temperature=0.35,
        )
        payload = validated.model_dump()
        gen_status = AIArtifact.GenerationStatus.GENERATED
        err_msg = ""
    except GeminiError as exc:
        payload = _build_question_suggestions_fallback(
            job=job,
            candidate_profile=candidate_profile,
            categories=valid_categories,
            difficulty=safe_difficulty,
            count=safe_count,
        )
        model_used = "deterministic-fallback"
        gen_status = AIArtifact.GenerationStatus.FALLBACK
        err_msg = str(exc)

    return AIArtifact.objects.create(
        organization=organization,
        candidate_profile=candidate_profile,
        job=job,
        output_type=AIArtifact.OutputType.QUESTION_SUGGESTIONS,
        generation_status=gen_status,
        review_status=AIArtifact.ReviewStatus.DRAFT,
        model_identifier=model_used,
        structured_output=payload,
        source_references={
            "template_id": str(template.pk),
            "job_id": str(job.pk) if job else None,
            "candidate_profile_id": str(candidate_profile.pk) if candidate_profile else None,
            "categories": valid_categories,
            "difficulty": safe_difficulty,
        },
        error_message=err_msg,
        requested_by=requested_by,
    )


# ---------------------------------------------------------------------------
# 4. Adaptive Follow-Up Question Suggestions (Interviewer Workspace)
# ---------------------------------------------------------------------------


def generate_followup_suggestions(
    *,
    interview: Interview,
    interviewer,
    question_id: str,
    question_prompt: str,
    answer_notes: str,
    difficulty: str = "medium",
    gemini_service: GeminiClientService | None = None,
) -> AIArtifact:
    if not InterviewAssignment.objects.filter(
        organization=interview.organization, interview=interview, interviewer=interviewer
    ).exists():
        raise PermissionDenied("Only assigned interviewers can generate follow-up questions.")

    safe_answer = (answer_notes or "").strip()
    if not safe_answer:
        raise ValueError("Enter candidate answer notes before requesting follow-up suggestions.")

    job = interview.application.job
    safe_diff = difficulty if difficulty in {"easy", "medium", "hard"} else "medium"
    system_instruction = (
        f"{INJECTION_GUARD_INSTRUCTION}\n"
        "TASK: Suggest 1 to 3 concise technical or behavioral follow-up questions for the human interviewer, "
        "strictly based on the original question, the candidate's recorded answer notes, and the job requirements. "
        "Do NOT speak directly to the candidate."
    )
    user_input = (
        f"JOB: {wrap_untrusted('JOB', f'{job.title} | Required: {job.required_skills}', max_chars=800)}\n"
        f"DIFFICULTY: {safe_diff}\n"
        f"ORIGINAL_QUESTION: {wrap_untrusted('QUESTION', question_prompt, max_chars=800)}\n"
        f"RECORDED_CANDIDATE_ANSWER: {wrap_untrusted('ANSWER', safe_answer, max_chars=2500)}"
    )

    service = _get_gemini_service(gemini_service)
    try:
        validated, model_used = service.generate_structured(
            system_instruction=system_instruction,
            user_input=user_input,
            schema_cls=FollowupSuggestionsSchema,
            temperature=0.3,
        )
        payload = validated.model_dump()
        gen_status = AIArtifact.GenerationStatus.GENERATED
        err_msg = ""
    except GeminiError as exc:
        payload = FollowupSuggestionsSchema(
            followups=[
                {
                    "prompt": "Can you walk through a concrete edge case or failure mode in what you just described?",
                    "rationale": "Probes depth beyond the initial explanation recorded in notes.",
                    "target_skill": ", ".join((job.required_skills or ["Problem Solving"])[:2]),
                },
                {
                    "prompt": "How did you test or measure whether that approach worked reliably in practice?",
                    "rationale": "Checks verification habits and practical ownership.",
                    "target_skill": "Verification & Testing",
                },
            ]
        ).model_dump()
        model_used = "deterministic-fallback"
        gen_status = AIArtifact.GenerationStatus.FALLBACK
        err_msg = str(exc)

    return AIArtifact.objects.create(
        organization=interview.organization,
        candidate_profile=interview.candidate_profile,
        application=interview.application,
        interview=interview,
        job=job,
        output_type=AIArtifact.OutputType.FOLLOWUP_SUGGESTIONS,
        generation_status=gen_status,
        review_status=AIArtifact.ReviewStatus.DRAFT,
        model_identifier=model_used,
        structured_output=payload,
        source_references={
            "interview_id": str(interview.pk),
            "question_id": question_id,
            "difficulty": safe_diff,
        },
        error_message=err_msg,
        requested_by=interviewer,
    )


# ---------------------------------------------------------------------------
# 5 & 6. AI Interview Summary & AI Candidate Feedback Draft
# ---------------------------------------------------------------------------


def _collect_interview_evidence(interview: Interview) -> dict[str, Any]:
    notes = list(InterviewNote.objects.filter(interview=interview))
    evals = list(InterviewEvaluation.objects.filter(interview=interview))
    asked_qa = []
    unasked_topics = []
    observations = []

    for note in notes:
        if (note.observations or "").strip():
            observations.append(note.observations.strip())
        for q in note.question_responses or []:
            ans = (q.get("candidate_answer") or "").strip()
            if q.get("asked") or ans:
                asked_qa.append(
                    {
                        "prompt": q.get("prompt", ""),
                        "answer": ans or "(Asked; no detailed answer note recorded)",
                    }
                )
            else:
                if q.get("prompt"):
                    unasked_topics.append(q["prompt"])

    eval_summaries = []
    for ev in evals:
        eval_summaries.append(
            {
                "strengths": ev.strengths,
                "areas_for_improvement": ev.areas_for_improvement,
                "recommendation_reason": ev.recommendation_reason,
                "scores": {
                    "technical": ev.technical_understanding_score,
                    "problem_solving": ev.problem_solving_score,
                    "communication": ev.communication_score,
                },
            }
        )

    has_meaningful_notes = bool(
        any(len(item["answer"]) >= 12 and not item["answer"].startswith("(Asked;") for item in asked_qa)
        or any(len(obs) >= 15 for obs in observations)
        or eval_summaries
    )
    return {
        "asked_qa": asked_qa,
        "unasked_topics": unasked_topics,
        "observations": observations,
        "evaluations": eval_summaries,
        "has_meaningful_notes": has_meaningful_notes,
    }


def generate_interview_summary(
    *,
    interview: Interview,
    requested_by,
    force_refresh: bool = False,
    gemini_service: GeminiClientService | None = None,
) -> AIArtifact:
    evidence = _collect_interview_evidence(interview)
    existing = (
        AIArtifact.objects.filter(
            organization=interview.organization,
            interview=interview,
            output_type=AIArtifact.OutputType.INTERVIEW_SUMMARY,
        )
        .order_by("-generated_at")
        .first()
    )

    if not evidence["has_meaningful_notes"]:
        payload = InterviewSummarySchema(
            insufficient_evidence=True,
            insufficient_evidence_reason=(
                "Insufficient evidence: no detailed candidate answer notes, observations, "
                "or submitted interviewer evaluations were recorded for this interview."
            ),
            topics_discussed=[q["prompt"] for q in evidence["asked_qa"]],
            unanswered_or_unassessed_topics=evidence["unasked_topics"][:10],
            narrative_summary=(
                "Insufficient interview evidence recorded. Complete candidate answer notes "
                "or panel evaluations before generating a factual interview summary."
            ),
        ).model_dump()
        gen_status = AIArtifact.GenerationStatus.FALLBACK
        model_used = "evidence-check"
        err_msg = ""
    else:
        service = _get_gemini_service(gemini_service)
        job = interview.application.job
        system_instruction = (
            f"{INJECTION_GUARD_INSTRUCTION}\n"
            "TASK: Summarize ONLY the recorded interview notes, asked Q&A, interviewer observations, and evaluations. "
            "If evidence is sparse or missing for any topic, list it under unanswered_or_unassessed_topics. "
            "If overall evidence is insufficient, set insufficient_evidence=true and never fabricate observations."
        )
        user_input = (
            f"ROLE_CRITERIA: {wrap_untrusted('JOB', f'{job.title} | {job.required_skills} | {interview.evaluation_criteria_snapshot}', max_chars=1200)}\n"
            f"ASKED_QA: {wrap_untrusted('QA', str(evidence['asked_qa']), max_chars=3500)}\n"
            f"UNASKED_TOPICS: {wrap_untrusted('UNASKED', str(evidence['unasked_topics']), max_chars=1200)}\n"
            f"OBSERVATIONS: {wrap_untrusted('OBS', str(evidence['observations']), max_chars=2000)}\n"
            f"HUMAN_EVALUATIONS: {wrap_untrusted('EVALS', str(evidence['evaluations']), max_chars=2500)}"
        )
        try:
            validated, model_used = service.generate_structured(
                system_instruction=system_instruction,
                user_input=user_input,
                schema_cls=InterviewSummarySchema,
            )
            payload = validated.model_dump()
            gen_status = AIArtifact.GenerationStatus.GENERATED
            err_msg = ""
        except GeminiError as exc:
            payload = InterviewSummarySchema(
                insufficient_evidence=False,
                topics_discussed=[q["prompt"] for q in evidence["asked_qa"][:8]],
                demonstrated_strengths=[e["strengths"] for e in evidence["evaluations"] if e.get("strengths")][:6],
                areas_requiring_improvement=[
                    e["areas_for_improvement"]
                    for e in evidence["evaluations"]
                    if e.get("areas_for_improvement")
                ][:6],
                assessment_evidence=evidence["observations"][:6],
                unanswered_or_unassessed_topics=evidence["unasked_topics"][:8],
                narrative_summary=(
                    "Generated deterministic summary from recorded notes and evaluations (Gemini unavailable). "
                    + (evidence["observations"][0] if evidence["observations"] else "")
                ).strip(),
            ).model_dump()
            model_used = "deterministic-fallback"
            gen_status = AIArtifact.GenerationStatus.FALLBACK
            err_msg = str(exc)

    history = _archive_previous_artifact(existing) if existing else []
    artifact = AIArtifact.objects.create(
        organization=interview.organization,
        candidate_profile=interview.candidate_profile,
        application=interview.application,
        interview=interview,
        job=interview.application.job,
        output_type=AIArtifact.OutputType.INTERVIEW_SUMMARY,
        generation_status=gen_status,
        review_status=AIArtifact.ReviewStatus.DRAFT,
        model_identifier=model_used,
        structured_output=payload,
        revision_history=history,
        source_references={
            "interview_id": str(interview.pk),
            "asked_count": len(evidence["asked_qa"]),
            "evaluation_count": len(evidence["evaluations"]),
        },
        error_message=err_msg,
        requested_by=requested_by,
    )
    record_timeline_event(
        organization=interview.organization,
        candidate_profile=interview.candidate_profile,
        application=interview.application,
        event_type=CandidateTimelineEvent.EventType.AI_SUMMARY_GENERATED,
        event_title=f"AI summary generated for Round {interview.round_number}",
        event_description=f"Summary status: {'Insufficient evidence' if payload.get('insufficient_evidence') else 'Draft ready for review'}.",
        details={"artifact_id": str(artifact.pk), "interview_id": str(interview.pk)},
        responsible_user=requested_by,
        is_candidate_visible=False,
    )
    return artifact


def edit_ai_artifact_text(
    *,
    artifact: AIArtifact,
    text_key: str,
    new_text: str,
    editor,
) -> AIArtifact:
    cleaned = (new_text or "").strip()
    if not cleaned:
        raise ValueError("Edited text cannot be empty.")

    history = list(artifact.revision_history or [])
    history.append(
        {
            "edited_at": timezone.now().isoformat(),
            "editor_name": editor.full_name,
            "previous_review_status": artifact.review_status,
            "previous_human_edited": copy.deepcopy(artifact.human_edited_output),
        }
    )
    edited_payload = dict(artifact.human_edited_output or {})
    edited_payload[text_key] = cleaned
    artifact.human_edited_output = edited_payload
    artifact.revision_history = history[-15:]
    artifact.review_status = AIArtifact.ReviewStatus.HUMAN_EDITED
    artifact.reviewed_by = editor
    artifact.reviewed_at = timezone.now()
    artifact.save(
        update_fields=[
            "human_edited_output",
            "revision_history",
            "review_status",
            "reviewed_by",
            "reviewed_at",
            "updated_at",
        ]
    )
    return artifact


def generate_feedback_draft(
    *,
    interview: Interview,
    requested_by,
    gemini_service: GeminiClientService | None = None,
) -> AIArtifact:
    """
    Generate a PRIVATE candidate-facing feedback draft from actual interview notes
    and evaluations. Strictly excludes InternalNotes, confidential criteria, and expected answers.
    """
    evidence = _collect_interview_evidence(interview)
    if not evidence["has_meaningful_notes"]:
        raise ValueError(
            "Record candidate answer notes, observations, or a structured evaluation before drafting feedback."
        )

    existing = (
        AIArtifact.objects.filter(
            organization=interview.organization,
            interview=interview,
            output_type=AIArtifact.OutputType.FEEDBACK_DRAFT,
        )
        .order_by("-generated_at")
        .first()
    )

    job = interview.application.job
    # Notice: expected_points, InternalNote, and private HR comments are intentionally omitted.
    system_instruction = (
        f"{INJECTION_GUARD_INSTRUCTION}\n"
        "TASK: Draft respectful, constructive, evidence-based candidate feedback for a human interviewer/HR reviewer to edit. "
        "CRITICAL PRIVACY RULES: This is an internal draft. Do NOT announce a final hiring decision (offer/rejection), "
        "do NOT disclose confidential internal scores, rubrics, expected answer keys, or other candidates."
    )
    user_input = (
        f"ROLE: {wrap_untrusted('ROLE', f'{job.title} | Required skills: {job.required_skills}', max_chars=900)}\n"
        f"DISCUSSED_QA_NOTES: {wrap_untrusted('QA', str(evidence['asked_qa']), max_chars=3000)}\n"
        f"OBSERVATIONS: {wrap_untrusted('OBS', str(evidence['observations']), max_chars=1800)}\n"
        f"EVALUATION_STRENGTHS_AND_GAPS: {wrap_untrusted('EVALS', str([{k: v for k, v in e.items() if k != 'scores'} for e in evidence['evaluations']]), max_chars=2000)}"
    )

    service = _get_gemini_service(gemini_service)
    try:
        validated, model_used = service.generate_structured(
            system_instruction=system_instruction,
            user_input=user_input,
            schema_cls=FeedbackDraftSchema,
        )
        payload = validated.model_dump()
        gen_status = AIArtifact.GenerationStatus.GENERATED
        err_msg = ""
    except GeminiError as exc:
        strengths = [e["strengths"] for e in evidence["evaluations"] if e.get("strengths")]
        improvements = [
            e["areas_for_improvement"]
            for e in evidence["evaluations"]
            if e.get("areas_for_improvement")
        ]
        if not strengths and evidence["observations"]:
            strengths = [evidence["observations"][0]]
        payload = FeedbackDraftSchema(
            candidate_strengths=strengths[:5] or ["Engaged with the interview discussion."],
            areas_for_improvement=improvements[:5] or ["Continue strengthening practical system trade-off examples."],
            assessment_gaps=[f"Topic not covered: {t[:120]}" for t in evidence["unasked_topics"][:3]],
            evidence_based_explanation=(
                "Draft generated deterministically from recorded interview observations and human evaluation summaries (Gemini unavailable)."
            ),
            actionable_suggestions=[
                "Practice walking through concrete implementation decisions, edge cases, and testing strategies."
            ],
            draft_letter_text=(
                f"Thank you for interviewing for {job.title}. Strengths observed: "
                f"{'; '.join(strengths[:2]) or 'recorded in interviewer notes'}. "
                f"Suggested growth areas: {'; '.join(improvements[:2]) or 'expand depth in key technical requirements'}."
            ),
        ).model_dump()
        model_used = "deterministic-fallback"
        gen_status = AIArtifact.GenerationStatus.FALLBACK
        err_msg = str(exc)

    history = _archive_previous_artifact(existing) if existing else []
    artifact = AIArtifact.objects.create(
        organization=interview.organization,
        candidate_profile=interview.candidate_profile,
        application=interview.application,
        interview=interview,
        job=job,
        output_type=AIArtifact.OutputType.FEEDBACK_DRAFT,
        generation_status=gen_status,
        review_status=AIArtifact.ReviewStatus.DRAFT,
        model_identifier=model_used,
        structured_output=payload,
        revision_history=history,
        source_references={
            "interview_id": str(interview.pk),
            "private_draft_only": True,
            "requires_phase7_hr_approval": True,
        },
        error_message=err_msg,
        requested_by=requested_by,
    )
    record_timeline_event(
        organization=interview.organization,
        candidate_profile=interview.candidate_profile,
        application=interview.application,
        event_type=CandidateTimelineEvent.EventType.AI_FEEDBACK_DRAFTED,
        event_title=f"Private AI feedback draft created for Round {interview.round_number}",
        event_description="Saved as private internal draft (not shared with candidate).",
        details={"artifact_id": str(artifact.pk), "interview_id": str(interview.pk)},
        responsible_user=requested_by,
        is_candidate_visible=False,
    )
    return artifact
