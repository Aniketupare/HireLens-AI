import copy

from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from accounts.models import OrganizationMembership
from ai_assistant.models import AIArtifact
from core.models import Notification
from core.services import create_notification
from recruitment.models import CandidateTimelineEvent, JobApplication
from recruitment.services import record_timeline_event

from .models import (
    CandidateAppeal,
    CandidateFeedback,
    ClarificationThread,
    HiringDecision,
    Interview,
    InterviewAssignment,
    InterviewEvaluation,
)


def _notify_hr_staff(
    organization,
    *,
    category: str,
    title: str,
    message: str,
    action_url: str = "",
    senior_only: bool = False,
):
    roles = (
        [OrganizationMembership.Role.SENIOR_HR]
        if senior_only
        else [OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR]
    )
    members = OrganizationMembership.objects.select_related("user").filter(
        organization=organization,
        role__in=roles,
        is_active=True,
    )
    for m in members:
        create_notification(
            organization=organization,
            recipient=m.user,
            category=category,
            title=title,
            message=message,
            action_url=action_url,
        )


# ---------------------------------------------------------------------------
# 1. Confidential HR Clarification Threads
# ---------------------------------------------------------------------------


def create_clarification_thread(
    *,
    application: JobApplication,
    requested_by,
    actor_role: str,
    question: str,
    interview: Interview | None = None,
    evaluation: InterviewEvaluation | None = None,
    target_interviewer=None,
) -> ClarificationThread:
    if actor_role not in {OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR}:
        raise PermissionDenied("Only HR and Senior HR can request clarifications.")
    cleaned_q = (question or "").strip()
    if not cleaned_q:
        raise ValidationError("Clarification question cannot be empty.")

    if evaluation is not None:
        interview = evaluation.interview
        target_interviewer = evaluation.interviewer

    thread = ClarificationThread.objects.create(
        organization=application.organization,
        application=application,
        interview=interview,
        evaluation=evaluation,
        requested_by=requested_by,
        target_interviewer=target_interviewer,
        question=cleaned_q,
        status=ClarificationThread.Status.OPEN,
    )

    record_timeline_event(
        organization=application.organization,
        candidate_profile=application.candidate_profile,
        application=application,
        event_type=CandidateTimelineEvent.EventType.CLARIFICATION_REQUESTED,
        event_title=f"HR clarification requested ({application.job.title})",
        event_description=cleaned_q,
        details={
            "thread_id": str(thread.pk),
            "interview_id": str(interview.pk) if interview else None,
            "target_interviewer_id": str(target_interviewer.pk) if target_interviewer else None,
        },
        responsible_user=requested_by,
        is_candidate_visible=False,
    )

    recipients = []
    if target_interviewer is not None:
        recipients = [target_interviewer]
    elif interview is not None:
        recipients = [
            a.interviewer
            for a in InterviewAssignment.objects.select_related("interviewer").filter(interview=interview)
        ]

    for user in recipients:
        action_url = (
            reverse("interviews:interviewer_workspace", args=[interview.pk])
            if interview
            else reverse("core:interviewer_dashboard")
        )
        create_notification(
            organization=application.organization,
            recipient=user,
            category=Notification.Category.CLARIFICATION_REQUESTED,
            title=f"Clarification requested: {application.candidate_profile.full_name}",
            message=cleaned_q[:240],
            action_url=action_url,
        )

    return thread


def reply_to_clarification_thread(
    *,
    thread: ClarificationThread,
    author,
    author_role: str,
    reply_body: str,
) -> ClarificationThread:
    cleaned_reply = (reply_body or "").strip()
    if not cleaned_reply:
        raise ValidationError("Reply cannot be empty.")

    is_hr = author_role in {OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR}
    is_target = thread.target_interviewer_id == author.pk
    is_panel = (
        thread.interview_id is not None
        and InterviewAssignment.objects.filter(
            organization=thread.organization,
            interview=thread.interview,
            interviewer=author,
        ).exists()
    )
    if not (is_hr or is_target or is_panel):
        raise PermissionDenied("You are not authorized to reply to this clarification thread.")

    replies = list(thread.replies or [])
    replies.append(
        {
            "author_id": str(author.pk),
            "author_name": author.full_name,
            "author_role": author_role,
            "body": cleaned_reply,
            "created_at": timezone.now().isoformat(),
        }
    )
    thread.replies = replies
    if thread.status == ClarificationThread.Status.OPEN and not is_hr:
        thread.status = ClarificationThread.Status.ANSWERED
    thread.save(update_fields=["replies", "status", "updated_at"])

    record_timeline_event(
        organization=thread.organization,
        candidate_profile=thread.application.candidate_profile,
        application=thread.application,
        event_type=CandidateTimelineEvent.EventType.CLARIFICATION_ANSWERED,
        event_title=f"Clarification answered by {author.full_name}",
        event_description=cleaned_reply,
        details={"thread_id": str(thread.pk)},
        responsible_user=author,
        is_candidate_visible=False,
    )

    if not is_hr:
        _notify_hr_staff(
            thread.organization,
            category=Notification.Category.CLARIFICATION_ANSWERED,
            title=f"Clarification reply: {thread.application.candidate_profile.full_name}",
            message=f"{author.full_name} replied: {cleaned_reply[:200]}",
            action_url=reverse("interviews:hr_application_decision", args=[thread.application_id]),
        )
    return thread


def resolve_clarification_thread(
    *,
    thread: ClarificationThread,
    resolver,
    resolver_role: str,
) -> ClarificationThread:
    if resolver_role not in {OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR}:
        raise PermissionDenied("Only HR and Senior HR can resolve clarifications.")
    thread.status = ClarificationThread.Status.RESOLVED
    thread.resolved_by = resolver
    thread.resolved_at = timezone.now()
    thread.save(update_fields=["status", "resolved_by", "resolved_at", "updated_at"])

    record_timeline_event(
        organization=thread.organization,
        candidate_profile=thread.application.candidate_profile,
        application=thread.application,
        event_type=CandidateTimelineEvent.EventType.CLARIFICATION_RESOLVED,
        event_title=f"Clarification resolved ({thread.application.job.title})",
        event_description=thread.question,
        details={"thread_id": str(thread.pk)},
        responsible_user=resolver,
        is_candidate_visible=False,
    )
    return thread


# ---------------------------------------------------------------------------
# 2. Candidate Feedback Verification & Strict Approval-Version Gate
# ---------------------------------------------------------------------------


def save_verified_feedback_draft(
    *,
    application: JobApplication,
    actor,
    actor_role: str,
    strengths: str,
    areas_for_improvement: str,
    assessment_gaps: str,
    outcome_explanation: str,
    actionable_suggestions: str,
    interview: Interview | None = None,
    interview_round_label: str = "",
    source_artifact: AIArtifact | None = None,
    source_type: str = CandidateFeedback.SourceType.MANUAL,
    changes_note: str = "",
) -> CandidateFeedback:
    is_hr = actor_role in {OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR}
    is_assigned_interviewer = InterviewAssignment.objects.filter(
        organization=application.organization,
        interview__application=application,
        interviewer=actor,
    ).exists()
    if not (is_hr or is_assigned_interviewer):
        raise PermissionDenied("You are not authorized to prepare feedback for this application.")

    cleaned_explanation = (outcome_explanation or "").strip()
    if not cleaned_explanation:
        raise ValidationError("A clear explanation of the outcome is required.")

    existing = CandidateFeedback.objects.filter(application=application).first()
    ai_snapshot = {}
    if source_artifact is not None:
        ai_snapshot = {
            "artifact_id": str(source_artifact.pk),
            "model": source_artifact.model_identifier,
            "generation_status": source_artifact.generation_status,
            "structured_output": copy.deepcopy(source_artifact.structured_output),
        }

    if existing is None:
        decision_obj = getattr(application, "hiring_decision", None)
        outcome_label = decision_obj.get_decision_display() if decision_obj else application.get_status_display()
        feedback = CandidateFeedback.objects.create(
            organization=application.organization,
            application=application,
            interview=interview,
            source_artifact=source_artifact,
            source_type=source_type,
            workflow_status=CandidateFeedback.WorkflowStatus.DRAFT,
            outcome_label=outcome_label,
            interview_round_label=(interview_round_label or "").strip(),
            strengths=(strengths or "").strip(),
            areas_for_improvement=(areas_for_improvement or "").strip(),
            assessment_gaps=(assessment_gaps or "").strip(),
            outcome_explanation=cleaned_explanation,
            actionable_suggestions=(actionable_suggestions or "").strip(),
            original_ai_snapshot=ai_snapshot,
            version_number=1,
        )
        record_timeline_event(
            organization=application.organization,
            candidate_profile=application.candidate_profile,
            application=application,
            event_type=CandidateTimelineEvent.EventType.FEEDBACK_GENERATED,
            event_title=f"Candidate feedback draft created ({feedback.get_source_type_display()})",
            event_description="Saved internally for human review; not visible to candidate.",
            details={"feedback_id": str(feedback.pk), "version": 1},
            responsible_user=actor,
            is_candidate_visible=False,
        )
        return feedback

    # Existing feedback edit: archive previous version and invalidate approval if content changed!
    old_hash = existing.compute_content_hash()
    was_approved_or_published = existing.workflow_status in {
        CandidateFeedback.WorkflowStatus.APPROVED,
        CandidateFeedback.WorkflowStatus.PUBLISHED,
    }
    history = list(existing.revision_history or [])
    history.append(
        {
            "version": existing.version_number,
            "edited_at": timezone.now().isoformat(),
            "editor_name": actor.full_name,
            "editor_role": actor_role,
            "previous_status": existing.workflow_status,
            "changes_note": changes_note or "Edited feedback content",
            "snapshot": {
                "strengths": existing.strengths,
                "areas_for_improvement": existing.areas_for_improvement,
                "assessment_gaps": existing.assessment_gaps,
                "outcome_explanation": existing.outcome_explanation,
                "actionable_suggestions": existing.actionable_suggestions,
            },
        }
    )

    existing.interview = interview or existing.interview
    existing.interview_round_label = (interview_round_label or "").strip()
    existing.strengths = (strengths or "").strip()
    existing.areas_for_improvement = (areas_for_improvement or "").strip()
    existing.assessment_gaps = (assessment_gaps or "").strip()
    existing.outcome_explanation = cleaned_explanation
    existing.actionable_suggestions = (actionable_suggestions or "").strip()
    if ai_snapshot and not existing.original_ai_snapshot:
        existing.original_ai_snapshot = ai_snapshot
    if source_artifact is not None:
        existing.source_artifact = source_artifact
        existing.source_type = source_type

    new_hash = existing.compute_content_hash()
    content_changed = new_hash != old_hash
    if content_changed:
        existing.version_number += 1
        if was_approved_or_published or existing.approved_by_id:
            # Invalidate prior approval cleanly so stale approval cannot be published!
            existing.invalidate_approval()
        existing.workflow_status = CandidateFeedback.WorkflowStatus.DRAFT

    existing.revision_history = history[-20:]
    existing.save()

    record_timeline_event(
        organization=application.organization,
        candidate_profile=application.candidate_profile,
        application=application,
        event_type=CandidateTimelineEvent.EventType.FEEDBACK_EDITED,
        event_title=f"Candidate feedback edited (v{existing.version_number})",
        event_description=(
            "Prior approval invalidated; new human review required before publication."
            if content_changed and was_approved_or_published
            else (changes_note or "Updated private feedback draft.")
        ),
        details={
            "feedback_id": str(existing.pk),
            "version": existing.version_number,
            "approval_invalidated": bool(content_changed and was_approved_or_published),
        },
        responsible_user=actor,
        is_candidate_visible=False,
    )
    return existing


def prefill_feedback_from_artifact(
    *,
    application: JobApplication,
    artifact: AIArtifact,
    actor,
    actor_role: str,
    interview: Interview | None = None,
) -> CandidateFeedback:
    out = artifact.structured_output or {}
    edited = (artifact.human_edited_output or {}).get("draft_letter_text")
    strengths = "\n".join(out.get("candidate_strengths") or [])
    improvements = "\n".join(out.get("areas_for_improvement") or [])
    gaps = "\n".join(out.get("assessment_gaps") or [])
    explanation = edited or out.get("evidence_based_explanation") or out.get("draft_letter_text") or ""
    suggestions = "\n".join(out.get("actionable_suggestions") or [])
    round_label = f"Round {interview.round_number}: {interview.round_name}" if interview else ""
    return save_verified_feedback_draft(
        application=application,
        actor=actor,
        actor_role=actor_role,
        strengths=strengths,
        areas_for_improvement=improvements,
        assessment_gaps=gaps,
        outcome_explanation=explanation or "Feedback drafted from interview notes.",
        actionable_suggestions=suggestions,
        interview=interview,
        interview_round_label=round_label,
        source_artifact=artifact,
        source_type=CandidateFeedback.SourceType.AI_ASSISTED,
        changes_note="Imported AI feedback draft for human verification",
    )


def transition_feedback_workflow(
    *,
    feedback: CandidateFeedback,
    actor,
    actor_role: str,
    action: str,
    return_reason: str = "",
) -> CandidateFeedback:
    app = feedback.application
    if action == "interviewer_review":
        is_hr = actor_role in {OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR}
        is_assigned = InterviewAssignment.objects.filter(
            organization=feedback.organization,
            interview__application=app,
            interviewer=actor,
        ).exists()
        if not (is_hr or is_assigned):
            raise PermissionDenied("Only assigned interviewers or HR can mark interviewer review complete.")
        feedback.workflow_status = CandidateFeedback.WorkflowStatus.INTERVIEWER_REVIEWED
        feedback.interviewer_reviewed_by = actor
        feedback.interviewer_reviewed_at = timezone.now()
        feedback.return_reason = ""
        feedback.save()
        record_timeline_event(
            organization=feedback.organization,
            candidate_profile=app.candidate_profile,
            application=app,
            event_type=CandidateTimelineEvent.EventType.FEEDBACK_REVIEWED,
            event_title=f"Feedback reviewed by interviewer ({actor.full_name})",
            details={"feedback_id": str(feedback.pk), "version": feedback.version_number},
            responsible_user=actor,
            is_candidate_visible=False,
        )
        _notify_hr_staff(
            feedback.organization,
            category=Notification.Category.FEEDBACK_READY_FOR_REVIEW,
            title=f"Feedback ready for HR review: {app.candidate_profile.full_name}",
            message=f"{actor.full_name} marked feedback v{feedback.version_number} reviewed.",
            action_url=reverse("interviews:hr_application_decision", args=[app.pk]),
        )
        return feedback

    if action == "hr_review":
        if actor_role not in {OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR}:
            raise PermissionDenied("Only HR or Senior HR can complete HR feedback review.")
        feedback.workflow_status = CandidateFeedback.WorkflowStatus.HR_REVIEWED
        feedback.hr_reviewed_by = actor
        feedback.hr_reviewed_at = timezone.now()
        feedback.return_reason = ""
        feedback.save()
        record_timeline_event(
            organization=feedback.organization,
            candidate_profile=app.candidate_profile,
            application=app,
            event_type=CandidateTimelineEvent.EventType.FEEDBACK_REVIEWED,
            event_title=f"Feedback HR-reviewed by {actor.full_name}",
            details={"feedback_id": str(feedback.pk), "version": feedback.version_number},
            responsible_user=actor,
            is_candidate_visible=False,
        )
        _notify_hr_staff(
            feedback.organization,
            category=Notification.Category.FEEDBACK_READY_FOR_REVIEW,
            title=f"Feedback ready for Senior HR approval: {app.candidate_profile.full_name}",
            message=f"Feedback v{feedback.version_number} is awaiting Senior HR approval.",
            action_url=reverse("interviews:hr_application_decision", args=[app.pk]),
            senior_only=True,
        )
        return feedback

    if action == "return":
        if actor_role not in {OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR}:
            raise PermissionDenied("Only HR or Senior HR can return feedback for correction.")
        cleaned_reason = (return_reason or "").strip()
        if not cleaned_reason:
            raise ValidationError("Please explain what needs correction when returning feedback.")
        feedback.invalidate_approval()
        feedback.workflow_status = CandidateFeedback.WorkflowStatus.RETURNED
        feedback.return_reason = cleaned_reason
        feedback.save()
        record_timeline_event(
            organization=feedback.organization,
            candidate_profile=app.candidate_profile,
            application=app,
            event_type=CandidateTimelineEvent.EventType.FEEDBACK_RETURNED,
            event_title=f"Feedback returned for correction by {actor.full_name}",
            event_description=cleaned_reason,
            details={"feedback_id": str(feedback.pk), "version": feedback.version_number},
            responsible_user=actor,
            is_candidate_visible=False,
        )
        if feedback.interviewer_reviewed_by:
            create_notification(
                organization=feedback.organization,
                recipient=feedback.interviewer_reviewed_by,
                category=Notification.Category.FEEDBACK_RETURNED,
                title=f"Feedback returned for edits: {app.candidate_profile.full_name}",
                message=cleaned_reason,
                action_url=reverse("interviews:hr_application_decision", args=[app.pk]),
            )
        return feedback

    if action == "approve":
        if actor_role != OrganizationMembership.Role.SENIOR_HR:
            raise PermissionDenied("Only Senior HR / Organization Admin can approve candidate feedback.")
        if not (feedback.outcome_explanation or "").strip():
            raise ValidationError("Feedback must contain an outcome explanation before approval.")
        feedback.workflow_status = CandidateFeedback.WorkflowStatus.APPROVED
        feedback.approved_by = actor
        feedback.approved_at = timezone.now()
        feedback.approved_version_number = feedback.version_number
        feedback.approved_content_hash = feedback.compute_content_hash()
        feedback.return_reason = ""
        feedback.save()
        record_timeline_event(
            organization=feedback.organization,
            candidate_profile=app.candidate_profile,
            application=app,
            event_type=CandidateTimelineEvent.EventType.FEEDBACK_APPROVED,
            event_title=f"Candidate feedback v{feedback.version_number} approved by Senior HR",
            event_description="Verified version locked for publication.",
            details={"feedback_id": str(feedback.pk), "version": feedback.version_number},
            responsible_user=actor,
            is_candidate_visible=False,
        )
        return feedback

    raise ValidationError("Unsupported feedback workflow action.")


def publish_candidate_feedback(
    *,
    feedback: CandidateFeedback,
    actor,
    actor_role: str,
) -> CandidateFeedback:
    if actor_role != OrganizationMembership.Role.SENIOR_HR:
        raise PermissionDenied("Only Senior HR / Organization Admin can publish candidate feedback.")
    app = feedback.application
    decision = HiringDecision.objects.filter(
        application=app, status=HiringDecision.WorkflowStatus.APPROVED
    ).first()
    if decision is None:
        raise ValidationError(
            "Approve the final hiring decision before publishing feedback to the candidate."
        )
    if feedback.is_published:
        raise ValidationError("Candidate feedback has already been published for this application.")
    if not feedback.is_exact_approved_version():
        raise ValidationError(
            "Feedback must be approved on its current unedited version before publication."
        )

    feedback.outcome_label = decision.get_decision_display()
    feedback.workflow_status = CandidateFeedback.WorkflowStatus.PUBLISHED
    feedback.is_published = True
    feedback.published_by = actor
    feedback.published_at = timezone.now()
    feedback.save()

    record_timeline_event(
        organization=feedback.organization,
        candidate_profile=app.candidate_profile,
        application=app,
        event_type=CandidateTimelineEvent.EventType.FEEDBACK_PUBLISHED,
        event_title=f"Candidate feedback published ({app.job.title})",
        event_description=f"Published v{feedback.version_number} by {actor.full_name}.",
        details={"feedback_id": str(feedback.pk), "version": feedback.version_number},
        responsible_user=actor,
        is_candidate_visible=True,
    )

    if app.candidate_profile.user_id:
        create_notification(
            organization=feedback.organization,
            recipient=app.candidate_profile.user,
            category=Notification.Category.FEEDBACK_PUBLISHED,
            title=f"Feedback published: {app.job.title}",
            message=f"{feedback.organization.name} published verified feedback for your application.",
            action_url=reverse("recruitment:candidate_application_detail", args=[app.pk]),
            send_email_alert=True,
        )
    return feedback


# ---------------------------------------------------------------------------
# 3. Final Hiring Decision Workflow (Normal HR Proposes, Senior HR Approves)
# ---------------------------------------------------------------------------


def _build_panel_recommendations_snapshot(application: JobApplication) -> tuple[list[int], list[dict]]:
    interviews = list(Interview.objects.filter(application=application).order_by("round_number"))
    interview_ids = [str(iv.pk) for iv in interviews]
    evals = list(
        InterviewEvaluation.objects.select_related("interviewer", "interview")
        .filter(interview__application=application, is_draft=False)
        .order_by("interview__round_number", "submitted_at")
    )
    snapshot = [
        {
            "evaluation_id": str(ev.pk),
            "round_number": ev.interview.round_number,
            "interviewer_id": str(ev.interviewer_id),
            "interviewer_name": ev.interviewer.full_name,
            "recommendation": ev.recommendation,
            "reason": ev.recommendation_reason,
            "submitted_at": ev.submitted_at.isoformat() if ev.submitted_at else "",
        }
        for ev in evals
    ]
    return interview_ids, snapshot


def _decision_overrides_panel(decision: str, panel_snapshot: list[dict]) -> bool:
    if not panel_snapshot:
        return False
    recs = {item["recommendation"] for item in panel_snapshot}
    if decision == HiringDecision.Decision.SELECTED and any(r == "reject" for r in recs):
        return True
    if decision == HiringDecision.Decision.REJECTED and any(r == "select" for r in recs):
        return True
    return False


def _sync_application_status_from_decision(application: JobApplication, decision: str):
    if decision == HiringDecision.Decision.SELECTED:
        application.status = JobApplication.Status.SELECTED
        application.is_shortlisted = True
    elif decision == HiringDecision.Decision.REJECTED:
        application.status = JobApplication.Status.REJECTED
        application.is_shortlisted = False
    else:
        application.status = JobApplication.Status.DECISION_PENDING
    application.save(update_fields=["status", "is_shortlisted", "updated_at"])


def save_hiring_decision(
    *,
    application: JobApplication,
    actor,
    actor_role: str,
    decision: str,
    decision_reason: str,
    action: str,
) -> HiringDecision:
    if action == "approve":
        if actor_role != OrganizationMembership.Role.SENIOR_HR:
            raise PermissionDenied(
                "Only Senior HR / Organization Admin can approve final hiring decisions."
            )
    elif action == "propose":
        if actor_role not in {OrganizationMembership.Role.SENIOR_HR, OrganizationMembership.Role.HR}:
            raise PermissionDenied("Only HR or Senior HR can prepare a decision proposal.")
    else:
        raise ValidationError("Unsupported hiring decision action.")

    if decision not in HiringDecision.Decision.values:
        raise ValidationError("Invalid hiring decision selection.")
    cleaned_reason = (decision_reason or "").strip()
    if not cleaned_reason:
        raise ValidationError("A mandatory written reason is required for every hiring decision.")

    existing = HiringDecision.objects.filter(application=application).first()
    if existing and existing.status == HiringDecision.WorkflowStatus.APPROVED:
        raise ValidationError(
            "This application already has an approved final decision. Revisions are only permitted via Senior HR appeal review."
        )

    interview_ids, panel_snapshot = _build_panel_recommendations_snapshot(application)
    overrides = _decision_overrides_panel(decision, panel_snapshot)
    associated_feedback = CandidateFeedback.objects.filter(application=application).first()
    now = timezone.now()

    if existing is None:
        decision_obj = HiringDecision(
            organization=application.organization,
            candidate_profile=application.candidate_profile,
            application=application,
            relevant_interview_ids=interview_ids,
            panel_recommendations_snapshot=panel_snapshot,
            decision=decision,
            decision_reason=cleaned_reason,
            overrides_panel=overrides,
            status=(
                HiringDecision.WorkflowStatus.APPROVED
                if action == "approve"
                else HiringDecision.WorkflowStatus.PROPOSED
            ),
            proposed_by=actor,
            proposed_at=now,
            approved_by=actor if action == "approve" else None,
            approved_at=now if action == "approve" else None,
            associated_feedback=associated_feedback,
        )
        decision_obj.save()
    else:
        history = list(existing.revision_history or [])
        history.append(
            {
                "updated_at": now.isoformat(),
                "actor_name": actor.full_name,
                "previous_status": existing.status,
                "previous_decision": existing.decision,
                "previous_reason": existing.decision_reason,
            }
        )
        existing.relevant_interview_ids = interview_ids
        existing.panel_recommendations_snapshot = panel_snapshot
        existing.decision = decision
        existing.decision_reason = cleaned_reason
        existing.overrides_panel = overrides
        existing.associated_feedback = associated_feedback or existing.associated_feedback
        existing.revision_history = history[-15:]
        if action == "approve":
            existing.status = HiringDecision.WorkflowStatus.APPROVED
            existing.approved_by = actor
            existing.approved_at = now
        else:
            existing.status = HiringDecision.WorkflowStatus.PROPOSED
            existing.proposed_by = actor
            existing.proposed_at = now
        existing.save()
        decision_obj = existing

    old_app_status = application.status
    if action == "propose":
        application.status = JobApplication.Status.DECISION_PENDING
        application.save(update_fields=["status", "updated_at"])
        record_timeline_event(
            organization=application.organization,
            candidate_profile=application.candidate_profile,
            application=application,
            event_type=CandidateTimelineEvent.EventType.FINAL_DECISION_PROPOSED,
            event_title=f"Decision proposed ({decision_obj.get_decision_display()}) for {application.job.title}",
            event_description=cleaned_reason,
            details={
                "decision_id": str(decision_obj.pk),
                "proposed_decision": decision,
                "overrides_panel": overrides,
            },
            previous_status=old_app_status,
            new_status=application.status,
            responsible_user=actor,
            is_candidate_visible=False,
        )
        _notify_hr_staff(
            application.organization,
            category=Notification.Category.DECISION_PROPOSED,
            title=f"Decision awaiting approval: {application.candidate_profile.full_name}",
            message=f"{actor.full_name} proposed '{decision_obj.get_decision_display()}' for {application.job.title}.",
            action_url=reverse("interviews:hr_application_decision", args=[application.pk]),
            senior_only=True,
        )
        return decision_obj

    # Final Senior HR Approval
    _sync_application_status_from_decision(application, decision)
    if associated_feedback is not None:
        associated_feedback.outcome_label = decision_obj.get_decision_display()
        associated_feedback.save(update_fields=["outcome_label", "updated_at"])

    record_timeline_event(
        organization=application.organization,
        candidate_profile=application.candidate_profile,
        application=application,
        event_type=CandidateTimelineEvent.EventType.FINAL_DECISION_APPROVED,
        event_title=f"Final decision approved: {decision_obj.get_decision_display()} ({application.job.title})",
        event_description=cleaned_reason,
        details={
            "decision_id": str(decision_obj.pk),
            "decision": decision,
            "overrides_panel": overrides,
            "pre_interview_decision": len(interview_ids) == 0,
        },
        previous_status=old_app_status,
        new_status=application.status,
        responsible_user=actor,
        is_candidate_visible=True,
    )
    record_timeline_event(
        organization=application.organization,
        candidate_profile=application.candidate_profile,
        application=application,
        event_type=CandidateTimelineEvent.EventType.FINAL_DECISION_MADE,
        event_title=f"Application outcome finalized: {decision_obj.get_decision_display()}",
        details={"decision_id": str(decision_obj.pk)},
        previous_status=old_app_status,
        new_status=application.status,
        responsible_user=actor,
        is_candidate_visible=False,
    )

    if application.candidate_profile.user_id:
        create_notification(
            organization=application.organization,
            recipient=application.candidate_profile.user,
            category=Notification.Category.DECISION_APPROVED,
            title=f"Application decision updated: {application.job.title}",
            message=f"{application.organization.name} updated your application status to {application.get_status_display()}.",
            action_url=reverse("recruitment:candidate_application_detail", args=[application.pk]),
            send_email_alert=True,
        )
    return decision_obj


# ---------------------------------------------------------------------------
# 4. Candidate Appeals Workflow
# ---------------------------------------------------------------------------


def submit_candidate_appeal(
    *,
    application: JobApplication,
    candidate_user,
    appeal_reason: str,
) -> CandidateAppeal:
    if application.candidate_profile.user_id != candidate_user.pk:
        raise PermissionDenied("You can only submit an appeal for your own application.")
    if application.status != JobApplication.Status.REJECTED:
        raise ValidationError("Appeals can only be submitted for rejected applications.")
    cleaned_reason = (appeal_reason or "").strip()
    if not cleaned_reason:
        raise ValidationError("Please explain your reason for requesting a review.")

    if CandidateAppeal.objects.filter(
        application=application,
        status__in=[CandidateAppeal.Status.PENDING, CandidateAppeal.Status.UNDER_REVIEW],
    ).exists():
        raise ValidationError("An open appeal already exists for this application.")

    decision_obj = HiringDecision.objects.filter(application=application).first()
    appeal = CandidateAppeal.objects.create(
        organization=application.organization,
        candidate_profile=application.candidate_profile,
        application=application,
        hiring_decision=decision_obj,
        appeal_reason=cleaned_reason,
        status=CandidateAppeal.Status.PENDING,
    )

    record_timeline_event(
        organization=application.organization,
        candidate_profile=application.candidate_profile,
        application=application,
        event_type=CandidateTimelineEvent.EventType.CANDIDATE_APPEAL_SUBMITTED,
        event_title=f"Candidate appeal submitted ({application.job.title})",
        event_description=cleaned_reason,
        details={"appeal_id": str(appeal.pk)},
        responsible_user=candidate_user,
        is_candidate_visible=True,
    )

    _notify_hr_staff(
        application.organization,
        category=Notification.Category.APPEAL_SUBMITTED,
        title=f"Appeal submitted: {application.candidate_profile.full_name}",
        message=f"Candidate requested a review on rejected application for {application.job.title}.",
        action_url=reverse("interviews:hr_application_decision", args=[application.pk]),
        senior_only=True,
    )
    return appeal


def review_candidate_appeal(
    *,
    appeal: CandidateAppeal,
    reviewer,
    reviewer_role: str,
    status: str,
    resolution_outcome: str = "",
    revised_decision: str = "",
    hr_response: str = "",
) -> CandidateAppeal:
    if reviewer_role != OrganizationMembership.Role.SENIOR_HR:
        raise PermissionDenied("Only Senior HR / Organization Admin can review or resolve candidate appeals.")

    if appeal.status == CandidateAppeal.Status.RESOLVED:
        raise ValidationError("This appeal has already been resolved.")

    if status == CandidateAppeal.Status.UNDER_REVIEW:
        appeal.status = CandidateAppeal.Status.UNDER_REVIEW
        appeal.reviewed_by = reviewer
        appeal.save(update_fields=["status", "reviewed_by"])
        return appeal

    if status != CandidateAppeal.Status.RESOLVED:
        raise ValidationError("Invalid appeal review status.")

    cleaned_response = (hr_response or "").strip()
    if not cleaned_response:
        raise ValidationError("A written HR response / reason is required to resolve an appeal.")
    if resolution_outcome not in CandidateAppeal.ResolutionOutcome.values:
        raise ValidationError("Choose whether the original decision is Upheld or Revised.")

    now = timezone.now()
    app = appeal.application
    decision_obj = appeal.hiring_decision or HiringDecision.objects.filter(application=app).first()

    if resolution_outcome == CandidateAppeal.ResolutionOutcome.REVISED:
        if revised_decision not in {
            HiringDecision.Decision.SELECTED,
            HiringDecision.Decision.ON_HOLD,
        }:
            raise ValidationError("Revised appeal outcome must move decision to Selected or On Hold.")
        appeal.revised_decision = revised_decision
        if decision_obj is not None:
            history = list(decision_obj.revision_history or [])
            history.append(
                {
                    "revised_at": now.isoformat(),
                    "source": "candidate_appeal_resolution",
                    "appeal_id": str(appeal.pk),
                    "previous_decision": decision_obj.decision,
                    "previous_reason": decision_obj.decision_reason,
                    "previous_approved_by": (
                        decision_obj.approved_by.full_name if decision_obj.approved_by else ""
                    ),
                }
            )
            old_status = app.status
            decision_obj.revision_history = history
            decision_obj.decision = revised_decision
            decision_obj.decision_reason = cleaned_response
            decision_obj.approved_by = reviewer
            decision_obj.approved_at = now
            decision_obj.save()

            _sync_application_status_from_decision(app, revised_decision)
            if revised_decision != HiringDecision.Decision.SELECTED:
                from onboarding.models import OfferLetter

                for stale_offer in OfferLetter.objects.filter(
                    application=app, is_active=True, status__in=OfferLetter.ACTIVE_STATUSES
                ):
                    stale_offer.status = OfferLetter.Status.WITHDRAWN
                    stale_offer.is_active = False
                    stale_offer.withdrawal_reason = "Invalidated after hiring decision revision."
                    stale_offer.save()
            fb = CandidateFeedback.objects.filter(application=app).first()
            if fb is not None:
                fb.invalidate_approval()
                fb.outcome_label = decision_obj.get_decision_display()
                fb.workflow_status = CandidateFeedback.WorkflowStatus.DRAFT
                fb.version_number += 1
                fb.save()

            record_timeline_event(
                organization=app.organization,
                candidate_profile=app.candidate_profile,
                application=app,
                event_type=CandidateTimelineEvent.EventType.DECISION_REVISED,
                event_title=f"Hiring decision revised on appeal: {decision_obj.get_decision_display()}",
                event_description=cleaned_response,
                details={"appeal_id": str(appeal.pk), "revised_decision": revised_decision},
                previous_status=old_status,
                new_status=app.status,
                responsible_user=reviewer,
                is_candidate_visible=True,
            )

    appeal.status = CandidateAppeal.Status.RESOLVED
    appeal.resolution_outcome = resolution_outcome
    appeal.hr_response = cleaned_response
    appeal.reviewed_by = reviewer
    appeal.reviewed_at = now
    appeal.save()

    record_timeline_event(
        organization=app.organization,
        candidate_profile=app.candidate_profile,
        application=app,
        event_type=CandidateTimelineEvent.EventType.APPEAL_REVIEWED,
        event_title=f"Candidate appeal resolved: {appeal.get_resolution_outcome_display()}",
        event_description=cleaned_response,
        details={
            "appeal_id": str(appeal.pk),
            "resolution_outcome": resolution_outcome,
            "revised_decision": appeal.revised_decision,
        },
        responsible_user=reviewer,
        is_candidate_visible=True,
    )

    if app.candidate_profile.user_id:
        create_notification(
            organization=app.organization,
            recipient=app.candidate_profile.user,
            category=Notification.Category.APPEAL_RESOLVED,
            title=f"Appeal reviewed: {app.job.title}",
            message=f"Outcome: {appeal.get_resolution_outcome_display()}. {cleaned_response[:200]}",
            action_url=reverse("recruitment:candidate_application_detail", args=[app.pk]),
            send_email_alert=True,
        )
    return appeal
