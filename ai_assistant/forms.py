from django import forms

from accounts.forms import _apply_bootstrap_classes
from recruitment.models import CandidateProfile, Job


class AIResumeSearchForm(forms.Form):
    query = forms.CharField(
        label="Natural-language candidate search",
        max_length=400,
        widget=forms.TextInput(
            attrs={
                "placeholder": "e.g., Find shortlisted backend developers with Python and Django skills",
            }
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)


class AIAssistantChatForm(forms.Form):
    message = forms.CharField(
        label="Ask Recruitment Assistant",
        max_length=1500,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "placeholder": "Ask about open jobs, application counts, upcoming interviews, pending evaluations, or draft a JD/questions...",
            }
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)


class AIQuestionGeneratorForm(forms.Form):
    CATEGORY_CHOICES = [
        ("technical", "Technical"),
        ("project_based", "Project-Based"),
        ("resume_based", "Resume-Based"),
        ("behavioral", "Behavioral"),
        ("coding_discussion", "Coding Discussion"),
    ]
    DIFFICULTY_CHOICES = [
        ("easy", "Easy"),
        ("medium", "Medium"),
        ("hard", "Hard"),
    ]

    job = forms.ModelChoiceField(
        label="Target job (optional)",
        queryset=Job.objects.none(),
        required=False,
    )
    candidate_profile = forms.ModelChoiceField(
        label="Candidate context (optional)",
        queryset=CandidateProfile.objects.none(),
        required=False,
    )
    categories = forms.MultipleChoiceField(
        label="Question types",
        choices=CATEGORY_CHOICES,
        initial=["technical", "project_based", "behavioral"],
        widget=forms.CheckboxSelectMultiple,
    )
    difficulty = forms.ChoiceField(label="Difficulty", choices=DIFFICULTY_CHOICES, initial="medium")
    count = forms.IntegerField(label="Count", min_value=1, max_value=6, initial=4)

    def __init__(self, *args, organization=None, **kwargs):
        super().__init__(*args, **kwargs)
        if organization is not None:
            self.fields["job"].queryset = Job.objects.filter(organization=organization).order_by("-created_at")
            self.fields["candidate_profile"].queryset = CandidateProfile.objects.filter(
                organization=organization
            ).order_by("full_name")
        _apply_bootstrap_classes(self)
        self.fields["categories"].widget.attrs["class"] = "form-check-input"
