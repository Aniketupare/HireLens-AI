from django.urls import path

from . import views

app_name = "ai_assistant"

urlpatterns = [
    path("workspace/ai-search/", views.hr_ai_resume_search, name="hr_ai_resume_search"),
    path("workspace/assistant/", views.hr_recruitment_assistant, name="hr_recruitment_assistant"),
    path(
        "workspace/candidates/<object_id:candidate_id>/resumes/<object_id:resume_id>/ai-analyze/",
        views.hr_trigger_resume_ai,
        name="hr_trigger_resume_ai",
    ),
    path(
        "candidate/resumes/<object_id:resume_id>/ai-analyze/",
        views.candidate_trigger_resume_ai,
        name="candidate_trigger_resume_ai",
    ),
    path(
        "workspace/candidates/<object_id:candidate_id>/ai-overview/",
        views.hr_generate_candidate_overview,
        name="hr_generate_candidate_overview",
    ),
    path(
        "interviews/<object_id:interview_id>/ai-overview/",
        views.workspace_generate_candidate_overview,
        name="workspace_generate_candidate_overview",
    ),
    path(
        "workspace/interview-templates/<object_id:template_id>/ai-questions/",
        views.template_ai_suggest_questions,
        name="template_ai_suggest_questions",
    ),
    path(
        "workspace/interview-templates/<object_id:template_id>/ai-questions/<object_id:artifact_id>/<int:index>/approve/",
        views.template_ai_approve_question,
        name="template_ai_approve_question",
    ),
    path(
        "workspace/interview-templates/<object_id:template_id>/ai-questions/<object_id:artifact_id>/<int:index>/remove/",
        views.template_ai_remove_question,
        name="template_ai_remove_question",
    ),
    path(
        "interviews/<object_id:interview_id>/ai-followups/",
        views.workspace_suggest_followups,
        name="workspace_suggest_followups",
    ),
    path(
        "interviews/<object_id:interview_id>/ai-summary/",
        views.interview_generate_summary,
        name="interview_generate_summary",
    ),
    path(
        "interviews/<object_id:interview_id>/ai-summary/<object_id:artifact_id>/edit/",
        views.interview_edit_summary,
        name="interview_edit_summary",
    ),
    path(
        "interviews/<object_id:interview_id>/ai-feedback/",
        views.interview_generate_feedback_draft,
        name="interview_generate_feedback_draft",
    ),
    path(
        "interviews/<object_id:interview_id>/ai-feedback/<object_id:artifact_id>/edit/",
        views.interview_edit_feedback_draft,
        name="interview_edit_feedback_draft",
    ),
]
