from django.apps import AppConfig


class AiAssistantConfig(AppConfig):
    default_auto_field = "django_mongodb_backend.fields.ObjectIdAutoField"
    name = "ai_assistant"
    verbose_name = "AI Recruitment Assistant"
