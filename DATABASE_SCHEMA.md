# HireLens AI — MongoDB Database Schema

## 1. Backend & Modeling Conventions

- **Engine:** `django_mongodb_backend` (`6.1.0`) on `Django 6.1.4` and `pymongo 4.20.2`.
- **Primary Keys:** Every collection uses MongoDB native 12-byte BSON `ObjectId` via `django_mongodb_backend.fields.ObjectIdAutoField`.
- **Embedded vs. Referenced Documents:**
  - **Referenced collections** (`ForeignKey`) are used for independent lifecycle entities, cross-module queries, audit logs, and tenant-scoped records (`Organization`, `Application`, `Interview`, `InterviewEvaluation`, `CandidateTimelineEvent`).
  - **Embedded documents** (`EmbeddedModel`, `EmbeddedModelField`, `EmbeddedModelArrayField`) and `ArrayField` are used for bounded, cohesive sub-structures owned strictly by a parent document (e.g., `ParsedResumeData`, `InterviewQuestionItem`, `SkillMatchDetail`, `ChecklistTask`).
- **Tenant Isolation Key:** Every organization-owned collection stores `organization` (`ObjectId` foreign key to `organizations`) indexed as the leading key in compound indexes.

---

## 2. Entity Relationship Overview

```mermaid
erDiagram
    ORGANIZATION ||--o{ ORGANIZATION_MEMBERSHIP : "has members"
    USER ||--o{ ORGANIZATION_MEMBERSHIP : "belongs to"
    ORGANIZATION ||--o{ INVITATION : "sends"
    ORGANIZATION ||--o{ JOB_POSTING : "publishes"
    ORGANIZATION ||--o{ CANDIDATE_PROFILE : "tracks"
    JOB_POSTING ||--o{ APPLICATION : "receives"
    CANDIDATE_PROFILE ||--o{ APPLICATION : "submits"
    APPLICATION ||--o{ RESUME_DOCUMENT : "versions"
    APPLICATION ||--o{ GITHUB_ANALYSIS : "verifies"
    JOB_POSTING ||--o{ INTERVIEW_ROUND : "defines"
    APPLICATION ||--o{ INTERVIEW : "schedules"
    INTERVIEW ||--o{ INTERVIEW_EVALUATION : "collects"
    APPLICATION ||--o| HIRING_DECISION_THREAD : "resolves"
    APPLICATION ||--o{ OFFER : "issues"
    OFFER ||--o| ONBOARDING_CHECKLIST : "starts"
    CANDIDATE_PROFILE ||--o{ CANDIDATE_TIMELINE_EVENT : "records history"
```

---

## 3. Collections & Fields

### App: `accounts`

#### 1. `accounts_user` (Collection: `accounts_user`)
Extends `AbstractBaseUser` and `PermissionsMixin` with `ObjectIdAutoField` and email-based authentication (`USERNAME_FIELD = "email"`).
- `id` (`ObjectIdAutoField`, PK)
- `email` (`EmailField`, unique, normalized lowercase)
- `full_name` (`CharField`, max 150)
- `password` (`CharField`)
- `phone` (`CharField`, optional)
- `timezone` (`CharField`, default `"UTC"`)
- `platform_role` (`CharField`: `super_admin` | `standard`, default `standard`)
- `is_active`, `is_staff`, `is_superuser` (`BooleanField`)
- `created_at`, `updated_at`, `last_login` (`DateTimeField`)

#### 2. `accounts_organization` (Collection: `accounts_organization`)
- `id` (`ObjectIdAutoField`, PK)
- `name` (`CharField`, max 150)
- `slug` (`SlugField`, unique, indexed)
- `company_email` (`EmailField`)
- `website` (`URLField`, optional)
- `industry` (`CharField`, optional)
- `description` (`TextField`, optional)
- `logo` (`ImageField`, optional, `upload_to="org_logos/"`)
- `is_active` (`BooleanField`, default `True`)
- `created_by` (`ForeignKey(User)`)
- `created_at`, `updated_at` (`DateTimeField`)
- **Indexes:** `(is_active, name)`

#### 3. `accounts_organizationmembership` (Collection: `accounts_organizationmembership`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`)
- `user` (`ForeignKey(User)`)
- `role` (`CharField`: `senior_hr` | `hr` | `interviewer`)
- `title` (`CharField`, optional, e.g., `"Senior Backend Engineer"`)
- `is_active` (`BooleanField`, default `True`)
- `joined_at` (`DateTimeField`)
- **Indexes:** Unique constraint `(organization, user)`, `(organization, role, is_active)`, `(user, is_active)`

#### 4. `accounts_invitation` (Collection: `accounts_invitation`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`)
- `email` (`EmailField`)
- `role` (`CharField`: `senior_hr` | `hr` | `interviewer`)
- `token` (`CharField`, unique, indexed)
- `invited_by` (`ForeignKey(User)`)
- `status` (`CharField`: `pending` | `accepted` | `revoked` | `expired`)
- `expires_at` (`DateTimeField`)
- `accepted_by` (`ForeignKey(User)`, null=True)
- `accepted_at` (`DateTimeField`, null=True)
- `created_at` (`DateTimeField`)
- **Indexes:** `(organization, status, created_at)`, `(email, status)`

#### 5. `accounts_loginattempt` (Collection: `accounts_loginattempt`)
- `id` (`ObjectIdAutoField`, PK)
- `identifier` (`CharField`, unique — normalized `email|ip`)
- `failed_count` (`PositiveSmallIntegerField`)
- `window_started_at` (`DateTimeField`)
- `locked_until` (`DateTimeField`, null=True)
- `updated_at` (`DateTimeField`)

---

### App: `recruitment`

#### 6. `recruitment_job` (Collection: `recruitment_job`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `title` (`CharField`, max 180)
- `department` (`CharField`, max 100)
- `employment_type` (`CharField`: `full_time` | `part_time` | `contract` | `internship`)
- `work_mode` (`CharField`: `remote` | `hybrid` | `onsite`)
- `location` (`CharField`, max 120)
- `description`, `responsibilities` (`TextField`)
- `required_skills`, `preferred_skills` (`ArrayField(CharField)`)
- `min_experience_years`, `vacancies` (`PositiveSmallIntegerField`)
- `education_requirements` (`CharField`, optional)
- `salary_range` (`CharField`, optional)
- `application_deadline` (`DateField`, null=True)
- `status` (`CharField`: `draft` | `published` | `closed`)
- `created_by` (`ForeignKey(User)`)
- `published_at`, `closed_at`, `created_at`, `updated_at` (`DateTimeField`)
- **Indexes:** `(organization, status, created_at)`, `(status, published_at)`

#### 7. `recruitment_candidatepersonalprofile` (Collection: `recruitment_candidatepersonalprofile`)
Self-managed personal profile for registered candidate users; snapshotted into org-scoped `CandidateProfile` on application without sharing across organizations.
- `id` (`ObjectIdAutoField`, PK)
- `user` (`OneToOneField(User)`)
- `location`, `professional_summary`, `education`, `experience`, `technical_skills`, `projects`, `github_url`, `linkedin_url`, `portfolio_url`
- `created_at`, `updated_at` (`DateTimeField`)

#### 8. `recruitment_candidateprofile` (Collection: `recruitment_candidateprofile`)
Organization-scoped candidate master record so reapplications link to one continuous history within that organization without cross-tenant leakage.
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `user` (`ForeignKey(User)`, null=True — linked when candidate applies via portal; null for HR resume imports)
- `full_name` (`CharField`, max 150)
- `email` (`EmailField`, blank=True)
- `phone`, `location`, `professional_summary`
- `education`, `experience`, `projects` (`JSONField`)
- `technical_skills` (`ArrayField(CharField)`)
- `github_url`, `linkedin_url`, `portfolio_url` (`URLField`, blank=True)
- `source` (`CharField`: `candidate_portal` | `hr_import` | `hr_manual`)
- `needs_manual_confirmation` (`BooleanField`, default `False`)
- `fields_requiring_confirmation` (`ArrayField(CharField)`)
- `created_at`, `updated_at` (`DateTimeField`)
- **Indexes:** `(organization, email)`, `(organization, updated_at)`, `(organization, user)`

#### 9. `recruitment_resumedocument` (Collection: `recruitment_resumedocument`)
Stored in protected non-public storage (`PROTECTED_UPLOADS_ROOT`), outside `MEDIA_ROOT`/`MEDIA_URL`.
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, null=True — set for org-owned resumes, null for candidate personal resumes)
- `candidate_profile` (`ForeignKey(CandidateProfile)`, null=True)
- `personal_profile` (`ForeignKey(CandidatePersonalProfile)`, null=True)
- `uploaded_by` (`ForeignKey(User)`, null=True)
- `version_number` (`PositiveIntegerField`, default `1`)
- `is_current` (`BooleanField`, default `True`)
- `file` (`FileField` with `get_protected_storage` and UUID upload path)
- `original_filename` (`CharField`), `file_type` (`pdf` | `docx`), `file_size_bytes` (`PositiveIntegerField`), `file_hash` (`CharField` SHA-256)
- `extracted_text` (`TextField`), `parsed_data` (`JSONField`), `fields_requiring_confirmation` (`ArrayField(CharField)`)
- `processing_status` (`processed` | `needs_review` | `failed`), `processing_error` (`TextField`)
- `created_at` (`DateTimeField`)
- **Indexes:** `(organization, candidate_profile, version_number)`, `(organization, file_hash)`, `(personal_profile, version_number)`

#### 10. `recruitment_jobapplication` (Collection: `recruitment_jobapplication`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `job` (`ForeignKey(Job)`)
- `candidate_profile` (`ForeignKey(CandidateProfile)`)
- `resume_document` (`ForeignKey(ResumeDocument)`, null=True)
- `status` (`CharField`: `applied` | `under_review` | `shortlisted` | `interview_scheduled` | `interview_completed` | `decision_pending` | `selected` | `rejected` | `offered` | `hired` | `withdrawn`)
- `cover_note` (`TextField`, blank=True)
- `matched_skills`, `missing_required_skills` (`ArrayField(CharField)`), `skill_match_percent` (`FloatField`)
- `is_shortlisted` (`BooleanField`, default `False`)
- `applied_at`, `updated_at` (`DateTimeField`)
- **Indexes & Constraints:** Unique constraint `(job, candidate_profile)`, `(organization, status, applied_at)`, `(organization, job, status)`, `(organization, candidate_profile, applied_at)`

#### 11. `recruitment_internalnote` (Collection: `recruitment_internalnote`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `candidate_profile` (`ForeignKey(CandidateProfile)`)
- `application` (`ForeignKey(JobApplication)`, null=True)
- `author` (`ForeignKey(User)`, null=True), `author_name` (`CharField`)
- `content` (`TextField`)
- `created_at` (`DateTimeField`)
- **Indexes:** `(organization, candidate_profile, created_at)`

#### 12. `recruitment_candidatetimelineevent` (Collection: `recruitment_candidatetimelineevent`)
Append-only immutable audit history for candidate search and compliance.
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `candidate_profile` (`ForeignKey(CandidateProfile)`, indexed)
- `application` (`ForeignKey(JobApplication)`, null=True)
- `event_type` (`CharField`, max 64 — Phases 3–8 recruitment, interview, decision, feedback, appeal, talent pool, offer, and onboarding events)
- `event_title` (`CharField`, max 200)
- `event_description` (`TextField`)
- `details` (`JSONField`, default=dict)
- `previous_status`, `new_status` (`CharField`, max 32)
- `responsible_user` (`ForeignKey(User)`, null=True), `responsible_user_name` (`CharField`)
- `is_candidate_visible` (`BooleanField`, default `False`)
- `created_at` (`DateTimeField`, indexed)
- **Indexes:** `(organization, candidate_profile, created_at)`, `(organization, event_type, created_at)`, `(application, is_candidate_visible, created_at)`

#### 13. `recruitment_talentpoolentry` (Collection: `recruitment_talentpoolentry`)
Organization-scoped talent pool entry for future job openings (manual HR/Senior HR action only).
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `candidate_profile` (`ForeignKey(CandidateProfile)`)
- `source_application` (`ForeignKey(JobApplication)`, null=True)
- `skills_tags` (`ArrayField(CharField)`)
- `reason` (`TextField`, mandatory)
- `internal_notes` (`TextField`, blank=True)
- `status` (`CharField`: `active` | `archived`)
- `added_by` (`ForeignKey(User)`, null=True)
- `archived_by` (`ForeignKey(User)`, null=True)
- `archived_at` (`DateTimeField`, null=True)
- `created_at`, `updated_at` (`DateTimeField`)
- **Indexes:** `(organization, status, updated_at)`, `(organization, candidate_profile, status)` (duplicate active entry prevented)

---

### App: `github_analyzer`

#### 13. `github_analyzer_githubanalysis` (Collection: `github_analyzer_githubanalysis`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, null=True — set for org-scoped HR analyses, null for candidate self-analysis)
- `candidate_profile` (`ForeignKey(CandidateProfile)`, null=True)
- `personal_profile` (`ForeignKey(CandidatePersonalProfile)`, null=True)
- `triggered_by` (`ForeignKey(User)`, null=True)
- `github_username` (`CharField`, max 100, blank=True)
- `normalized_profile_url` (`URLField`, blank=True)
- `availability_status` (`CharField`: `analyzed` | `no_username` | `not_found` | `no_public_repos` | `rate_limited` | `error`)
- `status_message` (`TextField`, blank=True)
- `neutral_notice` (`CharField` — explicit disclaimer that missing GitHub evidence does not imply dishonesty)
- `profile_summary` (`JSONField` — username, url, display_name, avatar_url, bio, public_repos_count, account_created_at)
- `repositories` (`JSONField` — up to 10 analyzed public repos with fork/archived flags, 90-day commit counts, README/test/manifest indicators)
- `languages_distribution` (`JSONField` — language bytes and percentage)
- `detected_technologies` (`JSONField` — distinguishing `Source code`, `Dependency manifest`, and `README mention` evidence)
- `code_quality_summary` (`JSONField` — Python AST/Radon metrics separated from non-Python structural metrics; measured test coverage marked `Not measured`)
- `skill_verification` (`JSONField` — per-skill status `Repository evidence found` | `Partial evidence` | `Not verified` | `Analysis unavailable`)
- `skill_coverage` (`JSONField` — numerator, denominator, percentage, `display_value`, explanation)
- `coverage_limitations` (`JSONField` — enforced limits & partial-rate-limit flag)
- `created_at` (`DateTimeField`)
- **Indexes:** `(organization, candidate_profile, created_at)`, `(personal_profile, created_at)`, `(github_username, created_at)`

---

### App: `interviews`

#### 14. `interviews_interviewtemplate` (Collection: `interviews_interviewtemplate`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `name` (`CharField`, max 150)
- `round_type` (`CharField`: `screening` | `technical` | `project_review` | `coding_discussion` | `behavioral` | `panel_final`)
- `description` (`TextField`, blank=True)
- `evaluation_criteria` (`ArrayField(CharField)`)
- `questions` (`JSONField`, ordered list of dicts: `id`, `order`, `category`, `difficulty`, `prompt`, `expected_points`)
- `created_by` (`ForeignKey(User)`)
- `created_at`, `updated_at` (`DateTimeField`)
- **Indexes:** `(organization, round_type, created_at)`

#### 15. `interviews_interviewround` (Collection: `interviews_interviewround`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `job` (`ForeignKey(Job)`)
- `round_number` (`PositiveSmallIntegerField`, default `1`)
- `name` (`CharField`, max 120)
- `default_duration_minutes` (`PositiveSmallIntegerField`, default `45`)
- `template` (`ForeignKey(InterviewTemplate)`, null=True)
- `created_at` (`DateTimeField`)
- **Indexes:** `(organization, job, round_number)`

#### 16. `interviews_interview` (Collection: `interviews_interview`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `application` (`ForeignKey(JobApplication)`)
- `candidate_profile` (`ForeignKey(CandidateProfile)`)
- `interview_round` (`ForeignKey(InterviewRound)`, null=True)
- `round_number` (`PositiveSmallIntegerField`, default `1`)
- `title` (`CharField`, max 180)
- `round_name` (`CharField`, max 120)
- `template` (`ForeignKey(InterviewTemplate)`, null=True)
- `question_snapshot` (`JSONField` — immutable snapshot copied at schedule time)
- `evaluation_criteria_snapshot` (`ArrayField(CharField)`)
- `scheduled_start`, `scheduled_end` (`DateTimeField`)
- `duration_minutes` (`PositiveSmallIntegerField`, default `45`)
- `timezone_name` (`CharField`, max 64, default `"UTC"`)
- `instructions` (`TextField`, blank=True)
- `meeting_provider` (`CharField`: `none` | `daily` | `manual_https`)
- `meeting_room_name` (`CharField`, optional)
- `meeting_room_url` (`URLField`, optional)
- `meeting_is_private` (`BooleanField`, default `False`)
- `meeting_expires_at` (`DateTimeField`, null=True)
- `status` (`CharField`: `scheduled` | `in_progress` | `completed` | `cancelled` | `rescheduled` | `no_show`)
- `status_reason` (`TextField`, blank=True — reschedule/cancellation/no-show reason)
- `calendar_sequence` (`PositiveIntegerField`, default `0`)
- `created_by` (`ForeignKey(User)`)
- `created_at`, `updated_at` (`DateTimeField`)
- **Indexes:** `(organization, scheduled_start, status)`, `(organization, application, round_number)`, `(candidate_profile, scheduled_start)`

#### 17. `interviews_interviewassignment` (Collection: `interviews_interviewassignment`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `interview` (`ForeignKey(Interview)`)
- `interviewer` (`ForeignKey(User)`)
- `assigned_by` (`ForeignKey(User)`, null=True)
- `is_lead` (`BooleanField`, default `False`)
- `assigned_at` (`DateTimeField`)
- **Constraints / Indexes:** Unique `(interview, interviewer)`, index `(organization, interviewer, assigned_at)`

#### 18. `interviews_interviewnote` (Collection: `interviews_interviewnote`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`)
- `interview` (`ForeignKey(Interview)`)
- `interviewer` (`ForeignKey(User)`)
- `question_responses` (`JSONField` — list of `{question_id, prompt, category, difficulty, expected_points, asked, candidate_answer}`)
- `observations` (`TextField`, blank=True)
- `is_draft` (`BooleanField`, default `True`)
- `updated_at` (`DateTimeField`)
- **Constraints:** Unique `(interview, interviewer)`

#### 19. `interviews_interviewevaluation` (Collection: `interviews_interviewevaluation`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `interview` (`ForeignKey(Interview)`)
- `interviewer` (`ForeignKey(User)`)
- `technical_understanding_score`, `problem_solving_score`, `communication_score` (`PositiveSmallIntegerField`, null=True)
- `custom_criteria_scores` (`JSONField`, default=dict)
- `strengths` (`TextField`, blank=True)
- `areas_for_improvement` (`TextField`, blank=True)
- `assessment_evidence` (`TextField`, blank=True)
- `recommendation` (`CharField`: `select` | `reject` | `hold`, blank=True for drafts)
- `recommendation_reason` (`TextField`, blank=True — **mandatory, validated non-empty on submit**)
- `additional_comments` (`TextField`, blank=True)
- `is_draft` (`BooleanField`, default `False`)
- `revision_history` (`JSONField`, default=list)
- `submitted_at` (`DateTimeField`, null=True), `updated_at` (`DateTimeField`)
- **Constraints / Indexes:** Unique `(interview, interviewer)`, `(organization, interview)`, `(organization, recommendation)`

#### 20. `interviews_clarificationthread` (Collection: `interviews_clarificationthread`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `application` (`ForeignKey(JobApplication)`)
- `interview` (`ForeignKey(Interview)`, null=True)
- `evaluation` (`ForeignKey(InterviewEvaluation)`, null=True)
- `requested_by`, `target_interviewer`, `resolved_by` (`ForeignKey(User)`, null=True)
- `question` (`TextField`)
- `replies` (`JSONField`, chronological `{author_id, author_name, author_role, body, created_at}`)
- `status` (`CharField`: `open` | `answered` | `resolved`)
- `resolved_at`, `created_at`, `updated_at` (`DateTimeField`)
- **Indexes:** `(organization, application, status)`, `(organization, target_interviewer, status)`

#### 21. `interviews_candidatefeedback` (Collection: `interviews_candidatefeedback`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `application` (`OneToOneField(JobApplication)` — prevents duplicate feedback publication)
- `interview` (`ForeignKey(Interview)`, null=True)
- `source_artifact` (`ForeignKey(AIArtifact)`, null=True)
- `source_type` (`CharField`: `ai_assisted` | `manual`)
- `workflow_status` (`CharField`: `draft` | `interviewer_reviewed` | `hr_reviewed` | `returned_for_correction` | `approved` | `published`)
- `outcome_label`, `interview_round_label`, `strengths`, `areas_for_improvement`, `assessment_gaps`, `outcome_explanation`, `actionable_suggestions`, `return_reason`
- `version_number`, `approved_version_number`, `approved_content_hash` (SHA-256 integrity gate), `is_published` (`BooleanField`, default `False`)
- `original_ai_snapshot`, `revision_history` (`JSONField`)
- `interviewer_reviewed_by`/`at`, `hr_reviewed_by`/`at`, `approved_by`/`at`, `published_by`/`at`, `created_at`, `updated_at`
- **Indexes:** `(organization, workflow_status, updated_at)`, `(organization, is_published)`

#### 22. `interviews_hiringdecision` (Collection: `interviews_hiringdecision`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `candidate_profile` (`ForeignKey(CandidateProfile)`)
- `application` (`OneToOneField(JobApplication)` — prevents duplicate final decisions)
- `relevant_interview_ids`, `panel_recommendations_snapshot`, `revision_history` (`JSONField`)
- `decision` (`CharField`: `selected` | `rejected` | `on_hold`)
- `decision_reason` (`TextField` — **mandatory, validated non-empty**)
- `overrides_panel` (`BooleanField`, default `False`)
- `status` (`CharField`: `proposed` | `approved`)
- `proposed_by`/`at`, `approved_by`/`at`, `associated_feedback` (`OneToOneField(CandidateFeedback)`, null=True)
- `created_at`, `updated_at` (`DateTimeField`)
- **Indexes:** `(organization, status, updated_at)`, `(organization, decision, approved_at)`

#### 23. `interviews_candidateappeal` (Collection: `interviews_candidateappeal`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `candidate_profile` (`ForeignKey(CandidateProfile)`)
- `application` (`ForeignKey(JobApplication)`)
- `hiring_decision` (`ForeignKey(HiringDecision)`, null=True)
- `appeal_reason`, `hr_response`, `resolution_outcome` (`upheld|revised`), `revised_decision`
- `status` (`CharField`: `pending` | `under_review` | `resolved`)
- `submitted_at`, `reviewed_by`, `reviewed_at`
- **Indexes:** `(organization, application, status)`, `(organization, status, submitted_at)`

---

### App: `ai_assistant`

#### 20. `ai_assistant_aiartifact` (Collection: `ai_assistant_aiartifact`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, null=True, indexed)
- `candidate_profile` (`ForeignKey(CandidateProfile)`, null=True)
- `personal_profile` (`ForeignKey(CandidatePersonalProfile)`, null=True)
- `resume_document` (`ForeignKey(ResumeDocument)`, null=True)
- `application` (`ForeignKey(JobApplication)`, null=True)
- `interview` (`ForeignKey(Interview)`, null=True)
- `job` (`ForeignKey(Job)`, null=True)
- `output_type` (`CharField`: `resume_analysis` | `candidate_overview` | `question_suggestions` | `followup_suggestions` | `interview_summary` | `feedback_draft` | `resume_search` | `recruitment_assistant`)
- `generation_status` (`CharField`: `generated` | `fallback` | `failed`)
- `review_status` (`CharField`: `draft` | `human_edited` | `approved`)
- `model_identifier` (`CharField`, max 80)
- `input_fingerprint` (`CharField`, max 64, indexed)
- `structured_output` (`JSONField`, default=dict)
- `human_edited_output` (`JSONField`, default=dict)
- `source_references` (`JSONField`, default=dict)
- `revision_history` (`JSONField`, default=list)
- `error_message` (`TextField`, blank=True)
- `requested_by`, `reviewed_by` (`ForeignKey(User)`, null=True)
- `reviewed_at` (`DateTimeField`, null=True)
- `generated_at`, `updated_at` (`DateTimeField`)
- **Indexes:** `(organization, output_type, generated_at)`, `(organization, candidate_profile, output_type, generated_at)`, `(organization, interview, output_type, generated_at)`

#### 21. `ai_assistant_assistantchatmessage` (Collection: `ai_assistant_assistantchatmessage`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `user` (`ForeignKey(User)`)
- `role` (`CharField`: `user` | `assistant`)
- `content` (`TextField`)
- `structured_payload` (`JSONField`, default=dict)
- `model_identifier` (`CharField`, max 80)
- `generation_status` (`CharField`: `generated` | `fallback` | `failed`)
- `created_at` (`DateTimeField`)
- **Indexes:** `(organization, user, created_at)`

---

### App: `onboarding`

#### 22. `onboarding_offerletter` (Collection: `onboarding_offerletter`)
- `id` (`ObjectIdAutoField`, PK)
- `reference_number` (`CharField`, unique, `OFR-YYYYMMDD-...`)
- `organization` (`ForeignKey(Organization)`, indexed)
- `candidate_profile` (`ForeignKey(CandidateProfile)`)
- `application` (`ForeignKey(JobApplication)`)
- `hiring_decision` (`ForeignKey(HiringDecision)`, null=True — must be Senior-HR-approved `Selected`)
- `version_number` (`PositiveIntegerField`, default `1`)
- `job_title`, `department`, `employment_type`, `work_location`, `reporting_manager`, `terms_and_conditions`
- `compensation_amount` (`FloatField`), `currency` (`USD|INR|EUR|GBP`), `compensation_period` (`annual|monthly|hourly`), `compensation_notes`
- `joining_date`, `expiry_date` (`DateField`)
- `status` (`CharField`: `draft` | `approved` | `issued` | `accepted` | `declined` | `expired` | `withdrawn`)
- `is_active` (`BooleanField`, default `True` — prevents duplicate active offers per application)
- `prepared_by`, `approved_by`, `issued_by` (`ForeignKey(User)`, null=True), `approved_at`, `issued_at`, `accepted_at`, `declined_at`
- `decline_reason`, `withdrawal_reason`, `approved_content_hash` (SHA-256), `immutable_snapshot` (`JSONField`), `revision_history` (`JSONField`)
- `pdf_file` (`FileField` in `PROTECTED_UPLOADS_ROOT`, ReportLab-generated from frozen `immutable_snapshot`)
- `created_at`, `updated_at` (`DateTimeField`)
- **Indexes:** `(organization, status, updated_at)`, `(organization, application, is_active)`, `(candidate_profile, status, created_at)`

#### 23. `onboarding_onboardingrecord` (Collection: `onboarding_onboardingrecord`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `candidate_profile` (`ForeignKey(CandidateProfile)`)
- `application` (`OneToOneField(JobApplication)`)
- `offer_letter` (`OneToOneField(OfferLetter)`)
- `joining_date` (`DateField`), `instructions` (`TextField`)
- `status` (`CharField`: `initiated` | `in_progress` | `joining_confirmed` | `completed`)
- `checklist_items` (`JSONField` — ordered items `{id, title, description, actor_type, is_completed, completed_by_name, completed_at}`)
- `initiated_by`, `joining_confirmed_by`, `completed_by` (`ForeignKey(User)`, null=True), `joining_confirmed_at`, `completed_at`, `created_at`, `updated_at`
- **Indexes:** `(organization, status, joining_date)`, `(candidate_profile, created_at)`

#### 24. `onboarding_joiningdocument` (Collection: `onboarding_joiningdocument`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `onboarding` (`ForeignKey(OnboardingRecord)`, `related_name="documents"`)
- `candidate_profile` (`ForeignKey(CandidateProfile)`)
- `title` (`CharField`, max 150), `category` (`educational` | `identity_demo` | `experience_letter` | `signed_acknowledgement` | `other`)
- `file` (`FileField` in `PROTECTED_UPLOADS_ROOT`), `original_filename`, `file_size_bytes`, `file_hash` (SHA-256)
- `uploaded_by`, `uploaded_at`, `review_status` (`pending` | `submitted` | `verified` | `correction_requested`), `hr_review_comment`, `reviewed_by`, `reviewed_at`
- `version_number` (`PositiveIntegerField`), `version_history` (`JSONField`), `created_at`, `updated_at`
- **Indexes:** `(organization, onboarding, review_status)`, `(candidate_profile, created_at)`

---

### App: `core`

#### 25. `core_notification` (Collection: `core_notification`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, null=True)
- `recipient` (`ForeignKey(User)`, indexed)
- `category` (`CharField`: `interview_scheduled` | `interviewer_assigned` | `interview_rescheduled` | `interview_cancelled` | `evaluation_pending` | `evaluation_submitted` | `clarification_requested` | `clarification_answered` | `feedback_ready_for_review` | `feedback_returned` | `decision_proposed` | `decision_approved` | `feedback_published` | `appeal_submitted` | `appeal_resolved` | `offer_approved` | `offer_issued` | `offer_responded` | `onboarding_updated` | `joining_document_reviewed` | `joining_confirmed` | `general`)
- `title` (`CharField`, max 180)
- `message` (`TextField`)
- `action_url` (`CharField`, max 300, optional)
- `is_read` (`BooleanField`, default `False`)
- `created_at` (`DateTimeField`, indexed)
- **Indexes:** `(recipient, is_read, created_at)`
