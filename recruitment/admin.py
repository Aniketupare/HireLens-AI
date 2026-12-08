from django.contrib import admin

from .models import (
    CandidatePersonalProfile,
    CandidateProfile,
    CandidateTimelineEvent,
    InternalNote,
    Job,
    JobApplication,
    ResumeDocument,
    TalentPoolEntry,
)


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = ["title", "organization", "department", "work_mode", "status", "created_at"]
    list_filter = ["status", "work_mode", "employment_type"]
    search_fields = ["title", "department", "location"]


@admin.register(CandidatePersonalProfile)
class CandidatePersonalProfileAdmin(admin.ModelAdmin):
    list_display = ["user", "location", "updated_at"]


@admin.register(CandidateProfile)
class CandidateProfileAdmin(admin.ModelAdmin):
    list_display = ["full_name", "email", "organization", "source", "needs_manual_confirmation"]
    list_filter = ["source", "needs_manual_confirmation"]
    search_fields = ["full_name", "email"]


@admin.register(ResumeDocument)
class ResumeDocumentAdmin(admin.ModelAdmin):
    list_display = ["original_filename", "file_type", "version_number", "processing_status", "created_at"]
    list_filter = ["file_type", "processing_status"]


@admin.register(JobApplication)
class JobApplicationAdmin(admin.ModelAdmin):
    list_display = ["candidate_profile", "job", "organization", "status", "is_shortlisted", "applied_at"]
    list_filter = ["status", "is_shortlisted"]
    readonly_fields = ["status", "is_shortlisted"]


@admin.register(TalentPoolEntry)
class TalentPoolEntryAdmin(admin.ModelAdmin):
    list_display = ["candidate_profile", "organization", "status", "added_by", "updated_at"]
    list_filter = ["status"]


@admin.register(InternalNote)
class InternalNoteAdmin(admin.ModelAdmin):
    list_display = ["candidate_profile", "author_name", "organization", "created_at"]


@admin.register(CandidateTimelineEvent)
class CandidateTimelineEventAdmin(admin.ModelAdmin):
    list_display = ["event_title", "event_type", "candidate_profile", "organization", "is_candidate_visible", "created_at"]
    list_filter = ["event_type", "is_candidate_visible"]
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
