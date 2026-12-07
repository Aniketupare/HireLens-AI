import copy
import uuid
from datetime import timedelta, timezone as dt_timezone

import icalendar
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from accounts.models import OrganizationMembership
from core.models import Notification
from core.services import create_notification
from recruitment.models import CandidateTimelineEvent, JobApplication
from recruitment.services import record_timeline_event

from .models import (
    Interview,
    InterviewAssignment,
    InterviewEvaluation,
    InterviewNote,
    InterviewRound,
    InterviewTemplate,
)
from .providers import VideoProviderError, get_video_provider


def check_scheduling_conflicts(
    *,
    candidate_profile,
    interviewers,
    scheduled_start,
    scheduled_end,
    exclude_interview_id=None,
) -> list[str]:
    """Detect overlapping active interviews for the candidate and assigned interviewers."""
    conflicts = []

    cand_qs = Interview.objects.filter(
        status__in=Interview.ACTIVE_STATUSES,
        scheduled_start__lt=scheduled_end,
        scheduled_end__gt=scheduled_start,
    )
    if candidate_profile.user_id:
        cand_qs = cand_qs.filter(candidate_profile__user_id=candidate_profile.user_id)
    else:
        cand_qs = cand_qs.filter(candidate_profile=candidate_profile)
    if exclude_interview_id is not None:
        cand_qs = cand_qs.exclude(pk=exclude_interview_id)

    if conflict_cand := cand_qs.select_related("organization").first():
        conflicts.append(
            f"Candidate already has an overlapping interview ({conflict_cand.title} at "
            f"{conflict_cand.scheduled_start:%Y-%m-%d %H:%M UTC})."
        )

    for interviewer in interviewers:
        assign_qs = InterviewAssignment.objects.select_related("interview").filter(
            interviewer=interviewer,
            interview__status__in=Interview.ACTIVE_STATUSES,
            interview__scheduled_start__lt=scheduled_end,
            interview__scheduled_end__gt=scheduled_start,
        )
        if exclude_interview_id is not None:
            assign_qs = assign_qs.exclude(interview_id=exclude_interview_id)
        if conflict_assign := assign_qs.first():
            conflicts.append(
                f"Interviewer {interviewer.full_name} has an overlapping interview "
                f"({conflict_assign.interview.title} at "
                f"{conflict_assign.interview.scheduled_start:%Y-%m-%d %H:%M UTC})."
            )

    return conflicts


def build_question_snapshot(
    template: InterviewTemplate | None = None,
    custom_prompts: list[str] | None = None,
) -> tuple[list[dict], list[str]]:
    """Build an immutable deep-copied snapshot of questions and evaluation criteria."""
    snapshot = []
    criteria = []

    if template is not None:
        for idx, q in enumerate(copy.deepcopy(template.questions or []), start=1):
            snapshot.append(
                {
                    "id": q.get("id") or uuid.uuid4().hex[:12],
                    "order": idx,
                    "category": q.get("category", "technical"),
                    "difficulty": q.get("difficulty", "medium"),
                    "prompt": q.get("prompt", ""),
                    "expected_points": q.get("expected_points", ""),
                }
            )
        criteria = list(template.evaluation_criteria or [])

    start_order = len(snapshot) + 1
    for offset, prompt in enumerate(custom_prompts or []):
        cleaned = (prompt or "").strip()
        if cleaned:
            snapshot.append(
                {
                    "id": uuid.uuid4().hex[:12],
                    "order": start_order + offset,
                    "category": "technical",
                    "difficulty": "medium",
                    "prompt": cleaned,
                    "expected_points": "",
                }
            )

    if not criteria:
        criteria = ["Technical understanding", "Problem-solving", "Communication"]

    return snapshot, criteria


def schedule_interview(
    *,
    organization,
    application: JobApplication,
    title: str,
    round_name: str,
    interviewers: list,
    scheduled_start,
    duration_minutes: int,
    timezone_name: str,
    instructions: str,
    created_by,
    template: InterviewTemplate | None = None,
    interview_round: InterviewRound | None = None,
    custom_prompts: list[str] | None = None,
    round_number: int | None = None,
) -> Interview:
    """Schedule a new human-led interview round with conflict checks, notifications, and history."""
    allowed_app_statuses = {
        JobApplication.Status.SHORTLISTED,
        JobApplication.Status.INTERVIEW_SCHEDULED,
        JobApplication.Status.INTERVIEW_COMPLETED,
        JobApplication.Status.DECISION_PENDING,
    }
    if application.status not in allowed_app_statuses:
        raise ValidationError(
            "Interviews can only be scheduled for shortlisted or active interview-stage applications."
        )
    if not interviewers:
        raise ValidationError("At least one interviewer must be assigned.")

    scheduled_end = scheduled_start + timedelta(minutes=int(duration_minutes))
    conflicts = check_scheduling_conflicts(
        candidate_profile=application.candidate_profile,
        interviewers=interviewers,
        scheduled_start=scheduled_start,
        scheduled_end=scheduled_end,
    )
    if conflicts:
        raise ValidationError(" ".join(conflicts))

    if round_number is None:
        if interview_round is not None:
            round_number = interview_round.round_number
        else:
            existing_count = Interview.objects.filter(
                organization=organization, application=application
            ).count()
            round_number = existing_count + 1

    question_snapshot, criteria_snapshot = build_question_snapshot(
        template=template, custom_prompts=custom_prompts
    )

    interview = Interview.objects.create(
        organization=organization,
        application=application,
        candidate_profile=application.candidate_profile,
        interview_round=interview_round,
        round_number=round_number,
        title=title.strip(),
        round_name=round_name.strip(),
        template=template,
        question_snapshot=question_snapshot,
        evaluation_criteria_snapshot=criteria_snapshot,
        scheduled_start=scheduled_start,
        scheduled_end=scheduled_end,
        duration_minutes=int(duration_minutes),
        timezone_name=(timezone_name or "UTC").strip(),
        instructions=(instructions or "").strip(),
        status=Interview.Status.SCHEDULED,
        created_by=created_by,
    )

    for idx, interviewer in enumerate(interviewers):
        InterviewAssignment.objects.create(
            organization=organization,
            interview=interview,
            interviewer=interviewer,
            assigned_by=created_by,
            is_lead=(idx == 0),
        )

    old_app_status = application.status
    if application.status == JobApplication.Status.SHORTLISTED or application.status == JobApplication.Status.INTERVIEW_COMPLETED:
        application.status = JobApplication.Status.INTERVIEW_SCHEDULED
        application.save(update_fields=["status", "updated_at"])

    record_timeline_event(
        organization=organization,
        candidate_profile=application.candidate_profile,
        application=application,
        event_type=CandidateTimelineEvent.EventType.INTERVIEW_SCHEDULED,
        event_title=f"Interview scheduled: {interview.title} (Round {interview.round_number})",
        event_description=(
            f"Scheduled for {interview.scheduled_start:%Y-%m-%d %H:%M UTC} "
            f"({interview.duration_minutes} mins)."
        ),
        details={
            "interview_id": str(interview.pk),
            "round_number": interview.round_number,
            "round_name": interview.round_name,
        },
        previous_status=old_app_status,
        new_status=application.status,
        responsible_user=created_by,
        is_candidate_visible=True,
    )
    record_timeline_event(
        organization=organization,
        candidate_profile=application.candidate_profile,
        application=application,
        event_type=CandidateTimelineEvent.EventType.INTERVIEWERS_ASSIGNED,
        event_title=f"Interviewers assigned for Round {interview.round_number}",
        event_description=", ".join(u.full_name for u in interviewers),
        details={
            "interview_id": str(interview.pk),
            "interviewers": [u.full_name for u in interviewers],
        },
        responsible_user=created_by,
        is_candidate_visible=False,
    )

    if application.candidate_profile.user:
        create_notification(
            organization=organization,
            recipient=application.candidate_profile.user,
            category=Notification.Category.INTERVIEW_SCHEDULED,
            title=f"Interview scheduled: {application.job.title}",
            message=(
                f"{organization.name} scheduled '{interview.title}' (Round {interview.round_number}) "
                f"for {interview.scheduled_start:%Y-%m-%d %H:%M UTC}."
            ),
            action_url=reverse("core:candidate_dashboard"),
            send_email_alert=True,
        )

    for interviewer in interviewers:
        create_notification(
            organization=organization,
            recipient=interviewer,
            category=Notification.Category.INTERVIEWER_ASSIGNED,
            title=f"Assigned to interview: {application.candidate_profile.full_name}",
            message=(
                f"You were assigned to '{interview.title}' for {application.job.title} "
                f"at {interview.scheduled_start:%Y-%m-%d %H:%M UTC}."
            ),
            action_url=reverse("interviews:interviewer_workspace", args=[interview.pk]),
            send_email_alert=True,
        )

    return interview


def provision_daily_room(interview: Interview, actor) -> tuple[Interview, bool]:
    """
    Create or reuse a private Daily.co room for the interview.
    Returns (interview, reused_existing).
    """
    if interview.status in {Interview.Status.CANCELLED, Interview.Status.COMPLETED, Interview.Status.NO_SHOW}:
        raise ValidationError("Cannot create a meeting room for a closed or cancelled interview.")

    if (
        interview.meeting_provider == Interview.MeetingProvider.DAILY
        and interview.meeting_room_url
        and interview.meeting_room_name
        and interview.meeting_expires_at
        and interview.meeting_expires_at >= interview.scheduled_end
    ):
        return interview, True

    provider = get_video_provider()
    buffer_mins = getattr(settings, "DAILY_ROOM_EXPIRY_BUFFER_MINUTES", 60)
    exp_dt = interview.scheduled_end + timedelta(minutes=buffer_mins)
    if exp_dt <= timezone.now():
        exp_dt = timezone.now() + timedelta(minutes=buffer_mins)
    exp_ts = int(exp_dt.timestamp())

    room_name = provider.generate_room_name(prefix=f"hl-r{interview.round_number}")
    room_info = provider.create_private_room(room_name=room_name, exp_timestamp=exp_ts)

    interview.meeting_provider = Interview.MeetingProvider.DAILY
    interview.meeting_room_name = room_info["room_name"]
    interview.meeting_room_url = room_info["room_url"]
    interview.meeting_is_private = room_info["is_private"]
    interview.meeting_expires_at = room_info["expires_at"]
    interview.save(
        update_fields=[
            "meeting_provider",
            "meeting_room_name",
            "meeting_room_url",
            "meeting_is_private",
            "meeting_expires_at",
            "updated_at",
        ]
    )

    record_timeline_event(
        organization=interview.organization,
        candidate_profile=interview.candidate_profile,
        application=interview.application,
        event_type=CandidateTimelineEvent.EventType.MEETING_ROOM_CREATED,
        event_title=f"Daily.co private room created for Round {interview.round_number}",
        event_description="Private Daily.co video room provisioned.",
        details={"interview_id": str(interview.pk), "provider": "daily"},
        responsible_user=actor,
        is_candidate_visible=False,
    )
    return interview, False


def get_authorized_participant_role(interview: Interview, user) -> str | None:
    """
    Return participant role ('candidate' | 'interviewer' | 'hr') if user is authorized
    for this interview, or None otherwise.
    """
    if not user or not user.is_authenticated or not user.is_active:
        return None
    if not interview.organization.is_active:
        return None
    if interview.candidate_profile.user_id == user.pk:
        return "candidate"
    if InterviewAssignment.objects.filter(
        organization=interview.organization,
        interview=interview,
        interviewer=user,
    ).exists():
        return "interviewer"
    if OrganizationMembership.objects.filter(
        organization=interview.organization,
        user=user,
        role__in=[
            OrganizationMembership.Role.SENIOR_HR,
            OrganizationMembership.Role.HR,
        ],
        is_active=True,
    ).exists():
        return "hr"
    return None


def generate_join_url_for_user(interview: Interview, user) -> str:
    """Verify participant access and join window, then return join URL (with ephemeral token for Daily)."""
    role = get_authorized_participant_role(interview, user)
    if role is None:
        raise PermissionDenied("You are not authorized to join this interview.")

    if interview.status in {Interview.Status.CANCELLED, Interview.Status.COMPLETED, Interview.Status.NO_SHOW}:
        raise ValidationError(f"This interview is {interview.get_status_display().lower()} and cannot be joined.")

    if not interview.meeting_room_url:
        raise ValidationError("No meeting room has been created for this interview yet.")

    if not interview.is_within_join_window():
        raise ValidationError(
            "This meeting can only be joined within the scheduled interview access window."
        )

    if interview.meeting_provider == Interview.MeetingProvider.MANUAL_HTTPS:
        if not interview.meeting_room_url.lower().startswith("https://"):
            raise ValidationError("External meeting link must use HTTPS.")
        return interview.meeting_room_url

    if interview.meeting_provider == Interview.MeetingProvider.DAILY:
        provider = get_video_provider()
        now = timezone.now()
        token_exp_dt = max(
            now + timedelta(minutes=60),
            interview.scheduled_end + timedelta(minutes=30),
        )
        token = provider.create_participant_token(
            room_name=interview.meeting_room_name,
            user_name=user.full_name or user.email,
            is_owner=(role in {"interviewer", "hr"}),
            exp_timestamp=int(token_exp_dt.timestamp()),
        )
        return f"{interview.meeting_room_url}?t={token}"

    raise ValidationError("Meeting provider is not configured.")


def reschedule_interview(
    *,
    interview: Interview,
    new_start,
    duration_minutes: int,
    timezone_name: str,
    reason: str,
    actor,
) -> Interview:
    if interview.status in {Interview.Status.CANCELLED, Interview.Status.COMPLETED}:
        raise ValidationError("Cancelled or completed interviews cannot be rescheduled.")

    new_end = new_start + timedelta(minutes=int(duration_minutes))
    assigned_users = [a.interviewer for a in interview.assignments.select_related("interviewer")]
    conflicts = check_scheduling_conflicts(
        candidate_profile=interview.candidate_profile,
        interviewers=assigned_users,
        scheduled_start=new_start,
        scheduled_end=new_end,
        exclude_interview_id=interview.pk,
    )
    if conflicts:
        raise ValidationError(" ".join(conflicts))

    old_status = interview.status
    old_start = interview.scheduled_start
    interview.scheduled_start = new_start
    interview.scheduled_end = new_end
    interview.duration_minutes = int(duration_minutes)
    interview.timezone_name = (timezone_name or interview.timezone_name or "UTC").strip()
    interview.status = Interview.Status.RESCHEDULED
    interview.status_reason = (reason or "").strip()
    interview.calendar_sequence += 1

    # Clear expired Daily room if new schedule exceeds room expiry
    if (
        interview.meeting_provider == Interview.MeetingProvider.DAILY
        and interview.meeting_expires_at
        and new_end > interview.meeting_expires_at
    ):
        try:
            get_video_provider().delete_room(interview.meeting_room_name)
        except VideoProviderError:
            pass
        interview.meeting_provider = Interview.MeetingProvider.NONE
        interview.meeting_room_name = ""
        interview.meeting_room_url = ""
        interview.meeting_expires_at = None
        interview.meeting_is_private = False

    interview.save()

    record_timeline_event(
        organization=interview.organization,
        candidate_profile=interview.candidate_profile,
        application=interview.application,
        event_type=CandidateTimelineEvent.EventType.INTERVIEW_RESCHEDULED,
        event_title=f"Interview rescheduled: {interview.title} (Round {interview.round_number})",
        event_description=(
            f"Moved from {old_start:%Y-%m-%d %H:%M UTC} to {new_start:%Y-%m-%d %H:%M UTC}. "
            f"{interview.status_reason}"
        ).strip(),
        details={"interview_id": str(interview.pk), "round_number": interview.round_number},
        previous_status=old_status,
        new_status=interview.status,
        responsible_user=actor,
        is_candidate_visible=True,
    )

    if interview.candidate_profile.user:
        create_notification(
            organization=interview.organization,
            recipient=interview.candidate_profile.user,
            category=Notification.Category.INTERVIEW_RESCHEDULED,
            title=f"Interview rescheduled: {interview.application.job.title}",
            message=f"'{interview.title}' was moved to {new_start:%Y-%m-%d %H:%M UTC}.",
            action_url=reverse("core:candidate_dashboard"),
            send_email_alert=True,
        )
    for assign in interview.assignments.select_related("interviewer"):
        create_notification(
            organization=interview.organization,
            recipient=assign.interviewer,
            category=Notification.Category.INTERVIEW_RESCHEDULED,
            title=f"Interview rescheduled: {interview.candidate_profile.full_name}",
            message=f"'{interview.title}' was moved to {new_start:%Y-%m-%d %H:%M UTC}.",
            action_url=reverse("interviews:interviewer_workspace", args=[interview.pk]),
            send_email_alert=True,
        )

    return interview


def cancel_interview(*, interview: Interview, reason: str, actor) -> Interview:
    if interview.status == Interview.Status.COMPLETED:
        raise ValidationError("Completed interviews cannot be cancelled.")
    if interview.status == Interview.Status.CANCELLED:
        return interview

    old_status = interview.status
    if interview.meeting_provider == Interview.MeetingProvider.DAILY and interview.meeting_room_name:
        try:
            get_video_provider().delete_room(interview.meeting_room_name)
        except VideoProviderError:
            pass

    interview.status = Interview.Status.CANCELLED
    interview.status_reason = (reason or "").strip()
    interview.calendar_sequence += 1
    interview.meeting_room_url = ""
    interview.meeting_room_name = ""
    interview.meeting_is_private = False
    interview.meeting_expires_at = None
    interview.meeting_provider = Interview.MeetingProvider.NONE
    interview.save()

    record_timeline_event(
        organization=interview.organization,
        candidate_profile=interview.candidate_profile,
        application=interview.application,
        event_type=CandidateTimelineEvent.EventType.INTERVIEW_CANCELLED,
        event_title=f"Interview cancelled: {interview.title} (Round {interview.round_number})",
        event_description=interview.status_reason or "Interview cancelled.",
        details={"interview_id": str(interview.pk), "round_number": interview.round_number},
        previous_status=old_status,
        new_status=interview.status,
        responsible_user=actor,
        is_candidate_visible=True,
    )

    if interview.candidate_profile.user:
        create_notification(
            organization=interview.organization,
            recipient=interview.candidate_profile.user,
            category=Notification.Category.INTERVIEW_CANCELLED,
            title=f"Interview cancelled: {interview.application.job.title}",
            message=f"'{interview.title}' scheduled for {interview.scheduled_start:%Y-%m-%d %H:%M UTC} was cancelled.",
            action_url=reverse("core:candidate_dashboard"),
            send_email_alert=True,
        )
    for assign in interview.assignments.select_related("interviewer"):
        create_notification(
            organization=interview.organization,
            recipient=assign.interviewer,
            category=Notification.Category.INTERVIEW_CANCELLED,
            title=f"Interview cancelled: {interview.candidate_profile.full_name}",
            message=f"'{interview.title}' was cancelled. {interview.status_reason}".strip(),
            action_url=reverse("core:interviewer_dashboard"),
            send_email_alert=True,
        )

    return interview


def mark_interview_started(interview: Interview, actor) -> Interview:
    if interview.status not in {Interview.Status.SCHEDULED, Interview.Status.RESCHEDULED}:
        return interview
    old_status = interview.status
    interview.status = Interview.Status.IN_PROGRESS
    interview.save(update_fields=["status", "updated_at"])
    record_timeline_event(
        organization=interview.organization,
        candidate_profile=interview.candidate_profile,
        application=interview.application,
        event_type=CandidateTimelineEvent.EventType.INTERVIEW_STARTED,
        event_title=f"Interview started: {interview.title} (Round {interview.round_number})",
        details={"interview_id": str(interview.pk), "round_number": interview.round_number},
        previous_status=old_status,
        new_status=interview.status,
        responsible_user=actor,
        is_candidate_visible=False,
    )
    return interview


def mark_interview_completed(interview: Interview, actor) -> Interview:
    if interview.status in {Interview.Status.CANCELLED, Interview.Status.COMPLETED}:
        return interview
    old_status = interview.status
    interview.status = Interview.Status.COMPLETED
    interview.save(update_fields=["status", "updated_at"])

    app = interview.application
    if app.status == JobApplication.Status.INTERVIEW_SCHEDULED:
        app.status = JobApplication.Status.INTERVIEW_COMPLETED
        app.save(update_fields=["status", "updated_at"])

    record_timeline_event(
        organization=interview.organization,
        candidate_profile=interview.candidate_profile,
        application=app,
        event_type=CandidateTimelineEvent.EventType.INTERVIEW_COMPLETED,
        event_title=f"Interview completed: {interview.title} (Round {interview.round_number})",
        details={"interview_id": str(interview.pk), "round_number": interview.round_number},
        previous_status=old_status,
        new_status=interview.status,
        responsible_user=actor,
        is_candidate_visible=True,
    )

    submitted_ids = set(
        InterviewEvaluation.objects.filter(interview=interview).values_list(
            "interviewer_id", flat=True
        )
    )
    for assign in interview.assignments.select_related("interviewer"):
        if assign.interviewer_id not in submitted_ids:
            create_notification(
                organization=interview.organization,
                recipient=assign.interviewer,
                category=Notification.Category.EVALUATION_PENDING,
                title=f"Evaluation pending: {interview.candidate_profile.full_name}",
                message=f"Please submit your evaluation for '{interview.title}'.",
                action_url=reverse("interviews:interviewer_workspace", args=[interview.pk]),
            )

    return interview


def submit_evaluation(
    *,
    interview: Interview,
    interviewer,
    technical_understanding_score: int | None,
    problem_solving_score: int | None,
    communication_score: int | None,
    custom_criteria_scores: dict | None,
    strengths: str,
    areas_for_improvement: str,
    assessment_evidence: str = "",
    recommendation: str,
    recommendation_reason: str,
    additional_comments: str,
    is_draft: bool = False,
) -> tuple[InterviewEvaluation, bool]:
    """Save an evaluation draft or create/revise a submitted interviewer evaluation."""
    existing = InterviewEvaluation.objects.filter(
        interview=interview, interviewer=interviewer
    ).first()

    if existing is None:
        evaluation = InterviewEvaluation.objects.create(
            organization=interview.organization,
            interview=interview,
            interviewer=interviewer,
            technical_understanding_score=technical_understanding_score,
            problem_solving_score=problem_solving_score,
            communication_score=communication_score,
            custom_criteria_scores=custom_criteria_scores or {},
            strengths=strengths,
            areas_for_improvement=areas_for_improvement,
            assessment_evidence=assessment_evidence,
            recommendation=recommendation,
            recommendation_reason=recommendation_reason,
            additional_comments=additional_comments,
            is_draft=is_draft,
            submitted_at=None if is_draft else timezone.now(),
        )
        is_revision = False
    else:
        history = list(existing.revision_history or [])
        was_submitted = not existing.is_draft and existing.submitted_at is not None
        if was_submitted and not is_draft:
            history.append(
                {
                    "revised_at": timezone.now().isoformat(),
                    "previous_recommendation": existing.recommendation,
                    "previous_reason": existing.recommendation_reason,
                    "previous_strengths": existing.strengths,
                    "previous_areas_for_improvement": existing.areas_for_improvement,
                    "previous_assessment_evidence": existing.assessment_evidence,
                }
            )
        existing.technical_understanding_score = technical_understanding_score
        existing.problem_solving_score = problem_solving_score
        existing.communication_score = communication_score
        existing.custom_criteria_scores = custom_criteria_scores or {}
        existing.strengths = strengths
        existing.areas_for_improvement = areas_for_improvement
        existing.assessment_evidence = assessment_evidence
        existing.recommendation = recommendation
        existing.recommendation_reason = recommendation_reason
        existing.additional_comments = additional_comments
        existing.is_draft = is_draft
        if not is_draft and existing.submitted_at is None:
            existing.submitted_at = timezone.now()
        existing.revision_history = history
        existing.save()
        evaluation = existing
        is_revision = was_submitted and not is_draft

    if is_draft:
        return evaluation, False

    event_type = (
        CandidateTimelineEvent.EventType.EVALUATION_REVISED
        if is_revision
        else CandidateTimelineEvent.EventType.EVALUATION_SUBMITTED
    )
    record_timeline_event(
        organization=interview.organization,
        candidate_profile=interview.candidate_profile,
        application=interview.application,
        event_type=event_type,
        event_title=(
            f"Evaluation {'revised' if is_revision else 'submitted'} by {interviewer.full_name} "
            f"(Round {interview.round_number})"
        ),
        event_description=f"Strengths: {evaluation.strengths}",
        details={
            "interview_id": str(interview.pk),
            "evaluation_id": str(evaluation.pk),
            "round_number": interview.round_number,
            "is_revision": is_revision,
        },
        responsible_user=interviewer,
        is_candidate_visible=False,
    )
    record_timeline_event(
        organization=interview.organization,
        candidate_profile=interview.candidate_profile,
        application=interview.application,
        event_type=CandidateTimelineEvent.EventType.RECOMMENDATION_SUBMITTED,
        event_title=(
            f"Interviewer recommendation ({evaluation.get_recommendation_display()}) by "
            f"{interviewer.full_name}"
        ),
        event_description=evaluation.recommendation_reason,
        details={
            "interview_id": str(interview.pk),
            "evaluation_id": str(evaluation.pk),
            "recommendation": evaluation.recommendation,
            "round_number": interview.round_number,
        },
        responsible_user=interviewer,
        is_candidate_visible=False,
    )

    # Notify HR staff in the organization
    hr_members = OrganizationMembership.objects.select_related("user").filter(
        organization=interview.organization,
        role__in=[
            OrganizationMembership.Role.SENIOR_HR,
            OrganizationMembership.Role.HR,
        ],
        is_active=True,
    )
    for m in hr_members:
        create_notification(
            organization=interview.organization,
            recipient=m.user,
            category=Notification.Category.EVALUATION_SUBMITTED,
            title=f"Evaluation submitted: {interview.candidate_profile.full_name}",
            message=(
                f"{interviewer.full_name} submitted an evaluation ({evaluation.get_recommendation_display()}) "
                f"for '{interview.title}'."
            ),
            action_url=reverse("interviews:hr_application_decision", args=[interview.application_id]),
        )

    return evaluation, is_revision


def generate_interview_ics(interview: Interview, *, for_candidate: bool = False) -> bytes:
    """Generate RFC 5545 ICS calendar invitation bytes using icalendar."""
    cal = icalendar.Calendar()
    cal.add("prodid", "-//HireLens AI//Interview Scheduler//EN")
    cal.add("version", "2.0")
    cal.add(
        "method",
        "CANCEL" if interview.status == Interview.Status.CANCELLED else "REQUEST",
    )

    event = icalendar.Event()
    event.add("uid", f"interview-{interview.pk}@hirelens.local")
    event.add("dtstamp", timezone.now().astimezone(dt_timezone.utc))
    event.add("dtstart", interview.scheduled_start.astimezone(dt_timezone.utc))
    event.add("dtend", interview.scheduled_end.astimezone(dt_timezone.utc))
    event.add("sequence", int(interview.calendar_sequence or 0))
    event.add(
        "status",
        "CANCELLED" if interview.status == Interview.Status.CANCELLED else "CONFIRMED",
    )
    event.add(
        "summary",
        f"{interview.organization.name}: {interview.title} ({interview.round_name})",
    )

    desc_lines = [
        f"Role: {interview.application.job.title}",
        f"Round: {interview.round_number} - {interview.round_name}",
        f"Duration: {interview.duration_minutes} minutes ({interview.timezone_name})",
    ]
    if interview.instructions:
        desc_lines.append(f"Instructions: {interview.instructions}")
    if not for_candidate:
        desc_lines.append(f"Candidate: {interview.candidate_profile.full_name}")
    if interview.status == Interview.Status.CANCELLED and interview.status_reason:
        desc_lines.append(f"Cancellation reason: {interview.status_reason}")
    desc_lines.append(
        "Join via HireLens AI dashboard during the scheduled interview window."
    )
    event.add("description", "\n".join(desc_lines))

    cal.add_component(event)
    return cal.to_ical()
