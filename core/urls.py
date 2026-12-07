from django.urls import path

from . import views

app_name = "core"

urlpatterns = [
    path("", views.home, name="home"),
    path("health/", views.health_check, name="health"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("workspace/hr/", views.hr_dashboard, name="hr_dashboard"),
    path("workspace/interviewer/", views.interviewer_dashboard, name="interviewer_dashboard"),
    path("candidate/", views.candidate_dashboard, name="candidate_dashboard"),
]
