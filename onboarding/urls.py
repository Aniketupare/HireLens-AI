from django.urls import path

from . import views

app_name = "onboarding"

urlpatterns = [
    # HR & Senior HR Offer Management
    path("workspace/offers/", views.hr_offers_list, name="hr_offers_list"),
    path(
        "workspace/applications/<object_id:application_id>/offer/new/",
        views.hr_offer_create,
        name="hr_offer_create",
    ),
    path("workspace/offers/<object_id:offer_id>/", views.hr_offer_detail, name="hr_offer_detail"),
    # HR & Senior HR Onboarding Management
    path("workspace/onboarding/", views.hr_onboarding_list, name="hr_onboarding_list"),
    path(
        "workspace/onboarding/<object_id:onboarding_id>/",
        views.hr_onboarding_detail,
        name="hr_onboarding_detail",
    ),
    # Candidate Offers & Onboarding
    path("candidate/offers/", views.candidate_offers_list, name="candidate_offers_list"),
    path("candidate/offers/<object_id:offer_id>/", views.candidate_offer_detail, name="candidate_offer_detail"),
    path(
        "candidate/onboarding/<object_id:onboarding_id>/",
        views.candidate_onboarding_detail,
        name="candidate_onboarding_detail",
    ),
    # Protected PDF & Joining Document Endpoints (Strict RBAC & Ownership)
    path("offers/<object_id:offer_id>/preview/", views.offer_pdf_preview, name="offer_pdf_preview"),
    path("offers/<object_id:offer_id>/pdf/", views.offer_pdf_download, name="offer_pdf_download"),
    path(
        "onboarding/documents/<object_id:doc_id>/preview/",
        views.joining_document_preview,
        name="joining_document_preview",
    ),
    path(
        "onboarding/documents/<object_id:doc_id>/download/",
        views.joining_document_download,
        name="joining_document_download",
    ),
]
