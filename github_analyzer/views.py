from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from accounts.models import OrganizationMembership
from core.permissions import (
    candidate_access_required,
    get_org_object_or_404,
    org_role_required,
    parse_object_id,
)
from recruitment.models import CandidateProfile
from recruitment.services import get_or_create_personal_profile

from .forms import GitHubAnalysisTriggerForm
from .models import GitHubAnalysis
from .services import run_github_analysis


@require_POST
@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_trigger_github_analysis(request, candidate_id):
    """HR / Senior HR triggers or refreshes GitHub analysis for an org candidate."""
    org = request.active_org
    candidate = get_org_object_or_404(CandidateProfile, org, pk=candidate_id)
    form = GitHubAnalysisTriggerForm(request.POST)

    if not form.is_valid():
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, err)
        return redirect("recruitment:hr_candidate_detail", candidate_id=candidate.pk)

    github_input = form.cleaned_data.get("github_input", "")
    if github_input and github_input != candidate.github_url:
        candidate.github_url = github_input
        candidate.save()

    try:
        analysis, used_cache = run_github_analysis(
            organization=org,
            candidate_profile=candidate,
            triggered_by=request.user,
            github_input=github_input,
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("recruitment:hr_candidate_detail", candidate_id=candidate.pk)

    if used_cache:
        messages.info(
            request,
            "Returned recent cached GitHub analysis (cooldown active to avoid repeated API calls).",
        )
    elif analysis.availability_status == GitHubAnalysis.AvailabilityStatus.ANALYZED:
        messages.success(request, f"GitHub analysis completed for '{analysis.github_username}'.")
    else:
        messages.info(request, analysis.status_message or "GitHub analysis recorded.")

    return redirect("github_analyzer:hr_github_report", candidate_id=candidate.pk)


@org_role_required(
    OrganizationMembership.Role.SENIOR_HR,
    OrganizationMembership.Role.HR,
)
def hr_github_report(request, candidate_id):
    """Display full explainable GitHub report and history for an org candidate."""
    org = request.active_org
    candidate = get_org_object_or_404(CandidateProfile, org, pk=candidate_id)
    analyses = list(
        GitHubAnalysis.objects.filter(
            organization=org, candidate_profile=candidate
        ).order_by("-created_at")[:20]
    )
    selected_analysis = analyses[0] if analyses else None
    if requested_id := parse_object_id(request.GET.get("report", "")):
        for item in analyses:
            if item.pk == requested_id:
                selected_analysis = item
                break

    return render(
        request,
        "github_analyzer/hr_github_report.html",
        {
            "candidate": candidate,
            "analysis": selected_analysis,
            "history": analyses,
            "trigger_form": GitHubAnalysisTriggerForm(
                initial={"github_input": candidate.github_url}
            ),
        },
    )


@require_POST
@candidate_access_required
def candidate_trigger_github_analysis(request):
    """Allow authenticated candidates to analyze their own GitHub profile."""
    personal_profile = get_or_create_personal_profile(request.user)
    form = GitHubAnalysisTriggerForm(request.POST)

    if not form.is_valid():
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, err)
        return redirect("recruitment:candidate_profile_edit")

    github_input = form.cleaned_data.get("github_input", "")
    if github_input and github_input != personal_profile.github_url:
        personal_profile.github_url = github_input
        personal_profile.save(update_fields=["github_url", "updated_at"])

    try:
        analysis, used_cache = run_github_analysis(
            organization=None,
            personal_profile=personal_profile,
            triggered_by=request.user,
            github_input=github_input,
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("recruitment:candidate_profile_edit")

    if used_cache:
        messages.info(
            request,
            "Showing recent cached GitHub analysis (cooldown active to limit API calls).",
        )
    elif analysis.availability_status == GitHubAnalysis.AvailabilityStatus.ANALYZED:
        messages.success(request, f"GitHub analysis completed for '{analysis.github_username}'.")
    else:
        messages.info(request, analysis.status_message or "GitHub analysis recorded.")

    return redirect("github_analyzer:candidate_github_report")


@candidate_access_required
def candidate_github_report(request):
    """Display candidate's own GitHub analysis report and history."""
    personal_profile = get_or_create_personal_profile(request.user)
    analyses = list(
        GitHubAnalysis.objects.filter(
            personal_profile=personal_profile,
            organization__isnull=True,
        ).order_by("-created_at")[:20]
    )
    selected_analysis = analyses[0] if analyses else None
    if requested_id := parse_object_id(request.GET.get("report", "")):
        for item in analyses:
            if item.pk == requested_id:
                selected_analysis = item
                break

    return render(
        request,
        "github_analyzer/candidate_github_report.html",
        {
            "personal_profile": personal_profile,
            "analysis": selected_analysis,
            "history": analyses,
            "trigger_form": GitHubAnalysisTriggerForm(
                initial={"github_input": personal_profile.github_url}
            ),
        },
    )
