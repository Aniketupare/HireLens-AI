import uuid

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.models import OrganizationMembership
from core.permissions import (
    candidate_access_required,
    get_org_object_or_404,
    org_role_required,
    parse_object_id,
)
from interviews.models import Interview, InterviewAssignment, InterviewTemplate
from interviews.views import _get_assigned_interview_or_403
from recruitment.models import CandidateProfile, JobApplication, ResumeDocument
from recruitment.services import get_or_create_personal_profile

from .forms import AIQuestionGeneratorForm, AIResumeSearchForm, AIAssistantChatForm
from .gemini_service import get_configured_model, is_ai_configured
from .models import AIArtifact, AssistantChatMessage
from .search_and_chat import run_ai_resume_search, run_recruitment_assistant_chat
from .services import (
    edit_ai_artifact_text,
    generate_candidate_overview,
    generate_feedback_draft,
    generate_followup_suggestions,
    generate_interview_question_suggestions,
    generate_interview_summary,
    run_ai_resume_analysis,
)


def _get_authorized_interview_for_ai(request, interview_id) -> tuple[Interview, bool]:
    """
    Allow organization HR/Senior HR OR assigned panel interviewers.
    Cross-org users get 404; unassigned same-org interviewers get 403.
    """
    org = request.active_org
    interview = get_org_object_or_404(
        Interview.objects.select_related(
            "application__job", "candidate_profile", "organization"
        ),
        org,
        pk=interview_id,
    )
    role = request.active_membership.role
    is_assigned = InterviewAssignment.objects.filter(
        organization=org, interview=interview, interviewer=request.user
    ).exists()
    if role == OrganizationMembership.Role.INTERVIEWER and not is_assigned:
        raise PermissionDenied("You are not assigned to this interview.")
    return interview, is_assigned


def _redirect_after_interview_ai(request, interview: Interview, is_assigned: bool):
    if request.active_membership.role == OrganizationMembership.Role.INTERVIEWER or is_assigned and request.POST.get("return_to") == "workspace":
        return redirect("interviews:interviewer_workspace", interview_id=interview.pk)
    return redirect("interviews:hr_interview_detail", interview_id=interview.pk)


# ---------------------------------------------------------------------------
# 1. AI Resume Analysis (Explicit HR & Candidate Actions)
# ---------------------------------------------------------------------------


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_trigger_resume_ai(request, candidate_id, resume_id):
    org = request.active_org
    candidate = get_org_object_or_404(CandidateProfile, org, pk=candidate_id)
    resume = get_org_object_or_404(
        ResumeDocument, org, pk=resume_id, candidate_profile=candidate
    )
    force = request.POST.get("force_refresh") == "1"
    artifact = run_ai_resume_analysis(
        resume, requested_by=request.user, force_refresh=force
    )
    if artifact.generation_status == AIArtifact.GenerationStatus.GENERATED:
        messages.success(
            request,
            f"AI structured extraction completed for {resume.original_filename} ({artifact.model_identifier}). Review fields carefully.",
        )
    else:
        messages.info(
            request,
            "AI unavailable — kept deterministic parser results as fallback.",
        )
    return redirect("recruitment:hr_candidate_detail", candidate_id=candidate.pk)


@require_POST
@candidate_access_required
def candidate_trigger_resume_ai(request, resume_id):
    personal_profile = get_or_create_personal_profile(request.user)
    parsed_id = parse_object_id(resume_id)
    if parsed_id is None:
        raise PermissionDenied("Invalid resume identifier.")
    resume = ResumeDocument.objects.filter(
        pk=parsed_id, personal_profile=personal_profile, organization__isnull=True
    ).first()
    if resume is None:
        raise PermissionDenied("You can only analyze your own uploaded resumes.")

    artifact = run_ai_resume_analysis(resume, requested_by=request.user, force_refresh=False)
    if artifact.generation_status == AIArtifact.GenerationStatus.GENERATED:
        # Fill empty personal profile fields safely for candidate review
        out = artifact.structured_output or {}
        changed = False
        if not personal_profile.professional_summary and out.get("professional_summary"):
            personal_profile.professional_summary = out["professional_summary"]
            changed = True
        if not personal_profile.technical_skills and out.get("technical_skills"):
            personal_profile.technical_skills = out["technical_skills"]
            changed = True
        if not personal_profile.education and out.get("education"):
            personal_profile.education = out["education"]
            changed = True
        if not personal_profile.experience and out.get("experience"):
            personal_profile.experience = out["experience"]
            changed = True
        if not personal_profile.projects and out.get("projects"):
            personal_profile.projects = out["projects"]
            changed = True
        if not personal_profile.portfolio_url and out.get("portfolio_url"):
            personal_profile.portfolio_url = out["portfolio_url"]
            changed = True
        if changed:
            personal_profile.save()
        messages.success(
            request,
            "AI extracted structured resume fields into your profile for review. Please verify and save any corrections.",
        )
    else:
        messages.info(
            request,
            "Gemini AI is currently unavailable; deterministic parser fields remain preserved.",
        )
    return redirect("recruitment:candidate_profile_edit")


# ---------------------------------------------------------------------------
# 2. AI Candidate Overview (HR Candidate Profile & Interviewer Workspace)
# ---------------------------------------------------------------------------


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_generate_candidate_overview(request, candidate_id):
    org = request.active_org
    candidate = get_org_object_or_404(CandidateProfile, org, pk=candidate_id)
    app = None
    if parsed_app_id := parse_object_id(request.POST.get("application_id", "")):
        app = get_org_object_or_404(
            JobApplication, org, pk=parsed_app_id, candidate_profile=candidate
        )
    artifact = generate_candidate_overview(
        organization=org,
        candidate_profile=candidate,
        requested_by=request.user,
        application=app,
        force_refresh=request.POST.get("force_refresh") == "1",
    )
    if artifact.generation_status == AIArtifact.GenerationStatus.GENERATED:
        messages.success(request, "AI Candidate Overview generated.")
    else:
        messages.info(request, "AI unavailable — deterministic overview fallback created.")
    return redirect("recruitment:hr_candidate_detail", candidate_id=candidate.pk)


@require_POST
@org_role_required(
    OrganizationMembership.Role.INTERVIEWER,
    OrganizationMembership.Role.HR,
    OrganizationMembership.Role.SENIOR_HR,
)
def workspace_generate_candidate_overview(request, interview_id):
    interview = _get_assigned_interview_or_403(request, interview_id)
    artifact = generate_candidate_overview(
        organization=interview.organization,
        candidate_profile=interview.candidate_profile,
        requested_by=request.user,
        application=interview.application,
        force_refresh=request.POST.get("force_refresh") == "1",
    )
    if artifact.generation_status == AIArtifact.GenerationStatus.GENERATED:
        messages.success(request, "AI Candidate Overview generated.")
    else:
        messages.info(request, "AI unavailable — deterministic overview fallback created.")
    return redirect("interviews:interviewer_workspace", interview_id=interview.pk)


# ---------------------------------------------------------------------------
# 3. AI Interview Question Suggestions (Custom Interview Builder)
# ---------------------------------------------------------------------------


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
    OrganizationMembership.Role.INTERVIEWER,
)
def template_ai_suggest_questions(request, template_id):
    org = request.active_org
    tpl = get_org_object_or_404(InterviewTemplate, org, pk=template_id)
    form = AIQuestionGeneratorForm(request.POST, organization=org)
    if form.is_valid():
        artifact = generate_interview_question_suggestions(
            organization=org,
            template=tpl,
            requested_by=request.user,
            job=form.cleaned_data.get("job"),
            candidate_profile=form.cleaned_data.get("candidate_profile"),
            categories=form.cleaned_data.get("categories"),
            difficulty=form.cleaned_data["difficulty"],
            count=form.cleaned_data["count"],
        )
        if artifact.generation_status == AIArtifact.GenerationStatus.GENERATED:
            messages.success(
                request,
                "AI suggested draft questions below. Edit, remove, or approve items before adding them to this template.",
            )
        else:
            messages.info(
                request,
                "Gemini AI unavailable — generated deterministic starter question drafts below.",
            )
    else:
        messages.error(request, "Please select valid question generation options.")
    return redirect("interviews:template_edit", template_id=tpl.pk)


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
    OrganizationMembership.Role.INTERVIEWER,
)
def template_ai_approve_question(request, template_id, artifact_id, index):
    org = request.active_org
    tpl = get_org_object_or_404(InterviewTemplate, org, pk=template_id)
    artifact = get_org_object_or_404(
        AIArtifact,
        org,
        pk=artifact_id,
        output_type=AIArtifact.OutputType.QUESTION_SUGGESTIONS,
    )
    items = list((artifact.structured_output or {}).get("questions") or [])
    if index < 0 or index >= len(items):
        messages.error(request, "Suggested question index not found.")
        return redirect("interviews:template_edit", template_id=tpl.pk)

    item = items[index]
    prompt = request.POST.get("prompt", item.get("prompt", "")).strip()
    expected_points = request.POST.get(
        "expected_points", item.get("expected_points", "")
    ).strip()
    if not prompt:
        messages.error(request, "Question prompt cannot be empty.")
        return redirect("interviews:template_edit", template_id=tpl.pk)

    questions = list(tpl.questions or [])
    questions.append(
        {
            "id": uuid.uuid4().hex[:12],
            "order": len(questions) + 1,
            "category": item.get("category", "technical"),
            "difficulty": item.get("difficulty", "medium"),
            "prompt": prompt,
            "expected_points": expected_points,
        }
    )
    tpl.questions = questions
    tpl.save(update_fields=["questions", "updated_at"])

    # Mark item approved without mutating past interview snapshots
    items[index] = {**item, "approved": True, "prompt": prompt, "expected_points": expected_points}
    artifact.structured_output = {**(artifact.structured_output or {}), "questions": items}
    artifact.review_status = AIArtifact.ReviewStatus.APPROVED
    artifact.reviewed_by = request.user
    from django.utils import timezone

    artifact.reviewed_at = timezone.now()
    artifact.save(
        update_fields=[
            "structured_output",
            "review_status",
            "reviewed_by",
            "reviewed_at",
            "updated_at",
        ]
    )
    messages.success(request, "Approved AI draft question added to template.")
    return redirect("interviews:template_edit", template_id=tpl.pk)


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
    OrganizationMembership.Role.INTERVIEWER,
)
def template_ai_remove_question(request, template_id, artifact_id, index):
    org = request.active_org
    tpl = get_org_object_or_404(InterviewTemplate, org, pk=template_id)
    artifact = get_org_object_or_404(
        AIArtifact,
        org,
        pk=artifact_id,
        output_type=AIArtifact.OutputType.QUESTION_SUGGESTIONS,
    )
    items = list((artifact.structured_output or {}).get("questions") or [])
    if 0 <= index < len(items):
        items.pop(index)
        artifact.structured_output = {**(artifact.structured_output or {}), "questions": items}
        artifact.save(update_fields=["structured_output", "updated_at"])
        messages.info(request, "Removed draft question suggestion.")
    return redirect("interviews:template_edit", template_id=tpl.pk)


# ---------------------------------------------------------------------------
# 4. Adaptive Follow-Ups, Interview Summary & Private Feedback Drafts
# ---------------------------------------------------------------------------


@require_POST
@org_role_required(
    OrganizationMembership.Role.INTERVIEWER,
    OrganizationMembership.Role.HR,
    OrganizationMembership.Role.SENIOR_HR,
)
def workspace_suggest_followups(request, interview_id):
    interview = _get_assigned_interview_or_403(request, interview_id)
    question_id = request.POST.get("question_id", "").strip()
    question_prompt = request.POST.get("question_prompt", "").strip()
    answer_notes = request.POST.get("answer_notes", "").strip()
    difficulty = request.POST.get("difficulty", "medium").strip()

    if not question_prompt and question_id:
        for q in interview.question_snapshot or []:
            if q.get("id") == question_id:
                question_prompt = q.get("prompt", "")
                difficulty = q.get("difficulty", difficulty)
                break

    try:
        artifact = generate_followup_suggestions(
            interview=interview,
            interviewer=request.user,
            question_id=question_id,
            question_prompt=question_prompt or "Technical discussion question",
            answer_notes=answer_notes,
            difficulty=difficulty,
        )
        if artifact.generation_status == AIArtifact.GenerationStatus.GENERATED:
            messages.success(request, "Adaptive follow-up suggestions generated for your panel notes.")
        else:
            messages.info(request, "AI unavailable — generated structured follow-up prompts as fallback.")
    except ValueError as exc:
        messages.error(request, str(exc))
    return redirect("interviews:interviewer_workspace", interview_id=interview.pk)


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
    OrganizationMembership.Role.INTERVIEWER,
)
def interview_generate_summary(request, interview_id):
    interview, is_assigned = _get_authorized_interview_for_ai(request, interview_id)
    artifact = generate_interview_summary(
        interview=interview,
        requested_by=request.user,
        force_refresh=request.POST.get("force_refresh") == "1",
    )
    if (artifact.structured_output or {}).get("insufficient_evidence"):
        messages.warning(
            request,
            artifact.structured_output.get(
                "insufficient_evidence_reason",
                "Insufficient evidence recorded to generate an interview summary.",
            ),
        )
    elif artifact.generation_status == AIArtifact.GenerationStatus.GENERATED:
        messages.success(request, "AI Interview Summary draft generated and archived in revision history.")
    else:
        messages.info(request, "Gemini unavailable — summary generated deterministically from recorded notes.")
    return _redirect_after_interview_ai(request, interview, is_assigned)


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
    OrganizationMembership.Role.INTERVIEWER,
)
def interview_edit_summary(request, interview_id, artifact_id):
    interview, is_assigned = _get_authorized_interview_for_ai(request, interview_id)
    artifact = get_org_object_or_404(
        AIArtifact,
        request.active_org,
        pk=artifact_id,
        interview=interview,
        output_type=AIArtifact.OutputType.INTERVIEW_SUMMARY,
    )
    try:
        edit_ai_artifact_text(
            artifact=artifact,
            text_key="narrative_summary",
            new_text=request.POST.get("edited_summary", ""),
            editor=request.user,
        )
        messages.success(request, "Human-edited interview summary saved (AI original preserved).")
    except ValueError as exc:
        messages.error(request, str(exc))
    return _redirect_after_interview_ai(request, interview, is_assigned)


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
    OrganizationMembership.Role.INTERVIEWER,
)
def interview_generate_feedback_draft(request, interview_id):
    interview, is_assigned = _get_authorized_interview_for_ai(request, interview_id)
    try:
        artifact = generate_feedback_draft(
            interview=interview, requested_by=request.user
        )
        if artifact.generation_status == AIArtifact.GenerationStatus.GENERATED:
            messages.success(
                request,
                "Private AI candidate feedback draft created. It will not be shared with the candidate until Phase 7 HR approval.",
            )
        else:
            messages.info(
                request,
                "Gemini unavailable — created deterministic private feedback draft.",
            )
    except ValueError as exc:
        messages.error(request, str(exc))
    return _redirect_after_interview_ai(request, interview, is_assigned)


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
    OrganizationMembership.Role.INTERVIEWER,
)
def interview_edit_feedback_draft(request, interview_id, artifact_id):
    interview, is_assigned = _get_authorized_interview_for_ai(request, interview_id)
    artifact = get_org_object_or_404(
        AIArtifact,
        request.active_org,
        pk=artifact_id,
        interview=interview,
        output_type=AIArtifact.OutputType.FEEDBACK_DRAFT,
    )
    try:
        edit_ai_artifact_text(
            artifact=artifact,
            text_key="draft_letter_text",
            new_text=request.POST.get("edited_feedback", ""),
            editor=request.user,
        )
        messages.success(
            request,
            "Feedback draft updated (remains private until HR approval in Phase 7).",
        )
    except ValueError as exc:
        messages.error(request, str(exc))
    return _redirect_after_interview_ai(request, interview, is_assigned)


# ---------------------------------------------------------------------------
# 5. AI Natural-Language Resume Search (HR / Senior HR)
# ---------------------------------------------------------------------------


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_ai_resume_search(request):
    org = request.active_org
    initial_q = request.GET.get("query", "").strip()
    form = AIResumeSearchForm(
        request.POST if request.method == "POST" else ({"query": initial_q} if initial_q else None)
    )
    artifact = None
    matches = []

    if (request.method == "POST" and form.is_valid()) or (request.method == "GET" and initial_q):
        query_text = form.cleaned_data["query"] if request.method == "POST" else initial_q
        artifact, matches = run_ai_resume_search(
            organization=org,
            natural_query=query_text,
            requested_by=request.user,
        )
        if artifact.generation_status == AIArtifact.GenerationStatus.FALLBACK:
            messages.info(
                request,
                "Gemini AI unavailable — executed deterministic keyword & stage search fallback.",
            )

    recent_searches = AIArtifact.objects.filter(
        organization=org, output_type=AIArtifact.OutputType.RESUME_SEARCH
    ).order_by("-generated_at")[:6]

    return render(
        request,
        "ai_assistant/hr_ai_search.html",
        {
            "form": form,
            "artifact": artifact,
            "matches": matches,
            "recent_searches": recent_searches,
            "ai_configured": is_ai_configured(),
            "configured_model": get_configured_model(),
        },
    )


# ---------------------------------------------------------------------------
# 6. AI Recruitment Assistant Chat (HR / Senior HR, Strictly Read-Only)
# ---------------------------------------------------------------------------


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_recruitment_assistant(request):
    org = request.active_org
    form = AIAssistantChatForm(request.POST or None)

    if request.method == "POST":
        if request.POST.get("action") == "clear_history":
            AssistantChatMessage.objects.filter(organization=org, user=request.user).delete()
            messages.info(request, "Cleared your assistant conversation history.")
            return redirect("ai_assistant:hr_recruitment_assistant")

        if form.is_valid():
            _, assistant_msg = run_recruitment_assistant_chat(
                organization=org,
                user=request.user,
                message_text=form.cleaned_data["message"],
            )
            if assistant_msg.generation_status == AIArtifact.GenerationStatus.FALLBACK:
                messages.info(
                    request,
                    "Gemini AI unavailable — replied using deterministic organization database stats.",
                )
            return redirect("ai_assistant:hr_recruitment_assistant")

    chat_messages = list(
        AssistantChatMessage.objects.filter(organization=org, user=request.user).order_by(
            "created_at"
        )
    )
    return render(
        request,
        "ai_assistant/hr_assistant.html",
        {
            "form": form,
            "chat_messages": chat_messages,
            "ai_configured": is_ai_configured(),
            "configured_model": get_configured_model(),
        },
    )
