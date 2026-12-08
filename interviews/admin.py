from django.contrib import admin

from .models import (
    CandidateAppeal,
    CandidateFeedback,
    ClarificationThread,
    HiringDecision,
    Interview,
    InterviewAssignment,
    InterviewEvaluation,
    InterviewNote,
    InterviewRound,
    InterviewTemplate,
)


class _ReadOnlyGovernanceAdmin(admin.ModelAdmin):
    """Prevent unauthorized approval or publication via Django Admin."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(InterviewTemplate)
class InterviewTemplateAdmin(admin.ModelAdmin):
    list_display = ["name", "organization", "round_type", "updated_at"]
    list_filter = ["round_type"]


@admin.register(InterviewRound)
class InterviewRoundAdmin(admin.ModelAdmin):
    list_display = ["job", "round_number", "name", "default_duration_minutes"]


@admin.register(Interview)
class InterviewAdmin(admin.ModelAdmin):
    list_display = ["title", "candidate_profile", "organization", "round_number", "scheduled_start", "status", "meeting_provider"]
    list_filter = ["status", "meeting_provider"]


@admin.register(InterviewAssignment)
class InterviewAssignmentAdmin(admin.ModelAdmin):
    list_display = ["interview", "interviewer", "is_lead", "assigned_at"]


@admin.register(InterviewNote)
class InterviewNoteAdmin(admin.ModelAdmin):
    list_display = ["interview", "interviewer", "is_draft", "updated_at"]


@admin.register(InterviewEvaluation)
class InterviewEvaluationAdmin(admin.ModelAdmin):
    list_display = ["interview", "interviewer", "recommendation", "is_draft", "submitted_at"]
    list_filter = ["recommendation", "is_draft"]
    readonly_fields = ["recommendation", "recommendation_reason", "is_draft", "submitted_at"]


@admin.register(ClarificationThread)
class ClarificationThreadAdmin(_ReadOnlyGovernanceAdmin):
    list_display = ["application", "target_interviewer", "status", "updated_at"]
    list_filter = ["status"]


@admin.register(CandidateFeedback)
class CandidateFeedbackAdmin(_ReadOnlyGovernanceAdmin):
    list_display = ["application", "workflow_status", "version_number", "is_published", "updated_at"]
    list_filter = ["workflow_status", "is_published"]


@admin.register(HiringDecision)
class HiringDecisionAdmin(_ReadOnlyGovernanceAdmin):
    list_display = ["application", "decision", "status", "approved_by", "approved_at"]
    list_filter = ["decision", "status"]


@admin.register(CandidateAppeal)
class CandidateAppealAdmin(_ReadOnlyGovernanceAdmin):
    list_display = ["application", "status", "resolution_outcome", "submitted_at"]
    list_filter = ["status", "resolution_outcome"]
