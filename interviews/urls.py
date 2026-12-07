from django.urls import path

from . import decision_views, views

app_name = "interviews"

urlpatterns = [
    # HR & Senior HR Interview Management
    path("workspace/interviews/", views.hr_interview_list, name="hr_interview_list"),
    path("workspace/interviews/schedule/", views.hr_schedule_interview, name="hr_schedule_interview"),
    path(
        "workspace/interviews/calendar/",
        views.hr_interview_calendar,
        name="hr_interview_calendar",
    ),
    path(
        "workspace/interviews/calendar/feed/",
        views.hr_interview_calendar_feed,
        name="hr_interview_calendar_feed",
    ),
    path(
        "workspace/applicants/<object_id:application_id>/schedule/",
        views.hr_schedule_interview,
        name="hr_schedule_for_application",
    ),
    path(
        "workspace/interviews/<object_id:interview_id>/",
        views.hr_interview_detail,
        name="hr_interview_detail",
    ),
    path(
        "workspace/interviews/<object_id:interview_id>/create-room/",
        views.hr_interview_create_room,
        name="hr_interview_create_room",
    ),
    path(
        "workspace/interviews/<object_id:interview_id>/manual-link/",
        views.hr_interview_manual_link,
        name="hr_interview_manual_link",
    ),
    path(
        "workspace/interviews/<object_id:interview_id>/reschedule/",
        views.hr_interview_reschedule,
        name="hr_interview_reschedule",
    ),
    path(
        "workspace/interviews/<object_id:interview_id>/cancel/",
        views.hr_interview_cancel,
        name="hr_interview_cancel",
    ),
    path(
        "workspace/interviews/<object_id:interview_id>/status/",
        views.hr_interview_status_action,
        name="hr_interview_status_action",
    ),
    # Custom Interview Builder (HR & Interviewers)
    path("workspace/interview-templates/", views.template_list, name="template_list"),
    path("workspace/interview-templates/new/", views.template_create, name="template_create"),
    path(
        "workspace/interview-templates/<object_id:template_id>/edit/",
        views.template_edit,
        name="template_edit",
    ),
    # Interviewer Workspace & Calendar
    path("interviews/calendar/", views.interviewer_calendar, name="interviewer_calendar"),
    path("interviews/calendar/feed/", views.interviewer_calendar_feed, name="interviewer_calendar_feed"),
    path(
        "interviews/<object_id:interview_id>/workspace/",
        views.interviewer_workspace,
        name="interviewer_workspace",
    ),
    # Shared Authorized Participant Meeting Join & ICS Export
    path("interviews/<object_id:interview_id>/join/", views.join_interview, name="join_interview"),
    path(
        "interviews/<object_id:interview_id>/calendar.ics",
        views.download_interview_ics,
        name="download_interview_ics",
    ),
    # Phase 7: Decisions, Clarifications, Verified Feedback & Appeals
    path(
        "workspace/decisions/",
        decision_views.hr_pending_decisions,
        name="hr_pending_decisions",
    ),
    path(
        "workspace/applications/<object_id:application_id>/decision/",
        decision_views.hr_application_decision,
        name="hr_application_decision",
    ),
    path(
        "workspace/applications/<object_id:application_id>/feedback-preview/",
        decision_views.hr_feedback_preview,
        name="hr_feedback_preview",
    ),
    path(
        "interviews/clarifications/<object_id:thread_id>/reply/",
        decision_views.interviewer_clarification_reply,
        name="interviewer_clarification_reply",
    ),
    path(
        "interviews/<object_id:interview_id>/feedback-review/",
        decision_views.interviewer_feedback_review,
        name="interviewer_feedback_review",
    ),
    path(
        "candidate/applications/<object_id:application_id>/appeal/",
        decision_views.candidate_submit_appeal,
        name="candidate_submit_appeal",
    ),
]
