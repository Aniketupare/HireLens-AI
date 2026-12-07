from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.models import OrganizationMembership
from ai_assistant.models import AIArtifact
from core.permissions import (
    candidate_access_required,
    get_org_object_or_404,
    org_role_required,
    parse_object_id,
    scope_to_organization,
)
from recruitment.models import CandidateTimelineEvent, JobApplication

from .decision_forms import (
    AppealResolutionForm,
    CandidateAppealForm,
    CandidateFeedbackForm,
    ClarificationReplyForm,
    ClarificationRequestForm,
    HiringDecisionForm,
)
from .decision_services import (
    create_clarification_thread,
    prefill_feedback_from_artifact,
    publish_candidate_feedback,
    reply_to_clarification_thread,
    resolve_clarification_thread,
    review_candidate_appeal,
    save_hiring_decision,
    save_verified_feedback_draft,
    submit_candidate_appeal,
    transition_feedback_workflow,
)
from .models import (
    CandidateAppeal,
    CandidateFeedback,
    ClarificationThread,
    HiringDecision,
    Interview,
    InterviewAssignment,
    InterviewEvaluation,
)
from .views import _get_assigned_interview_or_403


# ---------------------------------------------------------------------------
# HR & Senior HR: Pending Decisions & Review Hub
# ---------------------------------------------------------------------------


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_pending_decisions(request):
    org = request.active_org
    membership = request.active_membership

    candidates_for_decision = list(
        scope_to_organization(
            JobApplication.objects.select_related("job", "candidate_profile", "hiring_decision", "candidate_feedback"),
            org,
        )
        .exclude(
            status__in=[
                JobApplication.Status.SELECTED,
                JobApplication.Status.REJECTED,
                JobApplication.Status.OFFERED,
                JobApplication.Status.HIRED,
                JobApplication.Status.WITHDRAWN,
            ]
        )
        .order_by("-updated_at")[:40]
    )
    recent_decisions = list(
        scope_to_organization(
            HiringDecision.objects.select_related("application__job", "candidate_profile", "proposed_by", "approved_by"),
            org,
        ).order_by("-updated_at")[:25]
    )
    open_clarifications = list(
        scope_to_organization(
            ClarificationThread.objects.select_related("application__job", "application__candidate_profile", "target_interviewer"),
            org,
        )
        .exclude(status=ClarificationThread.Status.RESOLVED)
        .order_by("-updated_at")[:25]
    )
    feedback_queue = list(
        scope_to_organization(
            CandidateFeedback.objects.select_related("application__job", "application__candidate_profile"),
            org,
        )
        .filter(is_published=False)
        .order_by("-updated_at")[:25]
    )
    appeals = list(
        scope_to_organization(
            CandidateAppeal.objects.select_related("application__job", "candidate_profile", "reviewed_by"),
            org,
        ).order_by("-submitted_at")[:25]
    )

    return render(
        request,
        "interviews/hr_pending_decisions.html",
        {
            "membership": membership,
            "candidates_for_decision": candidates_for_decision,
            "recent_decisions": recent_decisions,
            "open_clarifications": open_clarifications,
            "feedback_queue": feedback_queue,
            "appeals": appeals,
        },
    )


# ---------------------------------------------------------------------------
# HR & Senior HR: Application Decision, Clarifications, Feedback & Appeals
# ---------------------------------------------------------------------------


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_application_decision(request, application_id):
    org = request.active_org
    membership = request.active_membership
    application = get_org_object_or_404(
        JobApplication.objects.select_related("job", "candidate_profile"),
        org,
        pk=application_id,
    )

    interviews = list(
        Interview.objects.select_related("created_by")
        .prefetch_related("assignments__interviewer")
        .filter(organization=org, application=application)
        .order_by("round_number", "scheduled_start")
    )
    evaluations = list(
        InterviewEvaluation.objects.select_related("interview", "interviewer")
        .filter(organization=org, interview__application=application)
        .order_by("interview__round_number", "submitted_at")
    )
    submitted_evaluations = [ev for ev in evaluations if not ev.is_draft]
    clarifications = list(
        ClarificationThread.objects.select_related(
            "requested_by", "target_interviewer", "resolved_by", "interview"
        )
        .filter(organization=org, application=application)
        .order_by("-created_at")
    )
    decision_obj = HiringDecision.objects.select_related(
        "proposed_by", "approved_by"
    ).filter(application=application).first()
    feedback = CandidateFeedback.objects.select_related(
        "interviewer_reviewed_by", "hr_reviewed_by", "approved_by", "published_by"
    ).filter(application=application).first()
    ai_feedback_artifacts = list(
        AIArtifact.objects.filter(
            organization=org,
            application=application,
            output_type=AIArtifact.OutputType.FEEDBACK_DRAFT,
        ).order_by("-generated_at")[:5]
    )
    appeals = list(
        CandidateAppeal.objects.select_related("reviewed_by")
        .filter(organization=org, application=application)
        .order_by("-submitted_at")
    )
    timeline_events = list(
        CandidateTimelineEvent.objects.filter(
            organization=org, application=application
        ).order_by("-created_at")[:25]
    )

    clar_form = ClarificationRequestForm(
        request.POST if request.POST.get("form_type") == "clarification_create" else None,
        evaluations=submitted_evaluations,
    )
    decision_initial = {}
    if decision_obj:
        decision_initial = {
            "decision": decision_obj.decision,
            "decision_reason": decision_obj.decision_reason,
        }
    decision_form = HiringDecisionForm(
        request.POST if request.POST.get("form_type") in {"propose_decision", "approve_decision"} else None,
        initial=None if request.POST.get("form_type") in {"propose_decision", "approve_decision"} else decision_initial,
    )
    fb_initial = {}
    if feedback:
        fb_initial = {
            "interview_round_label": feedback.interview_round_label,
            "strengths": feedback.strengths,
            "areas_for_improvement": feedback.areas_for_improvement,
            "assessment_gaps": feedback.assessment_gaps,
            "outcome_explanation": feedback.outcome_explanation,
            "actionable_suggestions": feedback.actionable_suggestions,
        }
    elif interviews:
        last_iv = interviews[-1]
        fb_initial = {
            "interview_round_label": f"Round {last_iv.round_number}: {last_iv.round_name}",
        }
    feedback_form = CandidateFeedbackForm(
        request.POST if request.POST.get("form_type") == "save_feedback" else None,
        initial=None if request.POST.get("form_type") == "save_feedback" else fb_initial,
    )
    appeal_form = AppealResolutionForm(
        request.POST if request.POST.get("form_type") == "resolve_appeal" else None
    )

    if request.method == "POST":
        form_type = request.POST.get("form_type", "")
        try:
            if form_type == "clarification_create" and clar_form.is_valid():
                eval_obj = None
                if parsed_ev_id := parse_object_id(
                    clar_form.cleaned_data.get("target_evaluation", "")
                ):
                    eval_obj = get_org_object_or_404(
                        InterviewEvaluation, org, pk=parsed_ev_id
                    )
                create_clarification_thread(
                    application=application,
                    requested_by=request.user,
                    actor_role=membership.role,
                    question=clar_form.cleaned_data["question"],
                    evaluation=eval_obj,
                    interview=interviews[-1] if (not eval_obj and interviews) else None,
                )
                messages.success(request, "Clarification request recorded and sent.")
                return redirect("interviews:hr_application_decision", application_id=application.pk)

            if form_type == "clarification_reply":
                thread = get_org_object_or_404(
                    ClarificationThread,
                    org,
                    pk=request.POST.get("thread_id"),
                    application=application,
                )
                reply_to_clarification_thread(
                    thread=thread,
                    author=request.user,
                    author_role=membership.role,
                    reply_body=request.POST.get("reply", ""),
                )
                messages.success(request, "Reply added to clarification thread.")
                return redirect("interviews:hr_application_decision", application_id=application.pk)

            if form_type == "clarification_resolve":
                thread = get_org_object_or_404(
                    ClarificationThread,
                    org,
                    pk=request.POST.get("thread_id"),
                    application=application,
                )
                resolve_clarification_thread(
                    thread=thread, resolver=request.user, resolver_role=membership.role
                )
                messages.success(request, "Clarification marked resolved.")
                return redirect("interviews:hr_application_decision", application_id=application.pk)

            if form_type == "import_ai_feedback":
                artifact = get_org_object_or_404(
                    AIArtifact,
                    org,
                    pk=request.POST.get("artifact_id"),
                    application=application,
                    output_type=AIArtifact.OutputType.FEEDBACK_DRAFT,
                )
                prefill_feedback_from_artifact(
                    application=application,
                    artifact=artifact,
                    actor=request.user,
                    actor_role=membership.role,
                    interview=artifact.interview,
                )
                messages.success(
                    request,
                    "AI feedback draft imported for human verification and editing.",
                )
                return redirect("interviews:hr_application_decision", application_id=application.pk)

            if form_type == "save_feedback" and feedback_form.is_valid():
                save_verified_feedback_draft(
                    application=application,
                    actor=request.user,
                    actor_role=membership.role,
                    strengths=feedback_form.cleaned_data.get("strengths", ""),
                    areas_for_improvement=feedback_form.cleaned_data.get(
                        "areas_for_improvement", ""
                    ),
                    assessment_gaps=feedback_form.cleaned_data.get("assessment_gaps", ""),
                    outcome_explanation=feedback_form.cleaned_data["outcome_explanation"],
                    actionable_suggestions=feedback_form.cleaned_data.get(
                        "actionable_suggestions", ""
                    ),
                    interview=interviews[-1] if interviews else None,
                    interview_round_label=feedback_form.cleaned_data.get(
                        "interview_round_label", ""
                    ),
                    changes_note=feedback_form.cleaned_data.get("changes_note", ""),
                )
                messages.success(request, "Candidate feedback draft saved cleanly.")
                return redirect("interviews:hr_application_decision", application_id=application.pk)

            if form_type in {"feedback_hr_review", "feedback_return", "feedback_approve"}:
                if feedback is None:
                    raise ValidationError("Save or import candidate feedback before reviewing or approving.")
                action_map = {
                    "feedback_hr_review": "hr_review",
                    "feedback_return": "return",
                    "feedback_approve": "approve",
                }
                transition_feedback_workflow(
                    feedback=feedback,
                    actor=request.user,
                    actor_role=membership.role,
                    action=action_map[form_type],
                    return_reason=request.POST.get("return_reason", ""),
                )
                messages.success(request, "Feedback review status updated.")
                return redirect("interviews:hr_application_decision", application_id=application.pk)

            if form_type == "feedback_publish":
                if feedback is None:
                    raise ValidationError("Create and approve candidate feedback before publishing.")
                publish_candidate_feedback(
                    feedback=feedback, actor=request.user, actor_role=membership.role
                )
                messages.success(request, "Verified feedback published and candidate notified.")
                return redirect("interviews:hr_application_decision", application_id=application.pk)

            if form_type in {"propose_decision", "approve_decision"} and decision_form.is_valid():
                action = "approve" if form_type == "approve_decision" else "propose"
                save_hiring_decision(
                    application=application,
                    actor=request.user,
                    actor_role=membership.role,
                    decision=decision_form.cleaned_data["decision"],
                    decision_reason=decision_form.cleaned_data["decision_reason"],
                    action=action,
                )
                messages.success(
                    request,
                    "Final hiring decision approved." if action == "approve" else "Decision proposal saved for Senior HR approval.",
                )
                return redirect("interviews:hr_application_decision", application_id=application.pk)

            if form_type == "appeal_under_review":
                appeal = get_org_object_or_404(
                    CandidateAppeal,
                    org,
                    pk=request.POST.get("appeal_id"),
                    application=application,
                )
                review_candidate_appeal(
                    appeal=appeal,
                    reviewer=request.user,
                    reviewer_role=membership.role,
                    status=CandidateAppeal.Status.UNDER_REVIEW,
                )
                messages.info(request, "Appeal marked Under Review.")
                return redirect("interviews:hr_application_decision", application_id=application.pk)

            if form_type == "resolve_appeal" and appeal_form.is_valid():
                appeal = get_org_object_or_404(
                    CandidateAppeal,
                    org,
                    pk=request.POST.get("appeal_id"),
                    application=application,
                )
                review_candidate_appeal(
                    appeal=appeal,
                    reviewer=request.user,
                    reviewer_role=membership.role,
                    status=CandidateAppeal.Status.RESOLVED,
                    resolution_outcome=appeal_form.cleaned_data["resolution_outcome"],
                    revised_decision=appeal_form.cleaned_data.get("revised_decision", ""),
                    hr_response=appeal_form.cleaned_data["hr_response"],
                )
                messages.success(request, "Candidate appeal resolved and recorded in history.")
                return redirect("interviews:hr_application_decision", application_id=application.pk)
        except ValidationError as exc:
            for msg in exc.messages:
                messages.error(request, msg)

    return render(
        request,
        "interviews/hr_application_decision.html",
        {
            "application": application,
            "candidate": application.candidate_profile,
            "membership": membership,
            "interviews": interviews,
            "evaluations": submitted_evaluations,
            "clarifications": clarifications,
            "clar_form": clar_form,
            "decision_obj": decision_obj,
            "decision_form": decision_form,
            "feedback": feedback,
            "feedback_form": feedback_form,
            "ai_feedback_artifacts": ai_feedback_artifacts,
            "appeals": appeals,
            "appeal_form": appeal_form,
            "timeline_events": timeline_events,
        },
    )


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_feedback_preview(request, application_id):
    org = request.active_org
    application = get_org_object_or_404(
        JobApplication.objects.select_related("job", "candidate_profile", "organization"),
        org,
        pk=application_id,
    )
    feedback = get_org_object_or_404(
        CandidateFeedback, org, application=application
    )
    return render(
        request,
        "interviews/hr_feedback_preview.html",
        {
            "application": application,
            "feedback": feedback,
            "membership": request.active_membership,
        },
    )


# ---------------------------------------------------------------------------
# Interviewer: Clarification Reply & Feedback Review
# ---------------------------------------------------------------------------


@require_POST
@org_role_required(
    OrganizationMembership.Role.INTERVIEWER,
    OrganizationMembership.Role.HR,
    OrganizationMembership.Role.SENIOR_HR,
)
def interviewer_clarification_reply(request, thread_id):
    org = request.active_org
    thread = get_org_object_or_404(
        ClarificationThread.objects.select_related("interview", "application"),
        org,
        pk=thread_id,
    )
    try:
        reply_to_clarification_thread(
            thread=thread,
            author=request.user,
            author_role=request.active_membership.role,
            reply_body=request.POST.get("reply", ""),
        )
        messages.success(request, "Clarification reply submitted.")
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    if thread.interview_id:
        return redirect("interviews:interviewer_workspace", interview_id=thread.interview_id)
    return redirect("core:interviewer_dashboard")


@require_POST
@org_role_required(
    OrganizationMembership.Role.INTERVIEWER,
    OrganizationMembership.Role.HR,
    OrganizationMembership.Role.SENIOR_HR,
)
def interviewer_feedback_review(request, interview_id):
    interview = _get_assigned_interview_or_403(request, interview_id)
    membership = request.active_membership
    action = request.POST.get("action", "save_and_review")

    try:
        if action == "import_ai":
            artifact = get_org_object_or_404(
                AIArtifact,
                interview.organization,
                pk=request.POST.get("artifact_id"),
                interview=interview,
                output_type=AIArtifact.OutputType.FEEDBACK_DRAFT,
            )
            prefill_feedback_from_artifact(
                application=interview.application,
                artifact=artifact,
                actor=request.user,
                actor_role=membership.role,
                interview=interview,
            )
            messages.success(
                request,
                "AI feedback draft loaded into human verification form. Review and edit before marking reviewed.",
            )
            return redirect("interviews:interviewer_workspace", interview_id=interview.pk)

        form = CandidateFeedbackForm(request.POST)
        if not form.is_valid():
            for errs in form.errors.values():
                for err in errs:
                    messages.error(request, err)
            return redirect("interviews:interviewer_workspace", interview_id=interview.pk)

        fb = save_verified_feedback_draft(
            application=interview.application,
            actor=request.user,
            actor_role=membership.role,
            strengths=form.cleaned_data.get("strengths", ""),
            areas_for_improvement=form.cleaned_data.get("areas_for_improvement", ""),
            assessment_gaps=form.cleaned_data.get("assessment_gaps", ""),
            outcome_explanation=form.cleaned_data["outcome_explanation"],
            actionable_suggestions=form.cleaned_data.get("actionable_suggestions", ""),
            interview=interview,
            interview_round_label=form.cleaned_data.get("interview_round_label", "")
            or f"Round {interview.round_number}: {interview.round_name}",
            changes_note=form.cleaned_data.get("changes_note", ""),
        )
        if action == "save_and_review":
            transition_feedback_workflow(
                feedback=fb,
                actor=request.user,
                actor_role=membership.role,
                action="interviewer_review",
            )
            messages.success(
                request,
                "Feedback saved and marked Interviewer Reviewed for HR review.",
            )
        else:
            messages.success(request, "Feedback draft saved internally.")
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages))
    return redirect("interviews:interviewer_workspace", interview_id=interview.pk)


# ---------------------------------------------------------------------------
# Candidate: Appeal Submission
# ---------------------------------------------------------------------------


@require_POST
@candidate_access_required
def candidate_submit_appeal(request, application_id):
    application = get_object_or_404(
        JobApplication.objects.select_related("organization", "candidate_profile", "job"),
        pk=application_id,
    )
    if application.candidate_profile.user_id != request.user.pk:
        raise PermissionDenied("You can only appeal your own applications.")

    form = CandidateAppealForm(request.POST)
    if form.is_valid():
        try:
            submit_candidate_appeal(
                application=application,
                candidate_user=request.user,
                appeal_reason=form.cleaned_data["appeal_reason"],
            )
            messages.success(
                request,
                "Your review request has been submitted to Senior HR.",
            )
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
    else:
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, err)
    return redirect("recruitment:candidate_application_detail", application_id=application.pk)
