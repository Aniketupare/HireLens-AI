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

#### 5. `recruitment_jobposting` (Collection: `recruitment_jobposting`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `title` (`CharField`, max 180)
- `department` (`CharField`, max 100)
- `location` (`CharField`, max 120)
- `employment_type` (`CharField`: `full_time` | `part_time` | `contract` | `internship`)
- `work_mode` (`CharField`: `remote` | `hybrid` | `onsite`)
- `description` (`TextField`)
- `required_skills` (`ArrayField(CharField)`)
- `preferred_skills` (`ArrayField(CharField)`)
- `min_experience_years` (`PositiveSmallIntegerField`, default `0`)
- `salary_range` (`CharField`, optional)
- `interview_rounds_plan` (`EmbeddedModelArrayField(RoundPlanItem)` — round number, name, duration_minutes, template_id)
- `status` (`CharField`: `draft` | `published` | `paused` | `closed`)
- `created_by` (`ForeignKey(User)`)
- `published_at`, `closed_at`, `created_at`, `updated_at` (`DateTimeField`)
- **Indexes:** `(organization, status, created_at)`, `(status, published_at)`

#### 6. `recruitment_candidateprofile` (Collection: `recruitment_candidateprofile`)
Organization-scoped candidate master record so reapplications link to one continuous history without cross-tenant leakage.
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `user` (`ForeignKey(User)`, null=True — linked when candidate has an account)
- `full_name` (`CharField`, max 150)
- `email` (`EmailField`)
- `phone` (`CharField`, optional)
- `github_username` (`CharField`, optional)
- `linkedin_url` (`URLField`, optional)
- `portfolio_url` (`URLField`, optional)
- `extracted_skills` (`ArrayField(CharField)`)
- `in_talent_pool` (`BooleanField`, default `False`)
- `talent_pool_tags` (`ArrayField(CharField)`)
- `talent_pool_notes` (`TextField`, optional)
- `created_at`, `updated_at` (`DateTimeField`)
- **Indexes:** Unique compound `(organization, email)`, `(organization, in_talent_pool)`

#### 7. `recruitment_application` (Collection: `recruitment_application`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `job` (`ForeignKey(JobPosting)`)
- `candidate_profile` (`ForeignKey(CandidateProfile)`)
- `status` (`CharField`: `applied` | `screening` | `shortlisted` | `interviewing` | `pending_decision` | `offer_extended` | `offer_accepted` | `offer_declined` | `onboarding` | `hired` | `rejected` | `withdrawn`)
- `current_round` (`PositiveSmallIntegerField`, default `0`)
- `skill_match_score` (`FloatField`, null=True — deterministic overlap + weighted match %)
- `skill_match_breakdown` (`EmbeddedModelField(SkillMatchSummary)` — matched_required, missing_required, matched_preferred, explanation)
- `ai_overview` (`TextField`, optional)
- `ai_skill_gap_summary` (`TextField`, optional)
- `is_shortlisted` (`BooleanField`, default `False`)
- `source` (`CharField`: `candidate_portal` | `hr_bulk_upload` | `hr_manual`)
- `decision_reason` (`TextField`, optional — mandatory when rejected/selected)
- `decided_by` (`ForeignKey(User)`, null=True)
- `applied_at`, `updated_at` (`DateTimeField`)
- **Indexes:** `(organization, job, status)`, `(organization, candidate_profile, applied_at)`, `(organization, is_shortlisted)`

#### 8. `recruitment_resumedocument` (Collection: `recruitment_resumedocument`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `candidate_profile` (`ForeignKey(CandidateProfile)`)
- `application` (`ForeignKey(Application)`, null=True)
- `version_number` (`PositiveIntegerField`, default `1`)
- `file` (`FileField`)
- `original_filename` (`CharField`, max 255)
- `file_type` (`CharField`: `pdf` | `docx`)
- `raw_text` (`TextField`)
- `parsed_data` (`EmbeddedModelField(ParsedResumeData)` — detected_skills, github_urls, email, phone, education_lines, experience_lines, parse_warnings)
- `ai_analysis` (`JSONField`, default=dict — structured Gemini summary, strengths, potential gaps)
- `uploaded_by` (`ForeignKey(User)`, null=True)
- `created_at` (`DateTimeField`)
- **Indexes:** `(organization, candidate_profile, version_number)`, `(organization, application)`

#### 9. `recruitment_candidatetimelineevent` (Collection: `recruitment_candidatetimelineevent`)
Append-only audit history for candidate search and compliance.
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `candidate_profile` (`ForeignKey(CandidateProfile)`, indexed)
- `application` (`ForeignKey(Application)`, null=True)
- `event_type` (`CharField`, max 64 — e.g., `application_submitted`, `resume_uploaded`, `github_analyzed`, `shortlisted`, `interview_scheduled`, `interview_rescheduled`, `interview_cancelled`, `evaluation_submitted`, `clarification_requested`, `clarification_responded`, `decision_made`, `feedback_approved`, `appeal_submitted`, `appeal_reviewed`, `offer_issued`, `offer_accepted`, `offer_declined`, `onboarding_verified`)
- `title` (`CharField`, max 200)
- `description` (`TextField`)
- `actor` (`ForeignKey(User)`, null=True)
- `actor_name` (`CharField`, max 150)
- `actor_role` (`CharField`, max 40)
- `visibility` (`CharField`: `internal_hr` | `panel` | `candidate_visible`)
- `metadata` (`JSONField`, default=dict)
- `created_at` (`DateTimeField`, indexed)
- **Indexes:** `(organization, candidate_profile, created_at)`, `(organization, event_type, created_at)`

---

### App: `github_analyzer`

#### 10. `github_analyzer_githubanalysis` (Collection: `github_analyzer_githubanalysis`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `candidate_profile` (`ForeignKey(CandidateProfile)`)
- `application` (`ForeignKey(Application)`, null=True)
- `github_username` (`CharField`, max 100, blank=True)
- `availability_status` (`CharField`: `analyzed` | `no_username` | `not_found` | `no_public_repos` | `rate_limited` | `error`)
- `neutral_notice` (`CharField` — explicit reminder that missing GitHub evidence does not imply dishonesty)
- `profile_summary` (`JSONField`, default=dict — public_repos, followers, account_created_at)
- `languages_breakdown` (`JSONField`, default=dict — language bytes / repo count)
- `commit_activity` (`JSONField`, default=dict — recent commits, active repos, consistency window)
- `code_quality_metrics` (`EmbeddedModelArrayField(RepoQualityMetric)` — repo_name, radon_avg_complexity, radon_maintainability_index, ast_function_count, ast_docstring_coverage, readme_present)
- `skill_verification` (`EmbeddedModelArrayField(SkillEvidenceItem)` — skill_name, claimed_in_resume, github_status `verified|partial|not_observed`, evidence_notes)
- `analyzed_by` (`ForeignKey(User)`, null=True)
- `created_at` (`DateTimeField`)
- **Indexes:** `(organization, candidate_profile, created_at)`, `(organization, application)`

---

### App: `interviews`

#### 11. `interviews_interviewtemplate` (Collection: `interviews_interviewtemplate`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `name` (`CharField`, max 150)
- `round_type` (`CharField`: `screening` | `technical` | `system_design` | `behavioral` | `final`)
- `duration_minutes` (`PositiveSmallIntegerField`, default `45`)
- `questions` (`EmbeddedModelArrayField(TemplateQuestionItem)` — prompt, topic, expected_signals, max_score)
- `rubric_criteria` (`ArrayField(CharField)`)
- `created_by` (`ForeignKey(User)`)
- `created_at`, `updated_at` (`DateTimeField`)

#### 12. `interviews_interview` (Collection: `interviews_interview`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `application` (`ForeignKey(Application)`)
- `template` (`ForeignKey(InterviewTemplate)`, null=True)
- `round_number` (`PositiveSmallIntegerField`)
- `round_name` (`CharField`, max 120)
- `interviewers` (`ManyToManyField(User)` — panel members in same organization)
- `scheduled_start` (`DateTimeField`, indexed)
- `scheduled_end` (`DateTimeField`)
- `timezone` (`CharField`, default `"UTC"`)
- `status` (`CharField`: `scheduled` | `rescheduled` | `in_progress` | `completed` | `cancelled`)
- `status_reason` (`TextField`, optional — reschedule/cancellation reason)
- `daily_room_name` (`CharField`, optional)
- `daily_room_url` (`URLField`, optional)
- `daily_created_at` (`DateTimeField`, null=True)
- `ai_suggested_questions` (`JSONField`, default=list)
- `created_by` (`ForeignKey(User)`)
- `created_at`, `updated_at` (`DateTimeField`)
- **Indexes:** `(organization, scheduled_start, status)`, `(organization, application, round_number)`

#### 13. `interviews_interviewevaluation` (Collection: `interviews_interviewevaluation`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `interview` (`ForeignKey(Interview)`)
- `interviewer` (`ForeignKey(User)`)
- `qa_records` (`EmbeddedModelArrayField(QuestionAnswerNote)` — question_text, candidate_answer_summary, ai_followup_suggestions, interviewer_score)
- `rubric_scores` (`JSONField`, default=dict)
- `overall_score` (`FloatField`, null=True)
- `strengths` (`TextField`)
- `concerns` (`TextField`, optional)
- `private_notes` (`TextField`)
- `recommendation` (`CharField`: `strong_select` | `select` | `hold` | `reject`)
- `recommendation_reason` (`TextField` — **mandatory, non-empty validation**)
- `ai_summary_draft` (`TextField`, optional)
- `submitted_at` (`DateTimeField`, null=True)
- `updated_at` (`DateTimeField`)
- **Indexes:** Unique compound `(interview, interviewer)`, `(organization, recommendation)`

#### 14. `interviews_hiringdecisionthread` (Collection: `interviews_hiringdecisionthread`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `application` (`OneToOneField(Application)`)
- `discussion_messages` (`EmbeddedModelArrayField(ThreadComment)` — author_id, author_name, author_role, message_type `comment|clarification_request|clarification_response`, body, target_interviewer_id, created_at)
- `clarification_pending` (`BooleanField`, default `False`)
- `final_decision` (`CharField`: `pending` | `selected` | `rejected` | `on_hold`, default `pending`)
- `final_decision_reason` (`TextField`, optional)
- `decided_by` (`ForeignKey(User)`, null=True)
- `decided_at` (`DateTimeField`, null=True)
- `ai_feedback_draft` (`TextField`, optional)
- `approved_feedback` (`TextField`, optional)
- `feedback_approved` (`BooleanField`, default `False`)
- `feedback_approved_by` (`ForeignKey(User)`, null=True)
- `feedback_approved_at` (`DateTimeField`, null=True)
- `appeal_status` (`CharField`: `none` | `submitted` | `under_review` | `upheld` | `reopened`, default `none`)
- `appeal_reason` (`TextField`, optional)
- `appeal_submitted_at` (`DateTimeField`, null=True)
- `appeal_resolution_notes` (`TextField`, optional)
- `appeal_reviewed_by` (`ForeignKey(User)`, null=True)
- `appeal_reviewed_at` (`DateTimeField`, null=True)

---

### App: `ai_assistant`

#### 15. `ai_assistant_aiinteractionlog` (Collection: `ai_assistant_aiinteractionlog`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `user` (`ForeignKey(User)`)
- `feature_type` (`CharField`: `candidate_overview` | `resume_analysis` | `resume_search` | `question_suggestion` | `followup_suggestion` | `interview_summary` | `feedback_draft` | `skill_gap` | `assistant_chat`)
- `application` (`ForeignKey(Application)`, null=True)
- `interview` (`ForeignKey(Interview)`, null=True)
- `model_name` (`CharField`, max 80)
- `prompt_summary` (`TextField`)
- `response_payload` (`JSONField`, default=dict)
- `created_at` (`DateTimeField`)
- **Indexes:** `(organization, feature_type, created_at)`

---

### App: `onboarding`

#### 16. `onboarding_offer` (Collection: `onboarding_offer`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `application` (`ForeignKey(Application)`)
- `role_title` (`CharField`, max 150)
- `compensation_summary` (`CharField`, max 200)
- `joining_date` (`DateField`)
- `expires_on` (`DateField`, null=True)
- `offer_notes` (`TextField`, optional)
- `pdf_file` (`FileField`, optional — generated via ReportLab)
- `status` (`CharField`: `draft` | `sent` | `accepted` | `declined` | `withdrawn`)
- `candidate_response_note` (`TextField`, optional)
- `responded_at` (`DateTimeField`, null=True)
- `issued_by` (`ForeignKey(User)`)
- `created_at`, `updated_at` (`DateTimeField`)

#### 17. `onboarding_onboardingchecklist` (Collection: `onboarding_onboardingchecklist`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, indexed)
- `offer` (`OneToOneField(Offer)`)
- `application` (`ForeignKey(Application)`)
- `tasks` (`EmbeddedModelArrayField(OnboardingTaskItem)` — key, title, description, requires_document, document_path, status `pending|submitted|verified|rejected`, verification_note, verified_by_id, updated_at)
- `progress_percent` (`PositiveSmallIntegerField`, default `0`)
- `completed_at` (`DateTimeField`, null=True)
- `updated_at` (`DateTimeField`)

---

### App: `core`

#### 18. `core_notification` (Collection: `core_notification`)
- `id` (`ObjectIdAutoField`, PK)
- `organization` (`ForeignKey(Organization)`, null=True)
- `recipient` (`ForeignKey(User)`, indexed)
- `category` (`CharField`: `invitation` | `application` | `interview` | `evaluation` | `clarification` | `decision` | `offer` | `onboarding`)
- `title` (`CharField`, max 180)
- `message` (`TextField`)
- `action_url` (`CharField`, max 300, optional)
- `is_read` (`BooleanField`, default `False`)
- `created_at` (`DateTimeField`, indexed)
- **Indexes:** `(recipient, is_read, created_at)`
