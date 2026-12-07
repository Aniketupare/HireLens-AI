from django.apps import AppConfig


class InterviewsConfig(AppConfig):
    default_auto_field = "django_mongodb_backend.fields.ObjectIdAutoField"
    name = "interviews"
    verbose_name = "Human-Led Interviews"
