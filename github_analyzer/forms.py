from django import forms
from django.core.exceptions import ValidationError

from accounts.forms import _apply_bootstrap_classes

from .analyzer import normalize_github_username


class GitHubAnalysisTriggerForm(forms.Form):
    github_input = forms.CharField(
        label="GitHub username or profile URL (optional if already on profile/resume)",
        required=False,
        max_length=255,
        widget=forms.TextInput(
            attrs={"placeholder": "octocat or https://github.com/octocat"}
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def clean_github_input(self):
        raw = self.cleaned_data.get("github_input", "").strip()
        if not raw:
            return ""
        try:
            _, normalized_url = normalize_github_username(raw)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        return normalized_url
