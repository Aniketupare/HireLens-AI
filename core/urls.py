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
    path("notifications/", views.notifications_list, name="notifications_list"),
    path(
        "notifications/<object_id:notification_id>/read/",
        views.mark_notification_read,
        name="mark_notification_read",
    ),
    path(
        "notifications/mark-all-read/",
        views.mark_all_notifications_read,
        name="mark_all_notifications_read",
    ),
]
