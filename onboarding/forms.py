from django import forms
from django.core.exceptions import ValidationError

from accounts.forms import _apply_bootstrap_classes

from .models import JoiningDocument, OfferLetter
from .services import ALLOWED_JOINING_DOC_EXTS, MAX_JOINING_DOC_BYTES


class OfferLetterForm(forms.ModelForm):
    class Meta:
        model = OfferLetter
        fields = [
            "job_title",
            "department",
            "employment_type",
            "work_location",
            "compensation_amount",
            "currency",
            "compensation_period",
            "compensation_notes",
            "joining_date",
            "expiry_date",
            "reporting_manager",
            "terms_and_conditions",
        ]
        widgets = {
            "joining_date": forms.DateInput(attrs={"type": "date"}),
            "expiry_date": forms.DateInput(attrs={"type": "date"}),
            "terms_and_conditions": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)


class OnboardingJoiningDateForm(forms.Form):
    joining_date = forms.DateField(
        label="Scheduled joining date",
        widget=forms.DateInput(attrs={"type": "date"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)


class JoiningDocumentRequestForm(forms.Form):
    title = forms.CharField(
        label="Document title",
        max_length=150,
        widget=forms.TextInput(attrs={"placeholder": "e.g., Fictional Degree Certificate"}),
    )
    category = forms.ChoiceField(
        label="Category",
        choices=JoiningDocument.Category.choices,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)


class JoiningDocumentUploadForm(forms.Form):
    file = forms.FileField(
        label="Upload document (PDF, DOCX, PNG, JPG; max 5 MB; fictional demo files only)",
        widget=forms.FileInput(attrs={"accept": ".pdf,.docx,.png,.jpg,.jpeg"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def clean_file(self):
        f = self.cleaned_data["file"]
        name = (f.name or "").lower()
        if not any(name.endswith(ext) for ext in ALLOWED_JOINING_DOC_EXTS):
            raise ValidationError("Only PDF, DOCX, PNG, and JPG documents are allowed.")
        if f.size > MAX_JOINING_DOC_BYTES:
            raise ValidationError("Document must not exceed 5 MB.")
        return f


class JoiningDocumentReviewForm(forms.Form):
    review_status = forms.ChoiceField(
        label="Review outcome",
        choices=[
            (JoiningDocument.ReviewStatus.VERIFIED, "Verified by HR"),
            (JoiningDocument.ReviewStatus.CORRECTION_REQUESTED, "Correction Requested"),
        ],
    )
    hr_review_comment = forms.CharField(
        label="HR review comments",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Note verification result or required correction"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)
