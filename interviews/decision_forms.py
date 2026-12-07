from django import forms
from django.core.exceptions import ValidationError

from accounts.forms import _apply_bootstrap_classes

from .models import CandidateAppeal, HiringDecision, InterviewEvaluation


class ClarificationRequestForm(forms.Form):
    target_evaluation = forms.ChoiceField(
        label="Interviewer / evaluation to clarify",
        choices=(),
        required=False,
    )
    question = forms.CharField(
        label="Clarification question (confidential internal HR-interviewer thread)",
        widget=forms.Textarea(
            attrs={
                "rows": 2,
                "placeholder": "Ask about recommendation reasoning, technical observation, or conflicting panel scores...",
            }
        ),
    )

    def __init__(self, *args, evaluations=None, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [("", "Select panel evaluation (optional)")]
        for ev in evaluations or []:
            choices.append(
                (
                    str(ev.pk),
                    f"Round {ev.interview.round_number} - {ev.interviewer.full_name} ({ev.get_recommendation_display()})",
                )
            )
        self.fields["target_evaluation"].choices = choices
        _apply_bootstrap_classes(self)


class ClarificationReplyForm(forms.Form):
    reply = forms.CharField(
        label="Reply",
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Provide factual clarification..."}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)


class CandidateFeedbackForm(forms.Form):
    interview_round_label = forms.CharField(
        label="Interview round (optional — leave blank for pre-interview decisions)",
        max_length=120,
        required=False,
    )
    strengths = forms.CharField(
        label="Demonstrated strengths",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    areas_for_improvement = forms.CharField(
        label="Areas for improvement",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    assessment_gaps = forms.CharField(
        label="Specific assessment gaps",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    outcome_explanation = forms.CharField(
        label="Clear explanation of outcome (mandatory)",
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "placeholder": "Clear, respectful, candidate-safe explanation grounded in real evidence...",
            }
        ),
    )
    actionable_suggestions = forms.CharField(
        label="Actionable improvement suggestions",
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    changes_note = forms.CharField(
        label="Revision note (optional)",
        max_length=200,
        required=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)


class HiringDecisionForm(forms.Form):
    decision = forms.ChoiceField(
        label="Hiring decision",
        choices=HiringDecision.Decision.choices,
    )
    decision_reason = forms.CharField(
        label="Mandatory written reason",
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "placeholder": "Document the factual rationale. If disagreeing with panel recommendations, explain why.",
            }
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def clean_decision_reason(self):
        val = (self.cleaned_data.get("decision_reason") or "").strip()
        if not val:
            raise ValidationError("A written decision reason is mandatory.")
        return val


class CandidateAppealForm(forms.Form):
    appeal_reason = forms.CharField(
        label="Reason for requesting human review",
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "placeholder": "Explain what context or assessment detail you would like Senior HR to review.",
            }
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)

    def clean_appeal_reason(self):
        val = (self.cleaned_data.get("appeal_reason") or "").strip()
        if not val:
            raise ValidationError("Please provide a written reason for your appeal.")
        return val


class AppealResolutionForm(forms.Form):
    resolution_outcome = forms.ChoiceField(
        label="Appeal review decision",
        choices=CandidateAppeal.ResolutionOutcome.choices,
    )
    revised_decision = forms.ChoiceField(
        label="Revised hiring decision (if revising)",
        choices=[
            ("", "Not revising"),
            (HiringDecision.Decision.SELECTED, "Selected"),
            (HiringDecision.Decision.ON_HOLD, "On Hold"),
        ],
        required=False,
    )
    hr_response = forms.CharField(
        label="Mandatory Senior HR written response",
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "placeholder": "Provide a clear written explanation for the candidate.",
            }
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_bootstrap_classes(self)
