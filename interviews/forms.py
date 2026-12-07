from datetime import datetime, timezone as dt_timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django import forms
from django.core.exceptions import ValidationError

from accounts.forms import _apply_bootstrap_classes
from accounts.models import OrganizationMembership, User
from recruitment.models import JobApplication

from .models import InterviewEvaluation, InterviewTemplate


def _parse_local_datetime(naive_dt: datetime, tz_name: str) -> datetime:
    try:
        tz = ZoneInfo(tz_name or "UTC")
    except ZoneInfoNotFoundError:
        tz = dt_timezone.utc
    return naive_dt.replace(tzinfo=tz).astimezone(dt_timezone.utc)


class ScheduleInterviewForm(forms.Form):
    application = forms.ModelChoiceField(
        label="Shortlisted / Interview-stage Application",
        queryset=JobApplication.objects.none(),
    )
    title = forms.CharField(
        label="Interview title",
        max_length=180,
        widget=forms.TextInput(attrs={"placeholder": "Technical Deep Dive"}),
    )
    round_name = forms.CharField(
        label="Interview round name",
        max_length=120,
        widget=forms.TextInput(attrs={"placeholder": "Round 1 - Technical"}),
    )
    round_number = forms.IntegerField(
        label="Round number",
        min_value=1,
        max_value=20,
        required=False,
    )
    interviewers = forms.ModelMultipleChoiceField(
        label="Assign interviewers",
        queryset=User.objects.none(),
        widget=forms.CheckboxSelectMultiple(),
    )
    scheduled_start = forms.DateTimeField(
        label="Date and time",
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"],
    )
    duration_minutes = forms.IntegerField(
        label="Duration (minutes)",
        min_value=15,
        max_value=240,
        initial=45,
    )
    timezone_name = forms.ChoiceField(
        label="Time zone",
        choices=[
            ("UTC", "UTC"),
            ("Asia/Kolkata", "Asia/Kolkata (IST)"),
            ("America/New_York", "America/New_York (ET)"),
            ("America/Los_Angeles", "America/Los_Angeles (PT)"),
            ("Europe/London", "Europe/London (GMT/BST)"),
        ],
        initial="UTC",
    )
    template = forms.ModelChoiceField(
        label="Question template (optional)",
        queryset=InterviewTemplate.objects.none(),
        required=False,
    )
    custom_questions_text = forms.CharField(
        label="Additional custom questions (optional, one per line)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    instructions = forms.CharField(
        label="Candidate & panel instructions (optional)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *args, organization=None, preselected_app=None, **kwargs):
        super().__init__(*args, **kwargs)
        if organization is not None:
            self.fields["application"].queryset = (
                JobApplication.objects.select_related("job", "candidate_profile")
                .filter(
                    organization=organization,
                    status__in=[
                        JobApplication.Status.SHORTLISTED,
                        JobApplication.Status.INTERVIEW_SCHEDULED,
                        JobApplication.Status.INTERVIEW_COMPLETED,
                        JobApplication.Status.DECISION_PENDING,
                    ],
                )
                .order_by("-updated_at")
            )
            interviewer_ids = list(
                OrganizationMembership.objects.filter(
                    organization=organization,
                    is_active=True,
                    role__in=[
                        OrganizationMembership.Role.INTERVIEWER,
                        OrganizationMembership.Role.HR,
                        OrganizationMembership.Role.SENIOR_HR,
                    ],
                ).values_list("user_id", flat=True)
            )
            self.fields["interviewers"].queryset = User.objects.filter(
                pk__in=interviewer_ids, is_active=True
            ).order_by("full_name")
            self.fields["template"].queryset = InterviewTemplate.objects.filter(
                organization=organization
            ).order_by("name")

        if preselected_app is not None:
            self.fields["application"].initial = preselected_app

        _apply_bootstrap_classes(self)
        self.fields["interviewers"].widget.attrs["class"] = "form-check-input"

    def clean(self):
        cleaned = super().clean()
        dt = cleaned.get("scheduled_start")
        tz_name = cleaned.get("timezone_name") or "UTC"
        if dt and dt.tzinfo is None:
            cleaned["scheduled_start"] = _parse_local_datetime(dt, tz_name)
        return cleaned


class RescheduleInterviewForm(forms.Form):
    scheduled_start = forms.DateTimeField(
        label="New date and time",
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"],
    )
    duration_minutes = forms.IntegerField(
        label="Duration (minutes)",
        min_value=15,
        max_value=240,
    )
    timezone_name = forms.ChoiceField(
        label="Time zone",
        choices=[
            ("UTC", "UTC"),
            ("Asia/Kolkata", "Asia/Kolkata (IST)"),
            ("America/New_York", "America/New_York (ET)"),
            ("America/Los_Angeles", "America/Los_Angeles (PT)"),
            ("Europe/London", "Europe/London (GMT/BST)"),
        ],
    )
    reason = forms.CharField(
        label="Reschedule reason",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Interviewer availability change"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def clean(self):
        cleaned = super().clean()
        dt = cleaned.get("scheduled_start")
        tz_name = cleaned.get("timezone_name") or "UTC"
        if dt and dt.tzinfo is None:
            cleaned["scheduled_start"] = _parse_local_datetime(dt, tz_name)
        return cleaned


class ManualMeetingLinkForm(forms.Form):
    meeting_url = forms.URLField(
        label="Manual HTTPS meeting URL (explicit external fallback)",
        widget=forms.URLInput(attrs={"placeholder": "https://meet.example.com/room-id"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def clean_meeting_url(self):
        url = self.cleaned_data["meeting_url"].strip()
        if not url.lower().startswith("https://"):
            raise ValidationError("Manual meeting link must use HTTPS.")
        return url


class InterviewTemplateForm(forms.ModelForm):
    evaluation_criteria_text = forms.CharField(
        label="Evaluation criteria (comma-separated)",
        required=False,
        widget=forms.TextInput(
            attrs={"placeholder": "Technical understanding, Problem-solving, Communication"}
        ),
    )

    class Meta:
        model = InterviewTemplate
        fields = ["name", "round_type", "description"]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields["evaluation_criteria_text"].initial = ", ".join(
                self.instance.evaluation_criteria or []
            )
        _apply_bootstrap_classes(self)

    def save(self, commit=True):
        tpl = super().save(commit=False)
        raw = self.cleaned_data.get("evaluation_criteria_text", "")
        tpl.evaluation_criteria = [c.strip()[:120] for c in raw.split(",") if c.strip()]
        if commit:
            tpl.save()
        return tpl


class TemplateQuestionForm(forms.Form):
    category = forms.ChoiceField(
        label="Category",
        choices=[
            ("technical", "Technical"),
            ("project", "Project-based"),
            ("resume", "Resume-based"),
            ("behavioral", "Behavioral"),
            ("coding", "Coding discussion"),
        ],
    )
    difficulty = forms.ChoiceField(
        label="Difficulty",
        choices=[
            ("easy", "Easy"),
            ("medium", "Medium"),
            ("hard", "Hard"),
        ],
        initial="medium",
    )
    prompt = forms.CharField(
        label="Question prompt",
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    expected_points = forms.CharField(
        label="Expected answer points (internal)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)


class InterviewEvaluationForm(forms.Form):
    SCORE_CHOICES = [("", "Not scored")] + [(str(i), f"{i} / 5") for i in range(1, 6)]

    technical_understanding_score = forms.ChoiceField(
        label="Technical understanding (optional)",
        choices=SCORE_CHOICES,
        required=False,
    )
    problem_solving_score = forms.ChoiceField(
        label="Problem-solving (optional)",
        choices=SCORE_CHOICES,
        required=False,
    )
    communication_score = forms.ChoiceField(
        label="Communication of job-related answers (optional)",
        choices=SCORE_CHOICES,
        required=False,
    )
    strengths = forms.CharField(
        label="Technical & observed strengths",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    areas_for_improvement = forms.CharField(
        label="Areas for improvement",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    assessment_evidence = forms.CharField(
        label="Relevant assessment evidence (notes, code discussion, problem-solving examples)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    recommendation = forms.ChoiceField(
        label="Recommendation",
        choices=[("", "Select recommendation...")] + list(InterviewEvaluation.Recommendation.choices),
        required=False,
    )
    recommendation_reason = forms.CharField(
        label="Mandatory recommendation reason",
        required=False,
        widget=forms.Textarea(
            attrs={"rows": 3, "placeholder": "Explain the evidence supporting Select, Reject, or Hold."}
        ),
    )
    additional_comments = forms.CharField(
        label="Additional internal comments (optional)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, is_draft: bool = False, **kwargs):
        self.is_draft = is_draft
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def _clean_score(self, field_name):
        val = self.cleaned_data.get(field_name)
        return int(val) if val else None

    def clean_technical_understanding_score(self):
        return self._clean_score("technical_understanding_score")

    def clean_problem_solving_score(self):
        return self._clean_score("problem_solving_score")

    def clean_communication_score(self):
        return self._clean_score("communication_score")

    def clean(self):
        cleaned = super().clean()
        if not self.is_draft:
            if not (cleaned.get("recommendation") or "").strip():
                self.add_error("recommendation", "Please choose Select, Reject, or Hold.")
            if not (cleaned.get("strengths") or "").strip():
                self.add_error("strengths", "Please document observed strengths.")
            if not (cleaned.get("recommendation_reason") or "").strip():
                self.add_error(
                    "recommendation_reason",
                    "A written reason is mandatory for every recommendation.",
                )
        return cleaned
