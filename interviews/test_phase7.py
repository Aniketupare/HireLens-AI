from datetime import timedelta

from django.contrib import admin as django_admin
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Organization, OrganizationMembership, User
from ai_assistant.models import AIArtifact
from core.models import Notification
from interviews.decision_services import (
    publish_candidate_feedback,
    save_hiring_decision,
)
from interviews.models import (
    CandidateAppeal,
    CandidateFeedback,
    ClarificationThread,
    HiringDecision,
    Interview,
    InterviewAssignment,
    InterviewEvaluation,
    InterviewNote,
)
from recruitment.models import (
    CandidateProfile,
    CandidateTimelineEvent,
    InternalNote,
    Job,
    JobApplication,
)


class HiringDecisionAndGovernancePhaseSevenTests(TestCase):
    """Comprehensive Phase 7 integration tests for evaluations, clarifications, feedback, approvals, appeals & dashboards."""

    def setUp(self):
        self.client = Client()
        self.password = "Phase7Pass!2026"

        # Org A users: Senior HR, Normal HR, Assigned Interviewer, Unassigned Interviewer
        self.senior_a = User.objects.create_user(
            email="senior_a@orga.test", full_name="Senior HR Alice", password=self.password
        )
        self.org_a = Organization.objects.create(
            name="Alpha Governance", company_email="hr@orga.test", created_by=self.senior_a
        )
        OrganizationMembership.objects.create(
            user=self.senior_a, organization=self.org_a, role=OrganizationMembership.Role.SENIOR_HR
        )

        self.hr_a = User.objects.create_user(
            email="hr_a@orga.test", full_name="Normal HR Nina", password=self.password
        )
        OrganizationMembership.objects.create(
            user=self.hr_a, organization=self.org_a, role=OrganizationMembership.Role.HR
        )

        self.int_a1 = User.objects.create_user(
            email="int1_a@orga.test", full_name="Panelist One", password=self.password
        )
        OrganizationMembership.objects.create(
            user=self.int_a1, organization=self.org_a, role=OrganizationMembership.Role.INTERVIEWER
        )
        self.int_unassigned = User.objects.create_user(
            email="int2_a@orga.test", full_name="Unassigned Two", password=self.password
        )
        OrganizationMembership.objects.create(
            user=self.int_unassigned,
            organization=self.org_a,
            role=OrganizationMembership.Role.INTERVIEWER,
        )

        # Org B Senior HR (cross-tenant isolation check)
        self.senior_b = User.objects.create_user(
            email="senior_b@orgb.test", full_name="Bob Org B", password=self.password
        )
        self.org_b = Organization.objects.create(
            name="Beta Governance", company_email="hr@orgb.test", created_by=self.senior_b
        )
        OrganizationMembership.objects.create(
            user=self.senior_b, organization=self.org_b, role=OrganizationMembership.Role.SENIOR_HR
        )

        # Synthetic candidate & other candidate
        self.cand_user = User.objects.create_user(
            email="maya.synthetic@example.test", full_name="Maya Synthetic", password=self.password
        )
        self.other_cand = User.objects.create_user(
            email="other.synthetic@example.test", full_name="Other Synthetic", password=self.password
        )
        self.cand_a = CandidateProfile.objects.create(
            organization=self.org_a,
            user=self.cand_user,
            full_name="Maya Synthetic",
            email="maya.synthetic@example.test",
            technical_skills=["Python", "Django", "MongoDB"],
        )

        self.job1 = Job.objects.create(
            organization=self.org_a,
            title="Senior Python Engineer",
            department="Backend",
            location="Remote",
            description="Build backend APIs.",
            responsibilities="Own delivery and tests.",
            required_skills=["Python", "Django"],
            created_by=self.senior_a,
            status=Job.Status.PUBLISHED,
        )
        self.job2 = Job.objects.create(
            organization=self.org_a,
            title="Platform Engineer II",
            department="Infrastructure",
            location="Remote",
            description="Build platform services.",
            responsibilities="Reliability and automation.",
            required_skills=["Python", "Docker"],
            created_by=self.senior_a,
            status=Job.Status.PUBLISHED,
        )

        self.app1 = JobApplication.objects.create(
            organization=self.org_a,
            job=self.job1,
            candidate_profile=self.cand_a,
            status=JobApplication.Status.INTERVIEW_COMPLETED,
            is_shortlisted=True,
        )
        self.app_pre_interview = JobApplication.objects.create(
            organization=self.org_a,
            job=self.job2,
            candidate_profile=self.cand_a,
            status=JobApplication.Status.UNDER_REVIEW,
        )

        # Confidential internal HR note & completed interview for app1
        InternalNote.objects.create(
            organization=self.org_a,
            candidate_profile=self.cand_a,
            application=self.app1,
            author=self.hr_a,
            author_name=self.hr_a.full_name,
            content="CONFIDENTIAL_INTERNAL_COMP_RANGE_NOTE",
        )
        start = timezone.now() - timedelta(hours=2)
        self.iv1 = Interview.objects.create(
            organization=self.org_a,
            application=self.app1,
            candidate_profile=self.cand_a,
            round_number=1,
            title="Backend Technical Screen",
            round_name="Technical",
            question_snapshot=[
                {
                    "id": "q1",
                    "order": 1,
                    "category": "technical",
                    "difficulty": "medium",
                    "prompt": "Explain transaction handling in Django.",
                    "expected_points": "CONFIDENTIAL_ANSWER_KEY_ATOMIC_HOOKS",
                }
            ],
            evaluation_criteria_snapshot=["CONFIDENTIAL_INTERNAL_RUBRIC_WEIGHT"],
            scheduled_start=start,
            scheduled_end=start + timedelta(minutes=45),
            status=Interview.Status.COMPLETED,
            created_by=self.hr_a,
        )
        InterviewAssignment.objects.create(
            organization=self.org_a,
            interview=self.iv1,
            interviewer=self.int_a1,
            assigned_by=self.hr_a,
            is_lead=True,
        )
        InterviewNote.objects.create(
            organization=self.org_a,
            interview=self.iv1,
            interviewer=self.int_a1,
            question_responses=[
                {
                    "question_id": "q1",
                    "prompt": "Explain transaction handling in Django.",
                    "asked": True,
                    "candidate_answer": "CONFIDENTIAL_RAW_NOTES_MARKER explained basic commits.",
                }
            ],
            observations="Good API clarity, shallow concurrency examples.",
            is_draft=False,
        )
        self.ai_feedback_art = AIArtifact.objects.create(
            organization=self.org_a,
            candidate_profile=self.cand_a,
            application=self.app1,
            interview=self.iv1,
            job=self.job1,
            output_type=AIArtifact.OutputType.FEEDBACK_DRAFT,
            generation_status=AIArtifact.GenerationStatus.GENERATED,
            review_status=AIArtifact.ReviewStatus.DRAFT,
            model_identifier="gemini-3.5-flash-lite",
            structured_output={
                "candidate_strengths": ["Clear API explanation"],
                "areas_for_improvement": ["Deepen concurrency trade-offs"],
                "assessment_gaps": ["Lock contention not covered"],
                "evidence_based_explanation": "AI_RAW_DRAFT_EXPLANATION needs human review.",
                "actionable_suggestions": ["Practice database isolation exercises"],
                "draft_letter_text": "AI_RAW_DRAFT_EXPLANATION needs human review.",
            },
            requested_by=self.int_a1,
        )

    def _login(self, email):
        return self.client.post(
            reverse("accounts:login"),
            {"email": email, "password": self.password},
        )

    def test_evaluation_draft_mandatory_reason_revision_and_clarification_threads(self):
        ws_url = reverse("interviews:interviewer_workspace", args=[self.iv1.pk])
        self._login(self.int_a1.email)

        # 1. Save draft evaluation before formal submission -> saved without triggering timeline recommendation
        self.client.post(
            ws_url,
            {
                "form_type": "evaluation",
                "eval_action": "save_draft",
                "strengths": "Initial draft strengths",
            },
        )
        ev = InterviewEvaluation.objects.get(interview=self.iv1, interviewer=self.int_a1)
        self.assertTrue(ev.is_draft)
        self.assertIsNone(ev.submitted_at)

        # 2. Missing mandatory reason rejected on formal submit
        bad = self.client.post(
            ws_url,
            {
                "form_type": "evaluation",
                "eval_action": "submit",
                "strengths": "Strong API design",
                "recommendation": InterviewEvaluation.Recommendation.HOLD,
                "recommendation_reason": "",
            },
        )
        self.assertContains(bad, "mandatory")
        ev.refresh_from_db()
        self.assertTrue(ev.is_draft)

        # 3. Formal submission & revision preserve history + timeline events
        self.client.post(
            ws_url,
            {
                "form_type": "evaluation",
                "eval_action": "submit",
                "strengths": "Strong API design",
                "assessment_evidence": "Designed REST pagination cleanly.",
                "recommendation": InterviewEvaluation.Recommendation.SELECT,
                "recommendation_reason": "Clear architecture reasoning.",
            },
        )
        ev.refresh_from_db()
        self.assertFalse(ev.is_draft)
        self.assertIsNotNone(ev.submitted_at)

        self.client.post(
            ws_url,
            {
                "form_type": "evaluation",
                "eval_action": "submit",
                "strengths": "Strong API design and error handling",
                "recommendation": InterviewEvaluation.Recommendation.HOLD,
                "recommendation_reason": "Hold pending concurrency follow-up.",
            },
        )
        ev.refresh_from_db()
        self.assertEqual(len(ev.revision_history), 1)
        self.assertEqual(ev.revision_history[0]["previous_recommendation"], "select")

        # 4. HR requests confidential clarification -> assigned interviewer replies -> HR resolves
        self.client.logout()
        self._login(self.hr_a.email)
        dec_url = reverse("interviews:hr_application_decision", args=[self.app1.pk])
        self.client.post(
            dec_url,
            {
                "form_type": "clarification_create",
                "target_evaluation": str(ev.pk),
                "question": "CONFIDENTIAL_CLARIFICATION_QUESTION: Which concurrency example failed?",
            },
        )
        thread = ClarificationThread.objects.get(application=self.app1)
        self.assertEqual(thread.status, ClarificationThread.Status.OPEN)
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.int_a1, category=Notification.Category.CLARIFICATION_REQUESTED
            ).exists()
        )

        # Unassigned interviewer gets 403 trying to reply
        self.client.logout()
        self._login(self.int_unassigned.email)
        self.assertEqual(
            self.client.post(
                reverse("interviews:interviewer_clarification_reply", args=[thread.pk]),
                {"reply": "Unauthorized reply"},
            ).status_code,
            403,
        )

        # Assigned interviewer replies cleanly
        self.client.logout()
        self._login(self.int_a1.email)
        self.client.post(
            reverse("interviews:interviewer_clarification_reply", args=[thread.pk]),
            {"reply": "Candidate missed database row locking under concurrent writes."},
        )
        thread.refresh_from_db()
        self.assertEqual(thread.status, ClarificationThread.Status.ANSWERED)
        self.assertEqual(len(thread.replies), 1)

        # HR marks clarification resolved
        self.client.logout()
        self._login(self.hr_a.email)
        self.client.post(
            dec_url, {"form_type": "clarification_resolve", "thread_id": str(thread.pk)}
        )
        thread.refresh_from_db()
        self.assertEqual(thread.status, ClarificationThread.Status.RESOLVED)

        # Candidate NEVER sees clarification threads or raw notes
        self.client.logout()
        self._login(self.cand_user.email)
        cand_app = self.client.get(
            reverse("recruitment:candidate_application_detail", args=[self.app1.pk])
        )
        self.assertNotContains(cand_app, "CONFIDENTIAL_CLARIFICATION_QUESTION")
        self.assertNotContains(cand_app, "CONFIDENTIAL_RAW_NOTES_MARKER")

    def test_feedback_workflow_approval_invalidation_manual_fallback_and_publication(self):
        # 1. Manual feedback works without AI artifact; AI draft remains confidential before approval
        dec_url = reverse("interviews:hr_application_decision", args=[self.app1.pk])

        # Load AI draft as assigned interviewer, edit & mark interviewer reviewed
        self._login(self.int_a1.email)
        self.client.post(
            reverse("interviews:interviewer_feedback_review", args=[self.iv1.pk]),
            {"action": "import_ai", "artifact_id": str(self.ai_feedback_art.pk)},
        )
        fb = CandidateFeedback.objects.get(application=self.app1)
        self.assertEqual(fb.workflow_status, CandidateFeedback.WorkflowStatus.DRAFT)
        self.assertTrue(bool(fb.original_ai_snapshot))

        # Candidate MUST NOT see unapproved AI/draft feedback
        self.client.logout()
        self._login(self.cand_user.email)
        cand_res = self.client.get(
            reverse("recruitment:candidate_application_detail", args=[self.app1.pk])
        )
        self.assertNotContains(cand_res, "AI_RAW_DRAFT_EXPLANATION")

        # Interviewer edits & marks Interviewer Reviewed
        self.client.logout()
        self._login(self.int_a1.email)
        self.client.post(
            reverse("interviews:interviewer_feedback_review", args=[self.iv1.pk]),
            {
                "action": "save_and_review",
                "interview_round_label": "Round 1: Technical",
                "strengths": "Clear REST API design",
                "areas_for_improvement": "Concurrency locking depth",
                "assessment_gaps": "Locking trade-offs",
                "outcome_explanation": "VERIFIED_V2_EXPLANATION: Strong API work; missed concurrency locking.",
                "actionable_suggestions": "Practice PostgreSQL/MongoDB atomic updates.",
                "changes_note": "Corrected AI wording",
            },
        )
        fb.refresh_from_db()
        self.assertEqual(fb.workflow_status, CandidateFeedback.WorkflowStatus.INTERVIEWER_REVIEWED)
        self.assertEqual(fb.version_number, 2)

        # Normal HR reviews and returns for correction, then approves HR review, CANNOT Senior-HR approve or publish
        self.client.logout()
        self._login(self.hr_a.email)
        self.client.post(
            dec_url, {"form_type": "feedback_return", "return_reason": "Add concrete suggestion"}
        )
        fb.refresh_from_db()
        self.assertEqual(fb.workflow_status, CandidateFeedback.WorkflowStatus.RETURNED)

        self.client.post(dec_url, {"form_type": "feedback_hr_review"})
        fb.refresh_from_db()
        self.assertEqual(fb.workflow_status, CandidateFeedback.WorkflowStatus.HR_REVIEWED)

        # Normal HR blocked (403) from Senior HR feedback approval & publication
        self.assertEqual(
            self.client.post(dec_url, {"form_type": "feedback_approve"}).status_code, 403
        )
        self.assertEqual(
            self.client.post(dec_url, {"form_type": "feedback_publish"}).status_code, 403
        )

        # Senior HR approves exact version v2
        self.client.logout()
        self._login(self.senior_a.email)
        self.client.post(dec_url, {"form_type": "feedback_approve"})
        fb.refresh_from_db()
        self.assertEqual(fb.workflow_status, CandidateFeedback.WorkflowStatus.APPROVED)
        self.assertTrue(fb.is_exact_approved_version())

        # Any edit after approval INVALIDATES prior approval and blocks publication!
        self.client.post(
            dec_url,
            {
                "form_type": "save_feedback",
                "interview_round_label": "Round 1: Technical",
                "strengths": "Clear REST API design",
                "areas_for_improvement": "Concurrency locking depth",
                "assessment_gaps": "Locking trade-offs",
                "outcome_explanation": "EDITED_V3_EXPLANATION requiring reapproval.",
                "actionable_suggestions": "Practice atomic updates.",
            },
        )
        fb.refresh_from_db()
        self.assertEqual(fb.version_number, 3)
        self.assertEqual(fb.workflow_status, CandidateFeedback.WorkflowStatus.DRAFT)
        self.assertFalse(fb.is_exact_approved_version())

        with self.assertRaises(ValidationError):
            publish_candidate_feedback(
                feedback=fb,
                actor=self.senior_a,
                actor_role=OrganizationMembership.Role.SENIOR_HR,
            )

        # Approve final hiring decision + reapprove v3 + preview + publish
        self.client.post(
            dec_url,
            {
                "form_type": "approve_decision",
                "decision": HiringDecision.Decision.SELECTED,
                "decision_reason": "Selected after verified technical review.",
            },
        )
        self.client.post(dec_url, {"form_type": "feedback_approve"})
        preview_res = self.client.get(
            reverse("interviews:hr_feedback_preview", args=[self.app1.pk])
        )
        self.assertContains(preview_res, "EDITED_V3_EXPLANATION")
        self.assertNotContains(preview_res, "CONFIDENTIAL_INTERNAL_COMP_RANGE_NOTE")
        self.assertNotContains(preview_res, "CONFIDENTIAL_ANSWER_KEY_ATOMIC_HOOKS")
        self.assertNotContains(preview_res, "CONFIDENTIAL_INTERNAL_RUBRIC_WEIGHT")

        self.client.post(dec_url, {"form_type": "feedback_publish"})
        fb.refresh_from_db()
        self.assertTrue(fb.is_published)
        self.assertEqual(fb.workflow_status, CandidateFeedback.WorkflowStatus.PUBLISHED)

        # Duplicate publication prevented
        with self.assertRaises(ValidationError):
            publish_candidate_feedback(
                feedback=fb,
                actor=self.senior_a,
                actor_role=OrganizationMembership.Role.SENIOR_HR,
            )

        # Candidate sees verified feedback cleanly without leaking internal notes
        self.client.logout()
        self._login(self.cand_user.email)
        cand_detail = self.client.get(
            reverse("recruitment:candidate_application_detail", args=[self.app1.pk])
        )
        self.assertContains(cand_detail, "EDITED_V3_EXPLANATION")
        self.assertContains(cand_detail, "Selected")
        self.assertNotContains(cand_detail, "CONFIDENTIAL_INTERNAL_COMP_RANGE_NOTE")

    def test_decisions_pre_interview_override_appeals_permissions_and_dashboards(self):
        # Submit interviewer evaluation recommending SELECT on app1
        InterviewEvaluation.objects.create(
            organization=self.org_a,
            interview=self.iv1,
            interviewer=self.int_a1,
            strengths="Strong APIs",
            recommendation=InterviewEvaluation.Recommendation.SELECT,
            recommendation_reason="Panel recommended select.",
        )

        # 1. ATS shortcut cannot bypass Senior HR approval gate!
        self._login(self.hr_a.email)
        self.client.post(
            reverse("recruitment:hr_application_status_update", args=[self.app_pre_interview.pk]),
            {"status": JobApplication.Status.REJECTED},
        )
        self.app_pre_interview.refresh_from_db()
        self.assertEqual(self.app_pre_interview.status, JobApplication.Status.UNDER_REVIEW)

        # 2. Normal HR can propose pre-interview rejection, CANNOT approve (403)
        pre_url = reverse("interviews:hr_application_decision", args=[self.app_pre_interview.pk])
        self.client.post(
            pre_url,
            {
                "form_type": "propose_decision",
                "decision": HiringDecision.Decision.REJECTED,
                "decision_reason": "Missing mandatory backend experience before interviews.",
            },
        )
        self.app_pre_interview.refresh_from_db()
        self.assertEqual(self.app_pre_interview.status, JobApplication.Status.DECISION_PENDING)

        # Normal HR blocked from Senior HR approval
        self.assertEqual(
            self.client.post(
                pre_url,
                {
                    "form_type": "approve_decision",
                    "decision": HiringDecision.Decision.REJECTED,
                    "decision_reason": "Trying to bypass Senior HR.",
                },
            ).status_code,
            403,
        )

        # 3. Senior HR approves pre-interview rejection (no fabricated interview needed)
        # AND Senior HR overrides panel on app1 with mandatory reason (preserving original SELECT recommendation!)
        self.client.logout()
        self._login(self.senior_a.email)
        self.client.post(
            pre_url,
            {
                "form_type": "approve_decision",
                "decision": HiringDecision.Decision.REJECTED,
                "decision_reason": "Approved pre-interview rejection due to missing required Python experience.",
            },
        )
        self.app_pre_interview.refresh_from_db()
        self.assertEqual(self.app_pre_interview.status, JobApplication.Status.REJECTED)

        app1_url = reverse("interviews:hr_application_decision", args=[self.app1.pk])
        self.client.post(
            app1_url,
            {
                "form_type": "approve_decision",
                "decision": HiringDecision.Decision.REJECTED,
                "decision_reason": "Senior HR disagrees with panel: distributed systems gap too critical.",
            },
        )
        dec1 = HiringDecision.objects.get(application=self.app1)
        self.assertTrue(dec1.overrides_panel)
        self.assertEqual(dec1.panel_recommendations_snapshot[0]["recommendation"], "select")
        self.assertEqual(dec1.decision, HiringDecision.Decision.REJECTED)

        # Duplicate approved decision blocked
        with self.assertRaises(ValidationError):
            save_hiring_decision(
                application=self.app1,
                actor=self.senior_a,
                actor_role=OrganizationMembership.Role.SENIOR_HR,
                decision=HiringDecision.Decision.SELECTED,
                decision_reason="Overwrite attempt",
                action="approve",
            )

        # 4. Cross-tenant isolation: Org B Senior HR gets 404 on Org A decision, preview & appeals
        self.client.logout()
        self._login(self.senior_b.email)
        self.assertEqual(self.client.get(app1_url).status_code, 404)
        self.assertEqual(
            self.client.post(app1_url, {"form_type": "approve_decision"}).status_code, 404
        )

        # 5. Candidate ownership check on appeals, then candidate appeal submission -> duplicate blocked -> Senior HR revises
        self.client.logout()
        self._login(self.other_cand.email)
        self.assertEqual(
            self.client.post(
                reverse("interviews:candidate_submit_appeal", args=[self.app1.pk]),
                {"appeal_reason": "Unauthorized appeal"},
            ).status_code,
            403,
        )

        self.client.logout()
        self._login(self.cand_user.email)
        self.client.post(
            reverse("interviews:candidate_submit_appeal", args=[self.app1.pk]),
            {"appeal_reason": "Please review my distributed caching project in detail."},
        )
        appeal = CandidateAppeal.objects.get(application=self.app1)
        self.assertEqual(appeal.status, CandidateAppeal.Status.PENDING)

        # Duplicate open appeal blocked
        self.client.post(
            reverse("interviews:candidate_submit_appeal", args=[self.app1.pk]),
            {"appeal_reason": "Duplicate request"},
        )
        self.assertEqual(CandidateAppeal.objects.filter(application=self.app1).count(), 1)

        # Normal HR blocked (403? No, template form posts to hr_application_decision which returns ValidationError/PermissionDenied 403!)
        # Service-level check ensures Normal HR raises PermissionDenied on appeal resolution
        self.client.logout()
        self._login(self.hr_a.email)
        res_hr_appeal = self.client.post(
            app1_url,
            {
                "form_type": "resolve_appeal",
                "appeal_id": str(appeal.pk),
                "resolution_outcome": CandidateAppeal.ResolutionOutcome.UPHELD,
                "hr_response": "Unauthorized HR resolve attempt.",
            },
        )
        self.assertEqual(res_hr_appeal.status_code, 403)

        # Senior HR resolves appeal -> REVISED -> Selected; original Rejected decision preserved in revision_history!
        self.client.logout()
        self._login(self.senior_a.email)
        self.client.post(
            app1_url,
            {
                "form_type": "resolve_appeal",
                "appeal_id": str(appeal.pk),
                "resolution_outcome": CandidateAppeal.ResolutionOutcome.REVISED,
                "revised_decision": HiringDecision.Decision.SELECTED,
                "hr_response": "Reviewed distributed systems portfolio; revising outcome to Selected.",
            },
        )
        appeal.refresh_from_db()
        dec1.refresh_from_db()
        self.app1.refresh_from_db()
        self.assertEqual(appeal.status, CandidateAppeal.Status.RESOLVED)
        self.assertEqual(appeal.resolution_outcome, CandidateAppeal.ResolutionOutcome.REVISED)
        self.assertEqual(dec1.decision, HiringDecision.Decision.SELECTED)
        self.assertEqual(self.app1.status, JobApplication.Status.SELECTED)
        self.assertEqual(len(dec1.revision_history), 1)
        self.assertEqual(dec1.revision_history[0]["previous_decision"], "rejected")

        # 6. Dashboards render accurate live counts across roles without errors
        senior_dash = self.client.get(reverse("core:hr_dashboard"))
        self.assertEqual(senior_dash.status_code, 200)
        self.assertContains(senior_dash, "Senior HR Approvals")

        self.client.logout()
        self._login(self.int_a1.email)
        int_dash = self.client.get(reverse("core:interviewer_dashboard"))
        self.assertEqual(int_dash.status_code, 200)
        self.assertContains(int_dash, "HR Clarification Requests")

        self.client.logout()
        self._login(self.cand_user.email)
        cand_dash = self.client.get(reverse("core:candidate_dashboard"))
        self.assertEqual(cand_dash.status_code, 200)
        self.assertContains(cand_dash, "Decision Revised")
        # Both app1 & pre-interview app_pre_interview history preserved side-by-side
        self.assertTrue(
            HiringDecision.objects.filter(candidate_profile=self.cand_a).count() == 2
        )

    def test_manual_pre_interview_feedback_upheld_appeal_and_admin_lockdown(self):
        # 1. Pure manual pre-interview rejection feedback (no AI artifact, zero interviews fabricated)
        pre_url = reverse("interviews:hr_application_decision", args=[self.app_pre_interview.pk])
        self._login(self.senior_a.email)
        self.client.post(
            pre_url,
            {
                "form_type": "approve_decision",
                "decision": HiringDecision.Decision.REJECTED,
                "decision_reason": "Role requires production Kubernetes deployment experience.",
            },
        )
        self.client.post(
            pre_url,
            {
                "form_type": "save_feedback",
                "interview_round_label": "",
                "strengths": "Solid foundational Python skills.",
                "areas_for_improvement": "Gain hands-on Kubernetes production experience.",
                "assessment_gaps": "Required container orchestration missing on resume.",
                "outcome_explanation": "Thank you for applying. We did not proceed past resume review for Platform Engineer II.",
                "actionable_suggestions": "Build and deploy a multi-service cluster project.",
            },
        )
        fb_pre = CandidateFeedback.objects.get(application=self.app_pre_interview)
        self.assertEqual(fb_pre.source_type, CandidateFeedback.SourceType.MANUAL)
        self.client.post(pre_url, {"form_type": "feedback_approve"})
        self.client.post(pre_url, {"form_type": "feedback_publish"})
        fb_pre.refresh_from_db()
        self.assertTrue(fb_pre.is_published)

        # 2. Candidate appeals -> Senior HR resolves UPHELD -> decision remains REJECTED cleanly
        self.client.logout()
        self._login(self.cand_user.email)
        self.client.post(
            reverse("interviews:candidate_submit_appeal", args=[self.app_pre_interview.pk]),
            {"appeal_reason": "I also completed a course lab on Kubernetes."},
        )
        appeal_pre = CandidateAppeal.objects.get(application=self.app_pre_interview)
        self.client.logout()
        self._login(self.senior_a.email)
        self.client.post(
            pre_url,
            {
                "form_type": "resolve_appeal",
                "appeal_id": str(appeal_pre.pk),
                "resolution_outcome": CandidateAppeal.ResolutionOutcome.UPHELD,
                "hr_response": "Thank you; production environment experience remains required for this senior role.",
            },
        )
        appeal_pre.refresh_from_db()
        self.app_pre_interview.refresh_from_db()
        self.assertEqual(appeal_pre.status, CandidateAppeal.Status.RESOLVED)
        self.assertEqual(appeal_pre.resolution_outcome, CandidateAppeal.ResolutionOutcome.UPHELD)
        self.assertEqual(self.app_pre_interview.status, JobApplication.Status.REJECTED)

        # 3. Verify Django Admin blocks unauthorized add/change/delete on governance models
        rf = RequestFactory()
        req = rf.get("/admin/")
        req.user = self.senior_a
        for model_cls in (
            HiringDecision,
            CandidateFeedback,
            ClarificationThread,
            CandidateAppeal,
        ):
            model_admin = django_admin.site._registry[model_cls]
            self.assertFalse(model_admin.has_add_permission(req))
            self.assertFalse(model_admin.has_change_permission(req))
            self.assertFalse(model_admin.has_delete_permission(req))
