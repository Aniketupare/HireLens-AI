from django.contrib import admin

from .models import JoiningDocument, OfferLetter, OnboardingRecord


class _ReadOnlyOfferAdmin(admin.ModelAdmin):
    """Prevent offer approval or issuance bypass through Django Admin."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(OfferLetter)
class OfferLetterAdmin(_ReadOnlyOfferAdmin):
    list_display = [
        "reference_number",
        "candidate_profile",
        "job_title",
        "status",
        "version_number",
        "issued_at",
    ]
    list_filter = ["status", "currency"]


@admin.register(OnboardingRecord)
class OnboardingRecordAdmin(admin.ModelAdmin):
    list_display = ["candidate_profile", "organization", "joining_date", "status", "updated_at"]
    list_filter = ["status"]
    readonly_fields = [
        "status",
        "joining_confirmed_by",
        "joining_confirmed_at",
        "completed_by",
        "completed_at",
    ]


@admin.register(JoiningDocument)
class JoiningDocumentAdmin(admin.ModelAdmin):
    list_display = ["title", "candidate_profile", "category", "review_status", "version_number"]
    list_filter = ["category", "review_status"]
