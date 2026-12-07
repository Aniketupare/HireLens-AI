from django import forms
from django.core.exceptions import ValidationError

from accounts.forms import _apply_bootstrap_classes
from accounts.models import UserManager

from .models import CandidateProfile, Job, JobApplication
from .resume_parser import ALLOWED_RESUME_EXTENSIONS, MAX_BULK_RESUME_FILES, MAX_RESUME_SIZE_BYTES
from .services import normalize_skill_list


def _lines_to_list(raw_text: str) -> list[str]:
    return [line.strip() for line in (raw_text or "").splitlines() if line.strip()]


def _list_to_lines(items) -> str:
    if not items:
        return ""
    out = []
    for item in items:
        if isinstance(item, dict):
            parts = [str(v) for v in item.values() if v]
            out.append(" - ".join(parts))
        else:
            out.append(str(item))
    return "\n".join(out)


class JobForm(forms.ModelForm):
    required_skills_text = forms.CharField(
        label="Required skills (comma-separated)",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Python, Django, MongoDB, REST API"}),
    )
    preferred_skills_text = forms.CharField(
        label="Preferred skills (comma-separated)",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Docker, Git, Pytest"}),
    )

    class Meta:
        model = Job
        fields = [
            "title",
            "department",
            "employment_type",
            "work_mode",
            "location",
            "vacancies",
            "min_experience_years",
            "education_requirements",
            "salary_range",
            "application_deadline",
            "description",
            "responsibilities",
        ]
        widgets = {
            "application_deadline": forms.DateInput(attrs={"type": "date"}),
            "description": forms.Textarea(attrs={"rows": 4}),
            "responsibilities": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields["required_skills_text"].initial = ", ".join(
                self.instance.required_skills or []
            )
            self.fields["preferred_skills_text"].initial = ", ".join(
                self.instance.preferred_skills or []
            )
        _apply_bootstrap_classes(self)

    def save(self, commit=True):
        job = super().save(commit=False)
        job.required_skills = normalize_skill_list(
            self.cleaned_data.get("required_skills_text", "")
        )
        job.preferred_skills = normalize_skill_list(
            self.cleaned_data.get("preferred_skills_text", "")
        )
        if commit:
            job.save()
        return job


class CandidatePersonalProfileForm(forms.Form):
    full_name = forms.CharField(label="Full name", max_length=150)
    phone = forms.CharField(label="Phone number", max_length=30, required=False)
    location = forms.CharField(label="Location", max_length=120, required=False)
    professional_summary = forms.CharField(
        label="Professional summary",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    technical_skills_text = forms.CharField(
        label="Technical skills (comma-separated)",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Python, Django, SQL, Git"}),
    )
    education_text = forms.CharField(
        label="Education (one entry per line)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    experience_text = forms.CharField(
        label="Experience (one entry per line)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    projects_text = forms.CharField(
        label="Projects (one entry per line)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    github_url = forms.URLField(label="GitHub profile URL", required=False)
    linkedin_url = forms.URLField(label="LinkedIn profile URL", required=False)
    portfolio_url = forms.URLField(label="Portfolio URL", required=False)

    def __init__(self, *args, user=None, personal_profile=None, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.is_bound and user is not None and personal_profile is not None:
            self.initial.update(
                {
                    "full_name": user.full_name,
                    "phone": user.phone,
                    "location": personal_profile.location,
                    "professional_summary": personal_profile.professional_summary,
                    "technical_skills_text": ", ".join(personal_profile.technical_skills or []),
                    "education_text": _list_to_lines(personal_profile.education),
                    "experience_text": _list_to_lines(personal_profile.experience),
                    "projects_text": _list_to_lines(personal_profile.projects),
                    "github_url": personal_profile.github_url,
                    "linkedin_url": personal_profile.linkedin_url,
                    "portfolio_url": personal_profile.portfolio_url,
                }
            )
        _apply_bootstrap_classes(self)


class HRCandidateProfileForm(forms.ModelForm):
    technical_skills_text = forms.CharField(
        label="Technical skills (comma-separated)",
        required=False,
    )
    education_text = forms.CharField(
        label="Education (one entry per line)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    experience_text = forms.CharField(
        label="Experience (one entry per line)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    projects_text = forms.CharField(
        label="Projects (one entry per line)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    mark_confirmed = forms.BooleanField(
        label="Confirm extracted details reviewed",
        required=False,
    )

    class Meta:
        model = CandidateProfile
        fields = [
            "full_name",
            "email",
            "phone",
            "location",
            "professional_summary",
            "github_url",
            "linkedin_url",
            "portfolio_url",
        ]
        widgets = {
            "professional_summary": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields["technical_skills_text"].initial = ", ".join(
                self.instance.technical_skills or []
            )
            self.fields["education_text"].initial = _list_to_lines(self.instance.education)
            self.fields["experience_text"].initial = _list_to_lines(self.instance.experience)
            self.fields["projects_text"].initial = _list_to_lines(self.instance.projects)
            self.fields["mark_confirmed"].initial = not self.instance.needs_manual_confirmation
        _apply_bootstrap_classes(self)

    def clean_email(self):
        email = UserManager.normalize_email(self.cleaned_data.get("email", ""))
        if email and self.instance and self.instance.organization_id:
            dup = (
                CandidateProfile.objects.filter(
                    organization=self.instance.organization, email=email
                )
                .exclude(pk=self.instance.pk)
                .exists()
            )
            if dup:
                raise ValidationError(
                    "Another candidate in your organization already uses this email."
                )
        return email

    def save(self, commit=True):
        cp = super().save(commit=False)
        cp.technical_skills = normalize_skill_list(
            self.cleaned_data.get("technical_skills_text", "")
        )
        cp.education = _lines_to_list(self.cleaned_data.get("education_text", ""))
        cp.experience = _lines_to_list(self.cleaned_data.get("experience_text", ""))
        cp.projects = _lines_to_list(self.cleaned_data.get("projects_text", ""))
        if self.cleaned_data.get("mark_confirmed"):
            cp.needs_manual_confirmation = False
            cp.fields_requiring_confirmation = []
        if commit:
            cp.save()
        return cp


class SingleResumeUploadForm(forms.Form):
    file = forms.FileField(
        label="Resume file (PDF or DOCX, max 5 MB)",
        widget=forms.FileInput(attrs={"accept": ".pdf,.docx"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def clean_file(self):
        f = self.cleaned_data["file"]
        name = (f.name or "").lower()
        if not any(name.endswith(ext) for ext in ALLOWED_RESUME_EXTENSIONS):
            raise ValidationError("Only PDF and DOCX files are supported.")
        if f.size > MAX_RESUME_SIZE_BYTES:
            raise ValidationError("Resume file size must not exceed 5 MB.")
        return f


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput(attrs={"accept": ".pdf,.docx", "multiple": True}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single_clean = super().clean
        if isinstance(data, (list, tuple)):
            return [single_clean(item, initial) for item in data]
        return [single_clean(data, initial)] if data else []


class BulkResumeUploadForm(forms.Form):
    files = MultipleFileField(
        label=f"Select up to {MAX_BULK_RESUME_FILES} PDF or DOCX resumes (max 5 MB each)"
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def clean_files(self):
        files = self.cleaned_data.get("files") or []
        if not files:
            raise ValidationError("Please select at least one resume file.")
        if len(files) > MAX_BULK_RESUME_FILES:
            raise ValidationError(
                f"You can upload at most {MAX_BULK_RESUME_FILES} resumes per bulk request."
            )
        return files


class JobApplicationForm(forms.Form):
    resume_file = forms.FileField(
        label="Upload resume for this application (PDF or DOCX, max 5 MB)",
        required=False,
        widget=forms.FileInput(attrs={"accept": ".pdf,.docx"}),
    )
    use_saved_resume = forms.BooleanField(
        label="Use my current saved profile resume",
        required=False,
        initial=True,
    )
    cover_note = forms.CharField(
        label="Application note (optional)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Brief note regarding your interest and relevant work"}),
    )

    def __init__(self, *args, has_saved_resume: bool = False, **kwargs):
        self.has_saved_resume = has_saved_resume
        super().__init__(*args, **kwargs)
        if not has_saved_resume:
            self.fields.pop("use_saved_resume", None)
        _apply_bootstrap_classes(self)

    def clean(self):
        cleaned = super().clean()
        uploaded = cleaned.get("resume_file")
        use_saved = cleaned.get("use_saved_resume", False)
        if not uploaded and not (self.has_saved_resume and use_saved):
            raise ValidationError(
                "Please upload a PDF or DOCX resume (or choose your saved profile resume)."
            )
        return cleaned


class ApplicationStatusUpdateForm(forms.Form):
    status = forms.ChoiceField(label="New stage", choices=())
    note = forms.CharField(
        label="Status note (optional)",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Reason or context for stage update"}),
    )

    def __init__(self, *args, application: JobApplication, **kwargs):
        super().__init__(*args, **kwargs)
        allowed = JobApplication.PHASE3_HR_TRANSITIONS.get(application.status, set())
        label_map = dict(JobApplication.Status.choices)
        self.fields["status"].choices = [
            (val, label_map[val]) for val in sorted(allowed)
        ]
        _apply_bootstrap_classes(self)


class InternalNoteForm(forms.Form):
    content = forms.CharField(
        label="Internal HR note (confidential)",
        widget=forms.Textarea(
            attrs={"rows": 3, "placeholder": "Add internal observations for HR team only"}
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)


class TalentPoolAddForm(forms.Form):
    source_application = forms.ChoiceField(
        label="Relevant previous application (optional)",
        choices=(),
        required=False,
    )
    skills_tags_text = forms.CharField(
        label="Skills & tags (comma-separated)",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Python, Backend, Leadership"}),
    )
    reason = forms.CharField(
        label="Reason for saving to talent pool (mandatory)",
        widget=forms.Textarea(
            attrs={"rows": 2, "placeholder": "Strong engineering depth; keep in mind for upcoming Q3 backend roles."}
        ),
    )
    internal_notes = forms.CharField(
        label="Internal notes (optional)",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, applications=None, candidate=None, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [("", "General talent pool entry")]
        for app in applications or []:
            choices.append((str(app.pk), f"{app.job.title} ({app.get_status_display()})"))
        self.fields["source_application"].choices = choices
        if candidate is not None and not self.is_bound:
            self.fields["skills_tags_text"].initial = ", ".join(
                candidate.technical_skills or []
            )
        _apply_bootstrap_classes(self)

    def clean_reason(self):
        val = (self.cleaned_data.get("reason") or "").strip()
        if not val:
            raise ValidationError("Please state a reason for adding this candidate to the talent pool.")
        return val
