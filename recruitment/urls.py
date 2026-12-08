from django.urls import path

from . import views

app_name = "recruitment"

urlpatterns = [
    # HR & Senior HR: Job Management
    path("workspace/jobs/", views.hr_job_list, name="hr_job_list"),
    path("workspace/jobs/new/", views.hr_job_create, name="hr_job_create"),
    path("workspace/jobs/<object_id:job_id>/edit/", views.hr_job_edit, name="hr_job_edit"),
    path("workspace/jobs/<object_id:job_id>/publish/", views.hr_job_publish, name="hr_job_publish"),
    path("workspace/jobs/<object_id:job_id>/close/", views.hr_job_close, name="hr_job_close"),
    path(
        "workspace/jobs/<object_id:job_id>/applicants/",
        views.hr_applicant_list,
        name="hr_job_applicants",
    ),
    # HR & Senior HR: ATS & Candidate Management
    path("workspace/applicants/", views.hr_applicant_list, name="hr_applicant_list"),
    path(
        "workspace/applicants/<object_id:application_id>/status/",
        views.hr_application_status_update,
        name="hr_application_status_update",
    ),
    path(
        "workspace/applicants/<object_id:application_id>/shortlist/",
        views.hr_shortlist_toggle,
        name="hr_shortlist_toggle",
    ),
    path("workspace/compare/", views.hr_candidate_compare, name="hr_candidate_compare"),
    path("workspace/candidates/", views.hr_candidate_list, name="hr_candidate_list"),
    path(
        "workspace/candidates/<object_id:candidate_id>/",
        views.hr_candidate_detail,
        name="hr_candidate_detail",
    ),
    path(
        "workspace/candidates/<object_id:candidate_id>/edit/",
        views.hr_candidate_edit,
        name="hr_candidate_edit",
    ),
    path(
        "workspace/candidates/<object_id:candidate_id>/notes/",
        views.hr_candidate_add_note,
        name="hr_candidate_add_note",
    ),
    path(
        "workspace/candidates/<object_id:candidate_id>/resume/",
        views.hr_candidate_upload_resume,
        name="hr_candidate_upload_resume",
    ),
    path(
        "workspace/candidates/<object_id:candidate_id>/export/",
        views.hr_candidate_export,
        name="hr_candidate_export",
    ),
    path(
        "workspace/candidates/<object_id:candidate_id>/erase/",
        views.hr_candidate_erase,
        name="hr_candidate_erase",
    ),
    path("workspace/resumes/bulk-upload/", views.hr_bulk_resume_upload, name="hr_bulk_resume_upload"),
    # Talent Pool Management
    path("workspace/talent-pool/", views.hr_talent_pool_list, name="hr_talent_pool_list"),
    path(
        "workspace/candidates/<object_id:candidate_id>/talent-pool/add/",
        views.hr_talent_pool_add,
        name="hr_talent_pool_add",
    ),
    path(
        "workspace/talent-pool/<object_id:entry_id>/archive/",
        views.hr_talent_pool_archive,
        name="hr_talent_pool_archive",
    ),
    # Protected Resume Preview & Download
    path("resumes/<object_id:resume_id>/preview/", views.resume_preview, name="resume_preview"),
    path("resumes/<object_id:resume_id>/download/", views.resume_download, name="resume_download"),
    # Candidate Portal
    path("jobs/", views.candidate_job_board, name="candidate_job_board"),
    path("jobs/<object_id:job_id>/", views.candidate_job_detail, name="candidate_job_detail"),
    path("jobs/<object_id:job_id>/apply/", views.candidate_job_apply, name="candidate_job_apply"),
    path("candidate/profile/", views.candidate_profile_edit, name="candidate_profile_edit"),
    path("candidate/data-export/", views.candidate_data_export, name="candidate_data_export"),
    path("candidate/applications/", views.candidate_applications, name="candidate_applications"),
    path(
        "candidate/applications/<object_id:application_id>/",
        views.candidate_application_detail,
        name="candidate_application_detail",
    ),
    path(
        "candidate/applications/<object_id:application_id>/withdraw/",
        views.candidate_application_withdraw,
        name="candidate_application_withdraw",
    ),
]
