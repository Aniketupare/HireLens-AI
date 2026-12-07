from django.urls import path

from . import views

app_name = "github_analyzer"

urlpatterns = [
    path(
        "workspace/candidates/<object_id:candidate_id>/github/",
        views.hr_github_report,
        name="hr_github_report",
    ),
    path(
        "workspace/candidates/<object_id:candidate_id>/github/analyze/",
        views.hr_trigger_github_analysis,
        name="hr_trigger_github_analysis",
    ),
    path(
        "candidate/github/",
        views.candidate_github_report,
        name="candidate_github_report",
    ),
    path(
        "candidate/github/analyze/",
        views.candidate_trigger_github_analysis,
        name="candidate_trigger_github_analysis",
    ),
]
