from django.apps import AppConfig


class OnboardingConfig(AppConfig):
    default_auto_field = "django_mongodb_backend.fields.ObjectIdAutoField"
    name = "onboarding"
    verbose_name = "Offers & Onboarding"
