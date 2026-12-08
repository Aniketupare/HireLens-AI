import uuid

from django.core.files.base import ContentFile

from accounts.models import UserManager

from .models import (
    CandidatePersonalProfile,
    CandidateProfile,
    CandidateTimelineEvent,
    JobApplication,
    ResumeDocument,
)
from .resume_parser import ParsedResumeResult, parse_resume_upload


def normalize_skill_list(raw_skills) -> list[str]:
    """Normalize a list or comma-separated string of skills into deduplicated items."""
    if isinstance(raw_skills, str):
        items = [part.strip() for part in raw_skills.split(",")]
    else:
        items = [str(part).strip() for part in (raw_skills or [])]
    seen = set()
    result = []
    for item in items:
        if not item:
            continue
        key = item.lower()
        if key not in seen:
            seen.add(key)
            result.append(item[:80])
    return result


def compute_skill_overlap(job_required_skills: list[str], candidate_skills: list[str]) -> tuple[list[str], list[str], float]:
    """Factual deterministic overlap between job required skills and candidate listed skills."""
    required = normalize_skill_list(job_required_skills)
    if not required:
        return [], [], 0.0
    candidate_map = {s.lower(): s for s in normalize_skill_list(candidate_skills)}
    matched = [req for req in required if req.lower() in candidate_map]
    missing = [req for req in required if req.lower() not in candidate_map]
    percent = round((len(matched) / len(required)) * 100.0, 1)
    return matched, missing, percent


def record_timeline_event(
    *,
    organization,
    candidate_profile,
    event_type: str,
    event_title: str,
    event_description: str = "",
    application=None,
    details: dict | None = None,
    previous_status: str = "",
    new_status: str = "",
    responsible_user=None,
    is_candidate_visible: bool = False,
) -> CandidateTimelineEvent:
    """Append an immutable CandidateTimelineEvent record."""
    actor_name = ""
    if responsible_user is not None:
        actor_name = getattr(responsible_user, "full_name", "") or getattr(
            responsible_user, "email", ""
        )
    return CandidateTimelineEvent.objects.create(
        organization=organization,
        candidate_profile=candidate_profile,
        application=application,
        event_type=event_type,
        event_title=event_title,
        event_description=event_description,
        details=details or {},
        previous_status=previous_status,
        new_status=new_status,
        responsible_user=responsible_user,
        responsible_user_name=actor_name,
        is_candidate_visible=is_candidate_visible,
    )


def get_or_create_personal_profile(user) -> CandidatePersonalProfile:
    profile, _ = CandidatePersonalProfile.objects.get_or_create(user=user)
    return profile


def save_personal_resume(user, uploaded_file) -> tuple[ResumeDocument, bool]:
    """
    Validate, parse, and store a versioned personal resume for a candidate user.
    Returns (resume_document, is_duplicate).
    """
    personal_profile = get_or_create_personal_profile(user)
    parsed = parse_resume_upload(uploaded_file)

    existing = ResumeDocument.objects.filter(
        personal_profile=personal_profile,
        organization__isnull=True,
        file_hash=parsed.file_hash,
    ).first()
    if existing:
        return existing, True

    latest = (
        ResumeDocument.objects.filter(
            personal_profile=personal_profile, organization__isnull=True
        )
        .order_by("-version_number")
        .first()
    )
    next_version = (latest.version_number + 1) if latest else 1
    ResumeDocument.objects.filter(
        personal_profile=personal_profile, organization__isnull=True, is_current=True
    ).update(is_current=False)

    uploaded_file.seek(0)
    status = (
        ResumeDocument.ProcessingStatus.NEEDS_REVIEW
        if parsed.fields_requiring_confirmation
        else ResumeDocument.ProcessingStatus.PROCESSED
    )
    resume = ResumeDocument.objects.create(
        organization=None,
        candidate_profile=None,
        personal_profile=personal_profile,
        uploaded_by=user,
        version_number=next_version,
        is_current=True,
        file=uploaded_file,
        original_filename=parsed.safe_filename,
        file_type=parsed.file_type,
        file_size_bytes=parsed.file_size_bytes,
        file_hash=parsed.file_hash,
        extracted_text=parsed.extracted_text,
        parsed_data=parsed.to_parsed_dict(),
        fields_requiring_confirmation=parsed.fields_requiring_confirmation,
        processing_status=status,
    )
    return resume, False


def _save_org_resume_record(
    *,
    organization,
    candidate_profile: CandidateProfile,
    uploaded_by,
    parsed: ParsedResumeResult,
    file_obj,
) -> tuple[ResumeDocument, bool]:
    existing = ResumeDocument.objects.filter(
        organization=organization,
        candidate_profile=candidate_profile,
        file_hash=parsed.file_hash,
    ).first()
    if existing:
        return existing, True

    latest = (
        ResumeDocument.objects.filter(
            organization=organization, candidate_profile=candidate_profile
        )
        .order_by("-version_number")
        .first()
    )
    next_version = (latest.version_number + 1) if latest else 1
    ResumeDocument.objects.filter(
        organization=organization, candidate_profile=candidate_profile, is_current=True
    ).update(is_current=False)

    file_obj.seek(0)
    status = (
        ResumeDocument.ProcessingStatus.NEEDS_REVIEW
        if parsed.fields_requiring_confirmation
        else ResumeDocument.ProcessingStatus.PROCESSED
    )
    resume = ResumeDocument.objects.create(
        organization=organization,
        candidate_profile=candidate_profile,
        personal_profile=None,
        uploaded_by=uploaded_by,
        version_number=next_version,
        is_current=True,
        file=file_obj,
        original_filename=parsed.safe_filename,
        file_type=parsed.file_type,
        file_size_bytes=parsed.file_size_bytes,
        file_hash=parsed.file_hash,
        extracted_text=parsed.extracted_text,
        parsed_data=parsed.to_parsed_dict(),
        fields_requiring_confirmation=parsed.fields_requiring_confirmation,
        processing_status=status,
    )
    return resume, False


def clone_personal_resume_for_org(
    *,
    personal_resume: ResumeDocument,
    organization,
    candidate_profile: CandidateProfile,
    uploaded_by,
) -> tuple[ResumeDocument, bool]:
    """Create an isolated organization-scoped ResumeDocument snapshot from a candidate's personal resume."""
    existing = ResumeDocument.objects.filter(
        organization=organization,
        candidate_profile=candidate_profile,
        file_hash=personal_resume.file_hash,
    ).first()
    if existing:
        return existing, True

    latest = (
        ResumeDocument.objects.filter(
            organization=organization, candidate_profile=candidate_profile
        )
        .order_by("-version_number")
        .first()
    )
    next_version = (latest.version_number + 1) if latest else 1
    ResumeDocument.objects.filter(
        organization=organization, candidate_profile=candidate_profile, is_current=True
    ).update(is_current=False)

    with personal_resume.file.storage.open(personal_resume.file.name, "rb") as fh:
        raw_bytes = fh.read()

    ext = ".pdf" if personal_resume.file_type == "pdf" else ".docx"
    cloned_content = ContentFile(raw_bytes, name=f"{uuid.uuid4().hex}{ext}")
    resume = ResumeDocument.objects.create(
        organization=organization,
        candidate_profile=candidate_profile,
        personal_profile=None,
        uploaded_by=uploaded_by,
        version_number=next_version,
        is_current=True,
        file=cloned_content,
        original_filename=personal_resume.original_filename,
        file_type=personal_resume.file_type,
        file_size_bytes=personal_resume.file_size_bytes,
        file_hash=personal_resume.file_hash,
        extracted_text=personal_resume.extracted_text,
        parsed_data=personal_resume.parsed_data,
        fields_requiring_confirmation=personal_resume.fields_requiring_confirmation,
        processing_status=personal_resume.processing_status,
    )
    return resume, False


def ingest_resume_for_organization(
    *,
    organization,
    uploaded_file,
    uploaded_by,
    candidate_profile: CandidateProfile | None = None,
) -> tuple[CandidateProfile, ResumeDocument, bool]:
    """
    Validate and parse a resume for an organization, creating or updating an org-scoped
    CandidateProfile (without creating user login accounts) and recording timeline history.
    """
    parsed = parse_resume_upload(uploaded_file)

    if candidate_profile is None:
        # Check for exact duplicate file across the organization when no candidate was selected
        org_dup = ResumeDocument.objects.filter(
            organization=organization, file_hash=parsed.file_hash
        ).select_related("candidate_profile").first()
        if org_dup and org_dup.candidate_profile:
            return org_dup.candidate_profile, org_dup, True

        normalized_email = UserManager.normalize_email(parsed.email)
        if normalized_email:
            candidate_profile = CandidateProfile.objects.filter(
                organization=organization, email=normalized_email
            ).first()

        is_new_candidate = candidate_profile is None
        if is_new_candidate:
            candidate_profile = CandidateProfile.objects.create(
                organization=organization,
                user=None,
                full_name=parsed.full_name or "Unconfirmed Candidate",
                email=normalized_email,
                phone=parsed.phone,
                technical_skills=parsed.skills,
                education=parsed.education,
                experience=parsed.experience,
                projects=parsed.projects,
                github_url=parsed.github_url,
                linkedin_url=parsed.linkedin_url,
                source=CandidateProfile.Source.HR_IMPORT,
                needs_manual_confirmation=bool(parsed.fields_requiring_confirmation),
                fields_requiring_confirmation=parsed.fields_requiring_confirmation,
            )
        else:
            # Update empty fields without overwriting HR-verified data
            if not candidate_profile.phone and parsed.phone:
                candidate_profile.phone = parsed.phone
            if not candidate_profile.github_url and parsed.github_url:
                candidate_profile.github_url = parsed.github_url
            if not candidate_profile.linkedin_url and parsed.linkedin_url:
                candidate_profile.linkedin_url = parsed.linkedin_url
            if parsed.skills:
                candidate_profile.technical_skills = normalize_skill_list(
                    list(candidate_profile.technical_skills) + parsed.skills
                )
            candidate_profile.save()
    else:
        is_new_candidate = False

    resume, is_duplicate = _save_org_resume_record(
        organization=organization,
        candidate_profile=candidate_profile,
        uploaded_by=uploaded_by,
        parsed=parsed,
        file_obj=uploaded_file,
    )

    if not is_duplicate:
        if is_new_candidate:
            record_timeline_event(
                organization=organization,
                candidate_profile=candidate_profile,
                event_type=CandidateTimelineEvent.EventType.CANDIDATE_IMPORTED,
                event_title="Candidate imported from resume",
                event_description=f"Imported candidate record from {resume.original_filename} (v{resume.version_number}).",
                details={
                    "resume_version": resume.version_number,
                    "filename": resume.original_filename,
                    "needs_confirmation": parsed.fields_requiring_confirmation,
                },
                responsible_user=uploaded_by,
                is_candidate_visible=False,
            )
        else:
            event_type = (
                CandidateTimelineEvent.EventType.RESUME_UPLOADED
                if resume.version_number == 1
                else CandidateTimelineEvent.EventType.RESUME_UPDATED
            )
            record_timeline_event(
                organization=organization,
                candidate_profile=candidate_profile,
                event_type=event_type,
                event_title=f"Resume v{resume.version_number} uploaded",
                event_description=f"Uploaded {resume.original_filename}.",
                details={
                    "resume_version": resume.version_number,
                    "filename": resume.original_filename,
                },
                responsible_user=uploaded_by,
                is_candidate_visible=bool(candidate_profile.user_id),
            )

    return candidate_profile, resume, is_duplicate


def sync_candidate_profile_for_org(user, organization) -> CandidateProfile:
    """Create or refresh an org-scoped CandidateProfile from a registered candidate's personal profile."""
    personal = get_or_create_personal_profile(user)
    normalized_email = UserManager.normalize_email(user.email)
    cp = CandidateProfile.objects.filter(
        organization=organization, email=normalized_email
    ).first()
    if cp is None:
        cp = CandidateProfile.objects.create(
            organization=organization,
            user=user,
            full_name=user.full_name,
            email=normalized_email,
            phone=user.phone,
            location=personal.location,
            professional_summary=personal.professional_summary,
            education=personal.education,
            experience=personal.experience,
            technical_skills=personal.technical_skills,
            projects=personal.projects,
            github_url=personal.github_url,
            linkedin_url=personal.linkedin_url,
            portfolio_url=personal.portfolio_url,
            source=CandidateProfile.Source.CANDIDATE_PORTAL,
        )
    else:
        # Link existing HR-imported profile in this org if email matches the registered user
        cp.user = user
        cp.full_name = user.full_name or cp.full_name
        if user.phone:
            cp.phone = user.phone
        if personal.location:
            cp.location = personal.location
        if personal.professional_summary:
            cp.professional_summary = personal.professional_summary
        if personal.education:
            cp.education = personal.education
        if personal.experience:
            cp.experience = personal.experience
        if personal.technical_skills:
            cp.technical_skills = normalize_skill_list(
                list(cp.technical_skills) + list(personal.technical_skills)
            )
        if personal.projects:
            cp.projects = personal.projects
        if personal.github_url:
            cp.github_url = personal.github_url
        if personal.linkedin_url:
            cp.linkedin_url = personal.linkedin_url
        if personal.portfolio_url:
            cp.portfolio_url = personal.portfolio_url
        cp.needs_manual_confirmation = False
        cp.fields_requiring_confirmation = []
        cp.save()
    return cp


def apply_to_job(
    *,
    user,
    job,
    uploaded_resume=None,
    personal_resume: ResumeDocument | None = None,
    cover_note: str = "",
) -> JobApplication:
    """Submit a candidate application to a published job within that job's organization."""
    candidate_profile = sync_candidate_profile_for_org(user, job.organization)

    if JobApplication.objects.filter(job=job, candidate_profile=candidate_profile).exists():
        raise ValueError("You have already applied for this job.")

    attached_resume = None
    if uploaded_resume is not None:
        parsed = parse_resume_upload(uploaded_resume)
        attached_resume, _ = _save_org_resume_record(
            organization=job.organization,
            candidate_profile=candidate_profile,
            uploaded_by=user,
            parsed=parsed,
            file_obj=uploaded_resume,
        )
        # Also refresh candidate skills if resume introduced any additional factual skills
        if parsed.skills:
            candidate_profile.technical_skills = normalize_skill_list(
                list(candidate_profile.technical_skills) + parsed.skills
            )
            candidate_profile.save()
    elif personal_resume is not None:
        attached_resume, _ = clone_personal_resume_for_org(
            personal_resume=personal_resume,
            organization=job.organization,
            candidate_profile=candidate_profile,
            uploaded_by=user,
        )

    matched, missing, percent = compute_skill_overlap(
        job.required_skills, candidate_profile.technical_skills
    )

    application = JobApplication.objects.create(
        organization=job.organization,
        job=job,
        candidate_profile=candidate_profile,
        resume_document=attached_resume,
        status=JobApplication.Status.APPLIED,
        cover_note=cover_note.strip(),
        matched_skills=matched,
        missing_required_skills=missing,
        skill_match_percent=percent,
    )

    record_timeline_event(
        organization=job.organization,
        candidate_profile=candidate_profile,
        application=application,
        event_type=CandidateTimelineEvent.EventType.CANDIDATE_APPLIED,
        event_title=f"Applied for {job.title}",
        event_description=f"Submitted application for {job.title} ({job.department}).",
        details={
            "job_title": job.title,
            "resume_version": attached_resume.version_number if attached_resume else None,
        },
        new_status=JobApplication.Status.APPLIED,
        responsible_user=user,
        is_candidate_visible=True,
    )
    if attached_resume is not None:
        event_type = (
            CandidateTimelineEvent.EventType.RESUME_UPLOADED
            if attached_resume.version_number == 1
            else CandidateTimelineEvent.EventType.RESUME_UPDATED
        )
        record_timeline_event(
            organization=job.organization,
            candidate_profile=candidate_profile,
            application=application,
            event_type=event_type,
            event_title=f"Resume v{attached_resume.version_number} attached",
            event_description=f"Attached {attached_resume.original_filename} to application.",
            details={
                "resume_version": attached_resume.version_number,
                "filename": attached_resume.original_filename,
            },
            responsible_user=user,
            is_candidate_visible=True,
        )

    return application
