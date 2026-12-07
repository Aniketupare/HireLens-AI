from django.contrib import admin

from .models import GitHubAnalysis


@admin.register(GitHubAnalysis)
class GitHubAnalysisAdmin(admin.ModelAdmin):
    list_display = [
        "github_username",
        "availability_status",
        "organization",
        "candidate_profile",
        "created_at",
    ]
    list_filter = ["availability_status"]
    search_fields = ["github_username"]
