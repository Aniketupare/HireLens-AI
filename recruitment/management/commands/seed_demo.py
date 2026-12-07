from datetime import timedelta
import secrets

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from accounts.models import Organization, OrganizationMembership, User
from interviews.decision_services import save_hiring_decision
from interviews.models import HiringDecision
from onboarding.models import OfferLetter, OnboardingRecord
from onboarding.services import (
    approve_offer,
    initiate_onboarding,
    issue_offer,
    respond_to_offer,
    save_offer_draft,
)
from recruitment.models import (
    CandidatePersonalProfile,
    CandidateProfile,
    CandidateTimelineEvent,
    InternalNote,
    Job,
    JobApplication,
    TalentPoolEntry,
)
from recruitment.services import compute_skill_overlap, record_timeline_event


class Command(BaseCommand):
    help = "Seed fictional demonstration data for local development (idempotent, dev-only)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--password",
            type=str,
            default="",
            help="Password for newly created demo accounts. If omitted, a random password is generated.",
        )
        parser.add_argument(
            "--allow-non-debug",
            action="store_true",
            help="Allow running even when DJANGO_DEBUG is False (not recommended for production).",
        )

    def handle(self, *args, **options):
        if not settings.DEBUG and not options["allow_non_debug"]:
            raise CommandError(
                "seed_demo is restricted to development (DJANGO_DEBUG=True)."
            )

        supplied_password = options["password"].strip()
        demo_password = supplied_password or secrets.token_urlsafe(12)

        def ensure_user(email, full_name, **extra):
            user, created = User.objects.get_or_create(
                email=email.lower(),
                defaults={"full_name": full_name, **extra},
            )
            if created:
                user.set_password(demo_password)
                user.save()
            return user, created

        # Organization 1: Northstar Engineering
        ns_senior, _ = ensure_user("senior.hr@northstar.demo", "Maya Lin (Senior HR)")
        ns_hr, _ = ensure_user("hr@northstar.demo", "Liam Brooks (HR)")
        ns_int, _ = ensure_user("interviewer@northstar.demo", "Noah Patel (Interviewer)")
        org1, _ = Organization.objects.get_or_create(
            slug="northstar-engineering",
            defaults={
                "name": "Northstar Engineering",
                "company_email": "careers@northstar.demo",
                "industry": "Software Engineering",
                "website": "https://northstar.example.com",
                "description": "Cloud infrastructure and developer tooling.",
                "created_by": ns_senior,
            },
        )
        OrganizationMembership.objects.get_or_create(
            user=ns_senior, organization=org1, defaults={"role": OrganizationMembership.Role.SENIOR_HR}
        )
        OrganizationMembership.objects.get_or_create(
            user=ns_hr, organization=org1, defaults={"role": OrganizationMembership.Role.HR}
        )
        OrganizationMembership.objects.get_or_create(
            user=ns_int, organization=org1, defaults={"role": OrganizationMembership.Role.INTERVIEWER}
        )

        # Organization 2: Verdant HealthTech
        vh_senior, _ = ensure_user("senior.hr@verdant.demo", "Priya Nair (Senior HR)")
        vh_hr, _ = ensure_user("hr@verdant.demo", "Ethan Cole (HR)")
        vh_int, _ = ensure_user("interviewer@verdant.demo", "Sofia Rossi (Interviewer)")
        org2, _ = Organization.objects.get_or_create(
            slug="verdant-healthtech",
            defaults={
                "name": "Verdant HealthTech",
                "company_email": "talent@verdant.demo",
                "industry": "Healthcare Technology",
                "website": "https://verdant.example.com",
                "description": "Clinical workflow and patient analytics software.",
                "created_by": vh_senior,
            },
        )
        OrganizationMembership.objects.get_or_create(
            user=vh_senior, organization=org2, defaults={"role": OrganizationMembership.Role.SENIOR_HR}
        )
        OrganizationMembership.objects.get_or_create(
            user=vh_hr, organization=org2, defaults={"role": OrganizationMembership.Role.HR}
        )
        OrganizationMembership.objects.get_or_create(
            user=vh_int, organization=org2, defaults={"role": OrganizationMembership.Role.INTERVIEWER}
        )

        # Candidates
        cand1, _ = ensure_user("alex.rivera@candidate.demo", "Alex Rivera", phone="555-0142")
        CandidatePersonalProfile.objects.get_or_create(
            user=cand1,
            defaults={
                "location": "Austin, TX",
                "professional_summary": "Backend engineer focused on Python, Django, and MongoDB services.",
                "technical_skills": ["Python", "Django", "MongoDB", "Docker", "Git"],
                "education": ["B.S. Computer Science, State University (2022)"],
                "experience": ["Software Engineer at Acme Cloud (2022-2025)"],
                "projects": ["Open-source API rate limiter in Python"],
            },
        )
        cand2, _ = ensure_user("jordan.kim@candidate.demo", "Jordan Kim", phone="555-0188")
        CandidatePersonalProfile.objects.get_or_create(
            user=cand2,
            defaults={
                "location": "Seattle, WA",
                "professional_summary": "Full-stack developer working with Python, JavaScript, and PostgreSQL.",
                "technical_skills": ["Python", "JavaScript", "HTML5", "CSS3", "PostgreSQL"],
                "education": ["B.S. Software Engineering (2021)"],
                "experience": ["Web Developer at Harbor Systems (2021-2025)"],
                "projects": ["Accessible team scheduling portal"],
            },
        )

        # Published Jobs
        job1, _ = Job.objects.get_or_create(
            organization=org1,
            title="Backend Python Engineer",
            defaults={
                "department": "Platform",
                "employment_type": Job.EmploymentType.FULL_TIME,
                "work_mode": Job.WorkMode.HYBRID,
                "location": "Austin, TX",
                "description": "Build multi-tenant web backends and data pipelines using Python and Django.",
                "responsibilities": "Design APIs, maintain MongoDB schemas, and collaborate in code reviews.",
                "required_skills": ["Python", "Django", "MongoDB", "Git"],
                "preferred_skills": ["Docker", "Pytest"],
                "min_experience_years": 2,
                "education_requirements": "Bachelor's degree in CS or equivalent practical experience",
                "vacancies": 2,
                "status": Job.Status.PUBLISHED,
                "created_by": ns_senior,
            },
        )
        if job1.status != Job.Status.PUBLISHED:
            job1.publish()
            job1.save()

        job2, _ = Job.objects.get_or_create(
            organization=org1,
            title="Platform Reliability Engineer",
            defaults={
                "department": "Infrastructure",
                "employment_type": Job.EmploymentType.FULL_TIME,
                "work_mode": Job.WorkMode.REMOTE,
                "location": "Remote (US)",
                "description": "Improve observability, deployment reliability, and automated testing.",
                "responsibilities": "Maintain CI/CD workflows and Python automation services.",
                "required_skills": ["Python", "Linux", "Docker", "CI/CD"],
                "preferred_skills": ["MongoDB"],
                "min_experience_years": 3,
                "vacancies": 1,
                "status": Job.Status.PUBLISHED,
                "created_by": ns_hr,
            },
        )
        if job2.status != Job.Status.PUBLISHED:
            job2.publish()
            job2.save()

        job3, _ = Job.objects.get_or_create(
            organization=org2,
            title="Full-Stack Product Engineer",
            defaults={
                "department": "Clinical Apps",
                "employment_type": Job.EmploymentType.FULL_TIME,
                "work_mode": Job.WorkMode.REMOTE,
                "location": "Remote",
                "description": "Develop patient-facing and clinician tools with Django and modern web standards.",
                "responsibilities": "Build accessible templates, forms, and backend integrations.",
                "required_skills": ["Python", "JavaScript", "HTML5", "CSS3"],
                "preferred_skills": ["PostgreSQL", "Bootstrap"],
                "min_experience_years": 2,
                "vacancies": 1,
                "status": Job.Status.PUBLISHED,
                "created_by": vh_senior,
            },
        )
        if job3.status != Job.Status.PUBLISHED:
            job3.publish()
            job3.save()

        # Org-scoped CandidateProfiles & Applications
        cp1, _ = CandidateProfile.objects.get_or_create(
            organization=org1,
            email=cand1.email,
            defaults={
                "user": cand1,
                "full_name": cand1.full_name,
                "phone": cand1.phone,
                "location": "Austin, TX",
                "technical_skills": ["Python", "Django", "MongoDB", "Docker", "Git"],
                "experience": ["Software Engineer at Acme Cloud (2022-2025)"],
                "education": ["B.S. Computer Science, State University (2022)"],
                "projects": ["Open-source API rate limiter in Python"],
                "source": CandidateProfile.Source.CANDIDATE_PORTAL,
            },
        )
        matched1, missing1, pct1 = compute_skill_overlap(job1.required_skills, cp1.technical_skills)
        app1, app1_created = JobApplication.objects.get_or_create(
            job=job1,
            candidate_profile=cp1,
            defaults={
                "organization": org1,
                "status": JobApplication.Status.SHORTLISTED,
                "is_shortlisted": True,
                "matched_skills": matched1,
                "missing_required_skills": missing1,
                "skill_match_percent": pct1,
            },
        )
        if app1_created:
            record_timeline_event(
                organization=org1,
                candidate_profile=cp1,
                application=app1,
                event_type=CandidateTimelineEvent.EventType.CANDIDATE_APPLIED,
                event_title=f"Applied for {job1.title}",
                new_status=JobApplication.Status.APPLIED,
                responsible_user=cand1,
                is_candidate_visible=True,
            )
            record_timeline_event(
                organization=org1,
                candidate_profile=cp1,
                application=app1,
                event_type=CandidateTimelineEvent.EventType.CANDIDATE_SHORTLISTED,
                event_title=f"Shortlisted for {job1.title}",
                event_description="Strong overlap with required Python and Django skills.",
                previous_status=JobApplication.Status.APPLIED,
                new_status=JobApplication.Status.SHORTLISTED,
                responsible_user=ns_hr,
                is_candidate_visible=True,
            )
            InternalNote.objects.create(
                organization=org1,
                candidate_profile=cp1,
                application=app1,
                author=ns_hr,
                author_name=ns_hr.full_name,
                content="Strong backend project background; ready for technical interview scheduling.",
            )

        cp2, _ = CandidateProfile.objects.get_or_create(
            organization=org2,
            email=cand2.email,
            defaults={
                "user": cand2,
                "full_name": cand2.full_name,
                "phone": cand2.phone,
                "location": "Seattle, WA",
                "technical_skills": ["Python", "JavaScript", "HTML5", "CSS3", "PostgreSQL"],
                "experience": ["Web Developer at Harbor Systems (2021-2025)"],
                "education": ["B.S. Software Engineering (2021)"],
                "source": CandidateProfile.Source.CANDIDATE_PORTAL,
            },
        )
        matched2, missing2, pct2 = compute_skill_overlap(job3.required_skills, cp2.technical_skills)
        app2, app2_created = JobApplication.objects.get_or_create(
            job=job3,
            candidate_profile=cp2,
            defaults={
                "organization": org2,
                "status": JobApplication.Status.UNDER_REVIEW,
                "matched_skills": matched2,
                "missing_required_skills": missing2,
                "skill_match_percent": pct2,
            },
        )
        if app2_created:
            record_timeline_event(
                organization=org2,
                candidate_profile=cp2,
                application=app2,
                event_type=CandidateTimelineEvent.EventType.CANDIDATE_APPLIED,
                event_title=f"Applied for {job3.title}",
                new_status=JobApplication.Status.APPLIED,
                responsible_user=cand2,
                is_candidate_visible=True,
            )
            record_timeline_event(
                organization=org2,
                candidate_profile=cp2,
                application=app2,
                event_type=CandidateTimelineEvent.EventType.APPLICATION_REVIEWED,
                event_title=f"Application under review for {job3.title}",
                previous_status=JobApplication.Status.APPLIED,
                new_status=JobApplication.Status.UNDER_REVIEW,
                responsible_user=vh_hr,
                is_candidate_visible=True,
            )

        # Phase 8 Demo Records: Talent Pool, Senior-HR Approved Decision, Offer PDF, Onboarding
        if not TalentPoolEntry.objects.filter(
            organization=org1,
            candidate_profile=cp1,
            status=TalentPoolEntry.Status.ACTIVE,
        ).exists():
            TalentPoolEntry.objects.create(
                organization=org1,
                candidate_profile=cp1,
                source_application=app1,
                skills_tags=["Python", "Django", "MongoDB", "Docker"],
                reason="Strong backend architecture fit; keep engaged for platform openings.",
                internal_notes="Verified open-source tooling interest.",
                added_by=ns_hr,
            )
            record_timeline_event(
                organization=org1,
                candidate_profile=cp1,
                application=app1,
                event_type=CandidateTimelineEvent.EventType.TALENT_POOL_ADDED,
                event_title="Saved to Northstar Talent Pool",
                responsible_user=ns_hr,
                is_candidate_visible=False,
            )

        cand3, _ = ensure_user("elena.vance@candidate.demo", "Elena Vance", phone="555-0196")
        CandidatePersonalProfile.objects.get_or_create(
            user=cand3,
            defaults={
                "location": "Denver, CO",
                "professional_summary": "Reliability engineer experienced with Python, Linux, CI/CD, and observability.",
                "technical_skills": ["Python", "Linux", "Docker", "CI/CD", "MongoDB"],
                "education": ["B.S. Computer Engineering (2020)"],
                "experience": ["Site Reliability Engineer at Summit Cloud (2021-2025)"],
                "projects": ["Automated incident runbook CLI"],
            },
        )
        cp3, _ = CandidateProfile.objects.get_or_create(
            organization=org1,
            email=cand3.email,
            defaults={
                "user": cand3,
                "full_name": cand3.full_name,
                "phone": cand3.phone,
                "location": "Denver, CO",
                "technical_skills": ["Python", "Linux", "Docker", "CI/CD", "MongoDB"],
                "experience": ["Site Reliability Engineer at Summit Cloud (2021-2025)"],
                "education": ["B.S. Computer Engineering (2020)"],
                "source": CandidateProfile.Source.CANDIDATE_PORTAL,
            },
        )
        matched3, missing3, pct3 = compute_skill_overlap(job2.required_skills, cp3.technical_skills)
        app3, app3_created = JobApplication.objects.get_or_create(
            job=job2,
            candidate_profile=cp3,
            defaults={
                "organization": org1,
                "status": JobApplication.Status.SHORTLISTED,
                "is_shortlisted": True,
                "matched_skills": matched3,
                "missing_required_skills": missing3,
                "skill_match_percent": pct3,
            },
        )
        if app3_created:
            record_timeline_event(
                organization=org1,
                candidate_profile=cp3,
                application=app3,
                event_type=CandidateTimelineEvent.EventType.CANDIDATE_APPLIED,
                event_title=f"Applied for {job2.title}",
                new_status=JobApplication.Status.APPLIED,
                responsible_user=cand3,
                is_candidate_visible=True,
            )

        if not HiringDecision.objects.filter(application=app3).exists():
            save_hiring_decision(
                application=app3,
                actor=ns_senior,
                actor_role=OrganizationMembership.Role.SENIOR_HR,
                decision=HiringDecision.Decision.SELECTED,
                decision_reason="Demonstrated production reliability ownership across Python automation and Linux systems.",
                action="approve",
            )
            app3.refresh_from_db()
        elif app3.status == JobApplication.Status.SHORTLISTED:
            app3.status = JobApplication.Status.SELECTED
            app3.save(update_fields=["status", "updated_at"])

        if not OfferLetter.objects.filter(application=app3).exists():
            today = timezone.localdate()
            demo_offer = save_offer_draft(
                application=app3,
                actor=ns_hr,
                actor_role=OrganizationMembership.Role.HR,
                job_title=job2.title,
                department=job2.department,
                employment_type=job2.employment_type,
                work_location=job2.location,
                compensation_amount=132000.0,
                currency="USD",
                compensation_period=OfferLetter.CompensationPeriod.ANNUAL,
                compensation_notes="Includes annual performance bonus target.",
                joining_date=today + timedelta(days=21),
                expiry_date=today + timedelta(days=10),
                reporting_manager="Maya Lin (VP Engineering)",
                terms_and_conditions="Standard full-time fictional demonstration employment terms for HireLens AI.",
            )
            demo_offer = approve_offer(
                offer=demo_offer,
                actor=ns_senior,
                actor_role=OrganizationMembership.Role.SENIOR_HR,
            )
            demo_offer = issue_offer(
                offer=demo_offer,
                actor=ns_senior,
                actor_role=OrganizationMembership.Role.SENIOR_HR,
            )
            demo_offer = respond_to_offer(
                offer=demo_offer,
                candidate_user=cand3,
                response_choice="accept",
            )
            if not OnboardingRecord.objects.filter(application=app3).exists():
                initiate_onboarding(
                    offer=demo_offer,
                    actor=ns_hr,
                    actor_role=OrganizationMembership.Role.HR,
                    instructions="Upload fictional sample documents and complete checklist items prior to your start date.",
                )

        self.stdout.write(self.style.SUCCESS("Demo data seeded safely."))
        self.stdout.write(f"Organizations: {org1.name}, {org2.name}")
        self.stdout.write(
            "Demo accounts: senior.hr@northstar.demo, hr@northstar.demo, "
            "interviewer@northstar.demo, senior.hr@verdant.demo, hr@verdant.demo, "
            "interviewer@verdant.demo, alex.rivera@candidate.demo, jordan.kim@candidate.demo, "
            "elena.vance@candidate.demo"
        )
        if not supplied_password:
            self.stdout.write(f"Generated demo password for newly created users: {demo_password}")
