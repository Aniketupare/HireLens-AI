from django.apps import AppConfig


class RecruitmentConfig(AppConfig):
    default_auto_field = "django_mongodb_backend.fields.ObjectIdAutoField"
    name = "recruitment"
    verbose_name = "Recruitment & ATS"
