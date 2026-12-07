from django.apps import AppConfig


class GithubAnalyzerConfig(AppConfig):
    default_auto_field = "django_mongodb_backend.fields.ObjectIdAutoField"
    name = "github_analyzer"
    verbose_name = "GitHub & Code Quality Analyzer"
