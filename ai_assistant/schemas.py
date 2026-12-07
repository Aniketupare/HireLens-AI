from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class _BaseAISchema(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ResumeExtractionSchema(_BaseAISchema):
    professional_summary: str = Field(default="", max_length=1500)
    technical_skills: list[str] = Field(default_factory=list, max_length=40)
    education: list[str] = Field(default_factory=list, max_length=15)
    experience: list[str] = Field(default_factory=list, max_length=20)
    projects: list[str] = Field(default_factory=list, max_length=15)
    certifications: list[str] = Field(default_factory=list, max_length=15)
    github_url: str = Field(default="", max_length=300)
    portfolio_url: str = Field(default="", max_length=300)
    extraction_notes: str = Field(default="", max_length=600)


class CandidateOverviewSchema(_BaseAISchema):
    candidate_background: str = Field(..., max_length=1200)
    job_relevant_strengths: list[str] = Field(default_factory=list, max_length=10)
    skills_requiring_assessment: list[str] = Field(default_factory=list, max_length=10)
    relevant_projects: list[str] = Field(default_factory=list, max_length=8)
    repository_evidence_summary: str = Field(default="", max_length=800)
    suggested_interview_focus: list[str] = Field(default_factory=list, max_length=8)
    missing_github_notice: str = Field(
        default="Missing or private GitHub evidence is treated neutrally and does not imply dishonesty.",
        max_length=400,
    )


class QuestionSuggestionItem(_BaseAISchema):
    category: Literal[
        "technical",
        "project_based",
        "resume_based",
        "behavioral",
        "coding_discussion",
    ]
    difficulty: Literal["easy", "medium", "hard"]
    prompt: str = Field(..., max_length=600)
    expected_points: str = Field(..., max_length=600)
    evaluation_criteria: str = Field(default="", max_length=400)


class QuestionSuggestionsSchema(_BaseAISchema):
    questions: list[QuestionSuggestionItem] = Field(default_factory=list, max_length=8)


class FollowupSuggestionItem(_BaseAISchema):
    prompt: str = Field(..., max_length=500)
    rationale: str = Field(..., max_length=400)
    target_skill: str = Field(default="", max_length=100)


class FollowupSuggestionsSchema(_BaseAISchema):
    followups: list[FollowupSuggestionItem] = Field(default_factory=list, min_length=1, max_length=3)


class InterviewSummarySchema(_BaseAISchema):
    insufficient_evidence: bool = False
    insufficient_evidence_reason: str = Field(default="", max_length=600)
    topics_discussed: list[str] = Field(default_factory=list, max_length=12)
    demonstrated_strengths: list[str] = Field(default_factory=list, max_length=12)
    areas_requiring_improvement: list[str] = Field(default_factory=list, max_length=12)
    assessment_evidence: list[str] = Field(default_factory=list, max_length=12)
    unanswered_or_unassessed_topics: list[str] = Field(default_factory=list, max_length=12)
    narrative_summary: str = Field(default="", max_length=2500)


class FeedbackDraftSchema(_BaseAISchema):
    candidate_strengths: list[str] = Field(default_factory=list, max_length=10)
    areas_for_improvement: list[str] = Field(default_factory=list, max_length=10)
    assessment_gaps: list[str] = Field(default_factory=list, max_length=10)
    evidence_based_explanation: str = Field(..., max_length=1800)
    actionable_suggestions: list[str] = Field(default_factory=list, max_length=8)
    draft_letter_text: str = Field(..., max_length=3000)


class ResumeSearchFilterSchema(_BaseAISchema):
    skills: list[str] = Field(default_factory=list, max_length=12)
    keywords: list[str] = Field(default_factory=list, max_length=10)
    application_statuses: list[
        Literal[
            "applied",
            "under_review",
            "shortlisted",
            "interview_scheduled",
            "interview_completed",
            "decision_pending",
            "talent_pool",
            "hired",
            "rejected",
            "withdrawn",
        ]
    ] = Field(default_factory=list, max_length=6)
    shortlisted_only: bool = False
    min_skill_match_percent: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    work_mode: Optional[Literal["remote", "hybrid", "onsite"]] = None
    location_contains: Optional[str] = Field(default=None, max_length=80)
    job_title_contains: Optional[str] = Field(default=None, max_length=100)
    has_github: Optional[bool] = None
    explanation_summary: str = Field(default="", max_length=500)


class RecruitmentAssistantResponseSchema(_BaseAISchema):
    answer: str = Field(..., max_length=3500)
    draft_type: Literal["none", "job_description", "interview_questions"] = "none"
    draft_content: str = Field(default="", max_length=4000)
    referenced_sections: list[str] = Field(default_factory=list, max_length=8)
    read_only_notice: str = Field(
        default="Read-only assistance: no candidate statuses, interviews, or notifications were modified.",
        max_length=300,
    )
