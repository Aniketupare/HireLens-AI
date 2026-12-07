import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import OrganizationMembership
from ai_assistant.forms import AIQuestionGeneratorForm
from ai_assistant.gemini_service import is_ai_configured
from ai_assistant.models import AIArtifact
from core.permissions import (
    get_org_object_or_404,
    org_role_required,
    parse_object_id,
    scope_to_organization,
)
from github_analyzer.models import GitHubAnalysis
from recruitment.models import JobApplication, ResumeDocument

from .decision_forms import CandidateFeedbackForm, ClarificationReplyForm
from .forms import (
    InterviewEvaluationForm,
    InterviewTemplateForm,
    ManualMeetingLinkForm,
    RescheduleInterviewForm,
    ScheduleInterviewForm,
    TemplateQuestionForm,
)
from .models import (
    CandidateFeedback,
    ClarificationThread,
    Interview,
    InterviewAssignment,
    InterviewEvaluation,
    InterviewNote,
    InterviewTemplate,
)
from .providers import VideoProviderError
from .services import (
    cancel_interview,
    generate_interview_ics,
    generate_join_url_for_user,
    get_authorized_participant_role,
    mark_interview_completed,
    mark_interview_started,
    provision_daily_room,
    reschedule_interview,
    schedule_interview,
    submit_evaluation,
)


def _calendar_event_dict(interview: Interview, target_url: str) -> dict:
    return {
        "id": str(interview.pk),
        "title": f"{interview.title} ({interview.candidate_profile.full_name})",
        "start": interview.scheduled_start.isoformat(),
        "end": interview.scheduled_end.isoformat(),
        "url": target_url,
        "extendedProps": {
            "status": interview.get_status_display(),
            "round": f"Round {interview.round_number}: {interview.round_name}",
        },
    }


# ---------------------------------------------------------------------------
# HR & Senior HR: Interview Scheduling, Management & Calendar
# ---------------------------------------------------------------------------


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_interview_list(request):
    org = request.active_org
    status_filter = request.GET.get("status", "").strip()
    interviews = scope_to_organization(
        Interview.objects.select_related("application__job", "candidate_profile"),
        org,
    ).prefetch_related("assignments__interviewer", "evaluations")

    if status_filter == "upcoming":
        interviews = interviews.filter(
            status__in=[
                Interview.Status.SCHEDULED,
                Interview.Status.RESCHEDULED,
                Interview.Status.IN_PROGRESS,
            ]
        )
    elif status_filter in Interview.Status.values:
        interviews = interviews.filter(status=status_filter)

    paginator = Paginator(interviews.order_by("scheduled_start"), 15)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "interviews/hr_interview_list.html",
        {
            "page_obj": page_obj,
            "status_filter": status_filter,
            "status_choices": Interview.Status.choices,
        },
    )


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_schedule_interview(request, application_id=None):
    org = request.active_org
    preselected_app = None
    if application_id is not None:
        preselected_app = get_org_object_or_404(JobApplication, org, pk=application_id)

    form = ScheduleInterviewForm(
        request.POST or None,
        organization=org,
        preselected_app=preselected_app,
    )

    if request.method == "POST" and form.is_valid():
        custom_prompts = [
            line.strip()
            for line in form.cleaned_data.get("custom_questions_text", "").splitlines()
            if line.strip()
        ]
        try:
            interview = schedule_interview(
                organization=org,
                application=form.cleaned_data["application"],
                title=form.cleaned_data["title"],
                round_name=form.cleaned_data["round_name"],
                round_number=form.cleaned_data.get("round_number"),
                interviewers=list(form.cleaned_data["interviewers"]),
                scheduled_start=form.cleaned_data["scheduled_start"],
                duration_minutes=form.cleaned_data["duration_minutes"],
                timezone_name=form.cleaned_data["timezone_name"],
                instructions=form.cleaned_data.get("instructions", ""),
                created_by=request.user,
                template=form.cleaned_data.get("template"),
                custom_prompts=custom_prompts,
            )
            messages.success(
                request,
                f"Interview '{interview.title}' (Round {interview.round_number}) scheduled.",
            )
            return redirect("interviews:hr_interview_detail", interview_id=interview.pk)
        except ValidationError as exc:
            for msg in exc.messages:
                form.add_error(None, msg)

    return render(
        request,
        "interviews/hr_schedule_interview.html",
        {"form": form, "preselected_app": preselected_app},
    )


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_interview_detail(request, interview_id):
    org = request.active_org
    interview = get_org_object_or_404(
        Interview.objects.select_related(
            "application__job", "candidate_profile", "template", "created_by"
        ),
        org,
        pk=interview_id,
    )
    assignments = interview.assignments.select_related("interviewer").all()
    evaluations = interview.evaluations.select_related("interviewer").all()
    notes = interview.notes.select_related("interviewer").all()
    manual_form = ManualMeetingLinkForm(
        initial={
            "meeting_url": (
                interview.meeting_room_url
                if interview.meeting_provider == Interview.MeetingProvider.MANUAL_HTTPS
                else ""
            )
        }
    )

    latest_summary = (
        AIArtifact.objects.filter(
            organization=org,
            interview=interview,
            output_type=AIArtifact.OutputType.INTERVIEW_SUMMARY,
        )
        .order_by("-generated_at")
        .first()
    )
    latest_feedback = (
        AIArtifact.objects.filter(
            organization=org,
            interview=interview,
            output_type=AIArtifact.OutputType.FEEDBACK_DRAFT,
        )
        .order_by("-generated_at")
        .first()
    )

    return render(
        request,
        "interviews/hr_interview_detail.html",
        {
            "interview": interview,
            "assignments": assignments,
            "evaluations": evaluations,
            "notes": notes,
            "manual_form": manual_form,
            "can_join": interview.is_within_join_window(),
            "latest_summary": latest_summary,
            "latest_feedback": latest_feedback,
            "ai_configured": is_ai_configured(),
        },
    )


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_interview_create_room(request, interview_id):
    interview = get_org_object_or_404(Interview, request.active_org, pk=interview_id)
    try:
        _, reused = provision_daily_room(interview, request.user)
        if reused:
            messages.info(request, "Reused existing private Daily.co meeting room.")
        else:
            messages.success(request, "Private Daily.co meeting room created.")
    except (ValidationError, VideoProviderError) as exc:
        messages.error(request, str(exc))
    return redirect("interviews:hr_interview_detail", interview_id=interview.pk)


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_interview_manual_link(request, interview_id):
    interview = get_org_object_or_404(Interview, request.active_org, pk=interview_id)
    if interview.status in {Interview.Status.CANCELLED, Interview.Status.COMPLETED, Interview.Status.NO_SHOW}:
        messages.error(request, "Cannot attach a meeting link to a closed or cancelled interview.")
        return redirect("interviews:hr_interview_detail", interview_id=interview.pk)

    form = ManualMeetingLinkForm(request.POST)
    if form.is_valid():
        interview.meeting_provider = Interview.MeetingProvider.MANUAL_HTTPS
        interview.meeting_room_url = form.cleaned_data["meeting_url"]
        interview.meeting_room_name = ""
        interview.meeting_is_private = False
        interview.meeting_expires_at = None
        interview.save(
            update_fields=[
                "meeting_provider",
                "meeting_room_url",
                "meeting_room_name",
                "meeting_is_private",
                "meeting_expires_at",
                "updated_at",
            ]
        )
        messages.success(
            request,
            "Manual HTTPS meeting link saved (external link — not a private Daily.co room).",
        )
    else:
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, err)
    return redirect("interviews:hr_interview_detail", interview_id=interview.pk)


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_interview_reschedule(request, interview_id):
    org = request.active_org
    interview = get_org_object_or_404(Interview, org, pk=interview_id)
    form = RescheduleInterviewForm(
        request.POST or None,
        initial={
            "scheduled_start": interview.scheduled_start.strftime("%Y-%m-%dT%H:%M"),
            "duration_minutes": interview.duration_minutes,
            "timezone_name": interview.timezone_name,
        },
    )
    if request.method == "POST" and form.is_valid():
        try:
            reschedule_interview(
                interview=interview,
                new_start=form.cleaned_data["scheduled_start"],
                duration_minutes=form.cleaned_data["duration_minutes"],
                timezone_name=form.cleaned_data["timezone_name"],
                reason=form.cleaned_data.get("reason", ""),
                actor=request.user,
            )
            messages.success(request, "Interview rescheduled.")
            return redirect("interviews:hr_interview_detail", interview_id=interview.pk)
        except ValidationError as exc:
            for msg in exc.messages:
                form.add_error(None, msg)

    return render(
        request,
        "interviews/hr_interview_reschedule.html",
        {"interview": interview, "form": form},
    )


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_interview_cancel(request, interview_id):
    interview = get_org_object_or_404(Interview, request.active_org, pk=interview_id)
    reason = request.POST.get("reason", "").strip()
    try:
        cancel_interview(interview=interview, reason=reason, actor=request.user)
        messages.info(request, "Interview cancelled.")
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    return redirect("interviews:hr_interview_detail", interview_id=interview.pk)


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_interview_status_action(request, interview_id):
    interview = get_org_object_or_404(Interview, request.active_org, pk=interview_id)
    action = request.POST.get("action", "")
    if action == "start":
        mark_interview_started(interview, request.user)
        messages.success(request, "Interview marked In Progress.")
    elif action == "complete":
        mark_interview_completed(interview, request.user)
        messages.success(request, "Interview marked Completed.")
    elif action == "no_show":
        interview.status = Interview.Status.NO_SHOW
        interview.status_reason = request.POST.get("reason", "").strip() or "Participant did not attend."
        interview.save(update_fields=["status", "status_reason", "updated_at"])
        messages.info(request, "Interview marked as No-Show.")
    return redirect("interviews:hr_interview_detail", interview_id=interview.pk)


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_interview_calendar(request):
    return render(
        request,
        "interviews/calendar.html",
        {
            "calendar_title": f"{request.active_org.name} — Interview Calendar",
            "feed_url": reverse("interviews:hr_interview_calendar_feed"),
        },
    )


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_interview_calendar_feed(request):
    interviews = scope_to_organization(
        Interview.objects.select_related("candidate_profile"), request.active_org
    ).exclude(status=Interview.Status.CANCELLED)
    events = [
        _calendar_event_dict(
            iv, reverse("interviews:hr_interview_detail", args=[iv.pk])
        )
        for iv in interviews
    ]
    return JsonResponse(events, safe=False)


# ---------------------------------------------------------------------------
# Custom Interview Builder (HR & Interviewers within Organization)
# ---------------------------------------------------------------------------


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
    OrganizationMembership.Role.INTERVIEWER,
)
def template_list(request):
    templates = scope_to_organization(
        InterviewTemplate.objects.select_related("created_by"), request.active_org
    ).order_by("-updated_at")
    return render(
        request,
        "interviews/template_list.html",
        {"templates": templates},
    )


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
    OrganizationMembership.Role.INTERVIEWER,
)
def template_create(request):
    form = InterviewTemplateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        tpl = form.save(commit=False)
        tpl.organization = request.active_org
        tpl.created_by = request.user
        tpl.save()
        messages.success(request, f"Template '{tpl.name}' created. Add questions below.")
        return redirect("interviews:template_edit", template_id=tpl.pk)
    return render(
        request,
        "interviews/template_form.html",
        {"form": form, "is_edit": False},
    )


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
    OrganizationMembership.Role.INTERVIEWER,
)
def template_edit(request, template_id):
    tpl = get_org_object_or_404(InterviewTemplate, request.active_org, pk=template_id)
    tpl_form = InterviewTemplateForm(
        request.POST if request.POST.get("form_type") == "meta" else None,
        instance=tpl,
    )
    q_form = TemplateQuestionForm(
        request.POST if request.POST.get("form_type") == "add_question" else None
    )

    if request.method == "POST":
        form_type = request.POST.get("form_type")
        questions = list(tpl.questions or [])

        if form_type == "meta" and tpl_form.is_valid():
            tpl_form.save()
            messages.success(request, "Template details updated.")
            return redirect("interviews:template_edit", template_id=tpl.pk)

        if form_type == "add_question" and q_form.is_valid():
            questions.append(
                {
                    "id": uuid.uuid4().hex[:12],
                    "order": len(questions) + 1,
                    "category": q_form.cleaned_data["category"],
                    "difficulty": q_form.cleaned_data["difficulty"],
                    "prompt": q_form.cleaned_data["prompt"].strip(),
                    "expected_points": q_form.cleaned_data.get("expected_points", "").strip(),
                }
            )
            tpl.questions = questions
            tpl.save(update_fields=["questions", "updated_at"])
            messages.success(request, "Question added to template.")
            return redirect("interviews:template_edit", template_id=tpl.pk)

        if form_type == "edit_question":
            qid = request.POST.get("question_id", "")
            prompt = request.POST.get("prompt", "").strip()
            expected = request.POST.get("expected_points", "").strip()
            if prompt:
                for q in questions:
                    if q.get("id") == qid:
                        q["prompt"] = prompt
                        q["expected_points"] = expected
                        break
                tpl.questions = questions
                tpl.save(update_fields=["questions", "updated_at"])
                messages.success(request, "Question updated.")
            return redirect("interviews:template_edit", template_id=tpl.pk)

        if form_type in {"move_up", "move_down", "remove_question"}:
            qid = request.POST.get("question_id", "")
            idx = next((i for i, q in enumerate(questions) if q.get("id") == qid), None)
            if idx is not None:
                if form_type == "move_up" and idx > 0:
                    questions[idx - 1], questions[idx] = questions[idx], questions[idx - 1]
                elif form_type == "move_down" and idx < len(questions) - 1:
                    questions[idx + 1], questions[idx] = questions[idx], questions[idx + 1]
                elif form_type == "remove_question":
                    questions.pop(idx)
                for order_idx, q in enumerate(questions, start=1):
                    q["order"] = order_idx
                tpl.questions = questions
                tpl.save(update_fields=["questions", "updated_at"])
            return redirect("interviews:template_edit", template_id=tpl.pk)

    recent_q_artifacts = AIArtifact.objects.filter(
        organization=request.active_org,
        output_type=AIArtifact.OutputType.QUESTION_SUGGESTIONS,
    ).order_by("-generated_at")[:10]
    latest_q_suggestions = next(
        (
            art
            for art in recent_q_artifacts
            if (art.source_references or {}).get("template_id") == str(tpl.pk)
        ),
        None,
    )

    return render(
        request,
        "interviews/template_form.html",
        {
            "form": tpl_form,
            "q_form": q_form,
            "ai_q_form": AIQuestionGeneratorForm(organization=request.active_org),
            "latest_q_suggestions": latest_q_suggestions,
            "ai_configured": is_ai_configured(),
            "template": tpl,
            "is_edit": True,
        },
    )


# ---------------------------------------------------------------------------
# Interviewer Workspace & Calendar (Scoped strictly to assigned interviews)
# ---------------------------------------------------------------------------


def _get_assigned_interview_or_403(request, interview_id) -> Interview:
    org = request.active_org
    interview = get_org_object_or_404(
        Interview.objects.select_related(
            "application__job", "candidate_profile", "organization"
        ),
        org,
        pk=interview_id,
    )
    if not InterviewAssignment.objects.filter(
        organization=org, interview=interview, interviewer=request.user
    ).exists():
        raise PermissionDenied("You are not assigned to this interview.")
    return interview


@org_role_required(OrganizationMembership.Role.INTERVIEWER)
def interviewer_calendar(request):
    return render(
        request,
        "interviews/calendar.html",
        {
            "calendar_title": "My Assigned Interview Calendar",
            "feed_url": reverse("interviews:interviewer_calendar_feed"),
        },
    )


@org_role_required(OrganizationMembership.Role.INTERVIEWER)
def interviewer_calendar_feed(request):
    org = request.active_org
    assignments = (
        InterviewAssignment.objects.select_related("interview__candidate_profile")
        .filter(organization=org, interviewer=request.user)
        .exclude(interview__status=Interview.Status.CANCELLED)
    )
    events = [
        _calendar_event_dict(
            a.interview,
            reverse("interviews:interviewer_workspace", args=[a.interview.pk]),
        )
        for a in assignments
    ]
    return JsonResponse(events, safe=False)


@org_role_required(
    OrganizationMembership.Role.INTERVIEWER,
    OrganizationMembership.Role.HR,
    OrganizationMembership.Role.SENIOR_HR,
)
def interviewer_workspace(request, interview_id):
    org = request.active_org
    interview = _get_assigned_interview_or_403(request, interview_id)
    candidate = interview.candidate_profile
    job = interview.application.job

    latest_resume = (
        ResumeDocument.objects.filter(
            organization=org, candidate_profile=candidate
        )
        .order_by("-version_number")
        .first()
    )
    latest_github = (
        GitHubAnalysis.objects.filter(
            organization=org, candidate_profile=candidate
        )
        .order_by("-created_at")
        .first()
    )

    note_obj, _ = InterviewNote.objects.get_or_create(
        organization=org,
        interview=interview,
        interviewer=request.user,
        defaults={
            "question_responses": [
                {
                    "question_id": q.get("id", ""),
                    "prompt": q.get("prompt", ""),
                    "category": q.get("category", "technical"),
                    "difficulty": q.get("difficulty", "medium"),
                    "expected_points": q.get("expected_points", ""),
                    "asked": False,
                    "candidate_answer": "",
                }
                for q in (interview.question_snapshot or [])
            ],
            "is_draft": True,
        },
    )

    existing_eval = InterviewEvaluation.objects.filter(
        interview=interview, interviewer=request.user
    ).first()
    eval_initial = {}
    if existing_eval:
        eval_initial = {
            "technical_understanding_score": str(existing_eval.technical_understanding_score or ""),
            "problem_solving_score": str(existing_eval.problem_solving_score or ""),
            "communication_score": str(existing_eval.communication_score or ""),
            "strengths": existing_eval.strengths,
            "areas_for_improvement": existing_eval.areas_for_improvement,
            "assessment_evidence": existing_eval.assessment_evidence,
            "recommendation": existing_eval.recommendation,
            "recommendation_reason": existing_eval.recommendation_reason,
            "additional_comments": existing_eval.additional_comments,
        }
    eval_is_draft_post = (
        request.method == "POST"
        and request.POST.get("form_type") == "evaluation"
        and request.POST.get("eval_action") == "save_draft"
    )
    eval_form = InterviewEvaluationForm(
        request.POST if request.POST.get("form_type") == "evaluation" else None,
        is_draft=eval_is_draft_post,
        initial=None if request.POST.get("form_type") == "evaluation" else eval_initial,
    )

    if request.method == "POST":
        form_type = request.POST.get("form_type")

        if form_type == "save_notes":
            updated_responses = []
            for item in note_obj.question_responses or []:
                qid = item.get("question_id", "")
                updated_responses.append(
                    {
                        **item,
                        "asked": request.POST.get(f"asked_{qid}") == "on",
                        "candidate_answer": request.POST.get(f"answer_{qid}", "").strip(),
                    }
                )
            note_obj.question_responses = updated_responses
            note_obj.observations = request.POST.get("observations", "").strip()
            note_obj.is_draft = True
            note_obj.save()
            messages.success(request, "Interview notes saved as draft.")
            return redirect("interviews:interviewer_workspace", interview_id=interview.pk)

        if form_type == "start_interview":
            mark_interview_started(interview, request.user)
            messages.success(request, "Interview started.")
            return redirect("interviews:interviewer_workspace", interview_id=interview.pk)

        if form_type == "complete_interview":
            note_obj.is_draft = False
            note_obj.save(update_fields=["is_draft", "updated_at"])
            mark_interview_completed(interview, request.user)
            messages.success(request, "Interview marked completed. Please submit your evaluation.")
            return redirect("interviews:interviewer_workspace", interview_id=interview.pk)

        if form_type == "evaluation" and eval_form.is_valid():
            custom_scores = {}
            for criterion in interview.evaluation_criteria_snapshot or []:
                raw_val = request.POST.get(f"criterion_{criterion}", "").strip()
                if raw_val:
                    custom_scores[criterion] = raw_val
            _, is_revision = submit_evaluation(
                interview=interview,
                interviewer=request.user,
                technical_understanding_score=eval_form.cleaned_data.get(
                    "technical_understanding_score"
                ),
                problem_solving_score=eval_form.cleaned_data.get("problem_solving_score"),
                communication_score=eval_form.cleaned_data.get("communication_score"),
                custom_criteria_scores=custom_scores,
                strengths=eval_form.cleaned_data.get("strengths", ""),
                areas_for_improvement=eval_form.cleaned_data.get("areas_for_improvement", ""),
                assessment_evidence=eval_form.cleaned_data.get("assessment_evidence", ""),
                recommendation=eval_form.cleaned_data.get("recommendation", ""),
                recommendation_reason=eval_form.cleaned_data.get("recommendation_reason", ""),
                additional_comments=eval_form.cleaned_data.get("additional_comments", ""),
                is_draft=eval_is_draft_post,
            )
            if eval_is_draft_post:
                messages.info(request, "Evaluation saved as draft (not yet submitted to HR).")
            else:
                messages.success(
                    request,
                    "Evaluation revised." if is_revision else "Evaluation and recommendation submitted.",
                )
            return redirect("interviews:interviewer_workspace", interview_id=interview.pk)

    latest_overview = (
        AIArtifact.objects.filter(
            organization=org,
            candidate_profile=candidate,
            output_type=AIArtifact.OutputType.CANDIDATE_OVERVIEW,
        )
        .order_by("-generated_at")
        .first()
    )
    latest_followups = (
        AIArtifact.objects.filter(
            organization=org,
            interview=interview,
            output_type=AIArtifact.OutputType.FOLLOWUP_SUGGESTIONS,
        )
        .order_by("-generated_at")
        .first()
    )
    latest_summary = (
        AIArtifact.objects.filter(
            organization=org,
            interview=interview,
            output_type=AIArtifact.OutputType.INTERVIEW_SUMMARY,
        )
        .order_by("-generated_at")
        .first()
    )
    latest_feedback = (
        AIArtifact.objects.filter(
            organization=org,
            interview=interview,
            output_type=AIArtifact.OutputType.FEEDBACK_DRAFT,
        )
        .order_by("-generated_at")
        .first()
    )

    clarification_threads = list(
        ClarificationThread.objects.select_related("requested_by", "target_interviewer")
        .filter(organization=org, interview=interview)
        .order_by("-created_at")
    )
    verified_feedback = CandidateFeedback.objects.filter(
        organization=org, application=interview.application
    ).first()
    vf_initial = {}
    if verified_feedback:
        vf_initial = {
            "interview_round_label": verified_feedback.interview_round_label,
            "strengths": verified_feedback.strengths,
            "areas_for_improvement": verified_feedback.areas_for_improvement,
            "assessment_gaps": verified_feedback.assessment_gaps,
            "outcome_explanation": verified_feedback.outcome_explanation,
            "actionable_suggestions": verified_feedback.actionable_suggestions,
        }
    else:
        vf_initial = {
            "interview_round_label": f"Round {interview.round_number}: {interview.round_name}",
        }

    return render(
        request,
        "interviews/interviewer_workspace.html",
        {
            "interview": interview,
            "candidate": candidate,
            "job": job,
            "application": interview.application,
            "latest_resume": latest_resume,
            "latest_github": latest_github,
            "note_obj": note_obj,
            "existing_eval": existing_eval,
            "eval_form": eval_form,
            "can_join": interview.is_within_join_window(),
            "latest_overview": latest_overview,
            "latest_followups": latest_followups,
            "latest_summary": latest_summary,
            "latest_feedback": latest_feedback,
            "ai_configured": is_ai_configured(),
            "clarification_threads": clarification_threads,
            "clar_reply_form": ClarificationReplyForm(),
            "verified_feedback": verified_feedback,
            "verified_feedback_form": CandidateFeedbackForm(initial=vf_initial),
        },
    )


# ---------------------------------------------------------------------------
# Authorized Participant Join & Calendar ICS Export
# ---------------------------------------------------------------------------


@login_required
def join_interview(request, interview_id):
    interview = get_object_or_404(
        Interview.objects.select_related("organization", "candidate_profile", "application"),
        pk=interview_id,
    )
    try:
        join_url = generate_join_url_for_user(interview, request.user)
        return redirect(join_url)
    except PermissionDenied:
        raise
    except (ValidationError, VideoProviderError) as exc:
        messages.error(request, "; ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc))
        role = get_authorized_participant_role(interview, request.user)
        if role == "hr":
            return redirect("interviews:hr_interview_detail", interview_id=interview.pk)
        if role == "interviewer":
            return redirect("interviews:interviewer_workspace", interview_id=interview.pk)
        return redirect("core:candidate_dashboard")


@login_required
def download_interview_ics(request, interview_id):
    interview = get_object_or_404(
        Interview.objects.select_related("organization", "candidate_profile", "application__job"),
        pk=interview_id,
    )
    role = get_authorized_participant_role(interview, request.user)
    if role is None:
        raise PermissionDenied("You are not authorized to download this calendar invite.")

    ics_bytes = generate_interview_ics(interview, for_candidate=(role == "candidate"))
    response = HttpResponse(ics_bytes, content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="interview-round-{interview.round_number}.ics"'
    response["X-Content-Type-Options"] = "nosniff"
    return response
