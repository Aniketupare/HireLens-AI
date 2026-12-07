from django.contrib import admin

from .models import (
    Interview,
    InterviewAssignment,
    InterviewEvaluation,
    InterviewNote,
    InterviewRound,
    InterviewTemplate,
)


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
    list_display = ["interview", "interviewer", "recommendation", "submitted_at"]
    list_filter = ["recommendation"]
