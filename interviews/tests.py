from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Organization, OrganizationMembership, User
from core.models import Notification
from interviews.models import (
    Interview,
    InterviewAssignment,
    InterviewEvaluation,
    InterviewNote,
    InterviewTemplate,
)
from interviews.providers import DailyVideoProvider, VideoProviderConfigError, VideoProviderError
from recruitment.models import (
    CandidateProfile,
    CandidateTimelineEvent,
    Job,
    JobApplication,
)
from recruitment.tests import make_pdf_bytes


class InterviewPhaseFiveTests(TestCase):
    """Integration tests for Phase 5 interview scheduling, Daily.co, calendar, evaluations, and RBAC."""

    def setUp(self):
        self.client = Client()
        self.password = "Phase5Pass!2026"

        # Org A
        self.senior_a = User.objects.create_user(
            email="senior_a@orga.test", full_name="Alice Senior", password=self.password
        )
        self.org_a = Organization.objects.create(
            name="Alpha Interviews", company_email="hr@orga.test", created_by=self.senior_a
        )
        OrganizationMembership.objects.create(
            user=self.senior_a, organization=self.org_a, role=OrganizationMembership.Role.SENIOR_HR
        )
        self.int_a1 = User.objects.create_user(
            email="int1_a@orga.test", full_name="Panelist One", password=self.password
        )
        OrganizationMembership.objects.create(
            user=self.int_a1, organization=self.org_a, role=OrganizationMembership.Role.INTERVIEWER
        )
        self.int_a2 = User.objects.create_user(
            email="int2_a@orga.test", full_name="Panelist Two", password=self.password
        )
        OrganizationMembership.objects.create(
            user=self.int_a2, organization=self.org_a, role=OrganizationMembership.Role.INTERVIEWER
        )

        # Org B
        self.hr_b = User.objects.create_user(
            email="hr_b@orgb.test", full_name="Bob Org B", password=self.password
        )
        self.org_b = Organization.objects.create(
            name="Beta Interviews", company_email="hr@orgb.test", created_by=self.hr_b
        )
        OrganizationMembership.objects.create(
            user=self.hr_b, organization=self.org_b, role=OrganizationMembership.Role.SENIOR_HR
        )

        # Candidate & Shortlisted Application in Org A
        self.cand_user = User.objects.create_user(
            email="cand@example.test", full_name="Maya Candidate", password=self.password
        )
        self.other_cand = User.objects.create_user(
            email="other@example.test", full_name="Other Candidate", password=self.password
        )
        self.job_a = Job.objects.create(
            organization=self.org_a,
            title="Backend Engineer",
            department="Platform",
            location="Remote",
            description="Build Django services.",
            responsibilities="Design APIs.",
            required_skills=["Python", "Django"],
            created_by=self.senior_a,
            status=Job.Status.PUBLISHED,
        )
        self.cand_a = CandidateProfile.objects.create(
            organization=self.org_a,
            user=self.cand_user,
            full_name="Maya Candidate",
            email="cand@example.test",
            technical_skills=["Python", "Django"],
        )
        self.app_a = JobApplication.objects.create(
            organization=self.org_a,
            job=self.job_a,
            candidate_profile=self.cand_a,
            status=JobApplication.Status.SHORTLISTED,
            is_shortlisted=True,
        )

    def _login(self, email):
        return self.client.post(
            reverse("accounts:login"),
            {"email": email, "password": self.password},
        )

    def _schedule_sample(self, *, start_offset_minutes=5, template=None):
        start = timezone.now() + timedelta(minutes=start_offset_minutes)
        self._login(self.senior_a.email)
        res = self.client.post(
            reverse("interviews:hr_schedule_interview"),
            {
                "application": str(self.app_a.pk),
                "title": "Technical Screen",
                "round_name": "Technical",
                "round_number": 1,
                "interviewers": [str(self.int_a1.pk), str(self.int_a2.pk)],
                "scheduled_start": start.strftime("%Y-%m-%dT%H:%M"),
                "duration_minutes": 45,
                "timezone_name": "UTC",
                "template": str(template.pk) if template else "",
                "custom_questions_text": "Explain Django middleware.",
                "instructions": "Join 5 minutes early.",
            },
        )
        return res, Interview.objects.get(application=self.app_a, round_number=1)

    def test_template_builder_and_question_snapshot_preservation(self):
        self._login(self.senior_a.email)
        create_res = self.client.post(
            reverse("interviews:template_create"),
            {
                "form_type": "meta",
                "name": "Python Core Set",
                "round_type": InterviewTemplate.RoundType.TECHNICAL,
                "description": "Core backend questions.",
                "evaluation_criteria_text": "Pythonic design, Testing",
            },
        )
        tpl = InterviewTemplate.objects.get(organization=self.org_a, name="Python Core Set")
        self.assertRedirects(create_res, reverse("interviews:template_edit", args=[tpl.pk]))

        # Add two questions and reorder
        self.client.post(
            reverse("interviews:template_edit", args=[tpl.pk]),
            {
                "form_type": "add_question",
                "category": "technical",
                "difficulty": "medium",
                "prompt": "Original Question One",
                "expected_points": "Secret expected point one",
            },
        )
        self.client.post(
            reverse("interviews:template_edit", args=[tpl.pk]),
            {
                "form_type": "add_question",
                "category": "behavioral",
                "difficulty": "easy",
                "prompt": "Original Question Two",
                "expected_points": "Teamwork",
            },
        )
        tpl.refresh_from_db()
        self.assertEqual(len(tpl.questions), 2)
        second_id = tpl.questions[1]["id"]
        self.client.post(
            reverse("interviews:template_edit", args=[tpl.pk]),
            {"form_type": "move_up", "question_id": second_id},
        )
        tpl.refresh_from_db()
        self.assertEqual(tpl.questions[0]["prompt"], "Original Question Two")

        # Schedule interview using template, then edit template afterward -> snapshot unchanged!
        _, interview = self._schedule_sample(template=tpl)
        self.assertEqual(interview.question_snapshot[0]["prompt"], "Original Question Two")

        self.client.post(
            reverse("interviews:template_edit", args=[tpl.pk]),
            {
                "form_type": "edit_question",
                "question_id": second_id,
                "prompt": "Mutated Question Two",
                "expected_points": "Changed",
            },
        )
        interview.refresh_from_db()
        self.assertEqual(interview.question_snapshot[0]["prompt"], "Original Question Two")

    def test_scheduling_conflicts_and_multi_round_preservation(self):
        _, iv1 = self._schedule_sample(start_offset_minutes=60)
        self.assertEqual(iv1.assignments.count(), 2)
        self.app_a.refresh_from_db()
        self.assertEqual(self.app_a.status, JobApplication.Status.INTERVIEW_SCHEDULED)

        # Overlapping time for same interviewer/candidate is blocked
        conflict_start = iv1.scheduled_start + timedelta(minutes=15)
        res = self.client.post(
            reverse("interviews:hr_schedule_interview"),
            {
                "application": str(self.app_a.pk),
                "title": "Overlapping Round",
                "round_name": "Round 2",
                "round_number": 2,
                "interviewers": [str(self.int_a1.pk)],
                "scheduled_start": conflict_start.strftime("%Y-%m-%dT%H:%M"),
                "duration_minutes": 45,
                "timezone_name": "UTC",
            },
        )
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "overlapping interview")

        # Non-overlapping Round 2 succeeds without overwriting Round 1
        later_start = iv1.scheduled_end + timedelta(minutes=30)
        self.client.post(
            reverse("interviews:hr_schedule_interview"),
            {
                "application": str(self.app_a.pk),
                "title": "Architecture Round",
                "round_name": "System Design",
                "round_number": 2,
                "interviewers": [str(self.int_a2.pk)],
                "scheduled_start": later_start.strftime("%Y-%m-%dT%H:%M"),
                "duration_minutes": 60,
                "timezone_name": "UTC",
            },
        )
        self.assertEqual(Interview.objects.filter(application=self.app_a).count(), 2)

    @override_settings(DAILY_API_KEY="", VIDEO_PROVIDER="daily")
    def test_daily_missing_credentials_api_failure_and_manual_https_fallback(self):
        _, iv = self._schedule_sample(start_offset_minutes=5)

        # Missing DAILY_API_KEY shows safe error
        res = self.client.post(
            reverse("interviews:hr_interview_create_room", args=[iv.pk]), follow=True
        )
        self.assertContains(res, "DAILY_API_KEY is not configured")

        # Non-HTTPS manual link rejected
        bad_manual = self.client.post(
            reverse("interviews:hr_interview_manual_link", args=[iv.pk]),
            {"meeting_url": "http://insecure.example.com/room"},
            follow=True,
        )
        self.assertContains(bad_manual, "must use HTTPS")

        # Valid manual HTTPS link works as explicit external fallback
        ok_manual = self.client.post(
            reverse("interviews:hr_interview_manual_link", args=[iv.pk]),
            {"meeting_url": "https://meet.example.com/alpha-room"},
            follow=True,
        )
        iv.refresh_from_db()
        self.assertEqual(iv.meeting_provider, Interview.MeetingProvider.MANUAL_HTTPS)
        self.assertFalse(iv.meeting_is_private)
        self.assertContains(ok_manual, "Manual External Link (Not a private Daily.co room)")

    @override_settings(DAILY_API_KEY="test-daily-key", DAILY_DOMAIN="hirelens.daily.co")
    def test_daily_private_room_creation_reuse_token_join_and_cancellation(self):
        _, iv = self._schedule_sample(start_offset_minutes=5)

        mock_provider = MagicMock(spec=DailyVideoProvider)
        mock_provider.generate_room_name.return_value = "hl-r1-abcdef12"
        mock_provider.create_private_room.return_value = {
            "room_name": "hl-r1-abcdef12",
            "room_url": "https://hirelens.daily.co/hl-r1-abcdef12",
            "is_private": True,
            "expires_at": iv.scheduled_end + timedelta(minutes=60),
        }
        mock_provider.create_participant_token.return_value = "ephemeral-jwt-token"
        mock_provider.delete_room.return_value = True

        with patch("interviews.services.get_video_provider", return_value=mock_provider):
            self.client.post(reverse("interviews:hr_interview_create_room", args=[iv.pk]))
            iv.refresh_from_db()
            self.assertEqual(iv.meeting_provider, Interview.MeetingProvider.DAILY)
            self.assertTrue(iv.meeting_is_private)
            self.assertEqual(mock_provider.create_private_room.call_count, 1)

            # Second click reuses room instead of creating duplicate
            self.client.post(reverse("interviews:hr_interview_create_room", args=[iv.pk]))
            self.assertEqual(mock_provider.create_private_room.call_count, 1)

            # Authorized candidate can join within window and receives ephemeral token redirect
            self.client.logout()
            self._login(self.cand_user.email)
            join_res = self.client.get(reverse("interviews:join_interview", args=[iv.pk]))
            self.assertEqual(join_res.status_code, 302)
            self.assertIn("?t=ephemeral-jwt-token", join_res["Location"])
            # Candidate token is NOT owner
            _, kwargs = mock_provider.create_participant_token.call_args
            self.assertFalse(kwargs["is_owner"])

            # Unauthorized other candidate gets 403
            self.client.logout()
            self._login(self.other_cand.email)
            self.assertEqual(
                self.client.get(reverse("interviews:join_interview", args=[iv.pk])).status_code, 403
            )

            # Assigned interviewer joins as owner
            self.client.logout()
            self._login(self.int_a1.email)
            int_join = self.client.get(reverse("interviews:join_interview", args=[iv.pk]))
            self.assertEqual(int_join.status_code, 302)
            _, kwargs = mock_provider.create_participant_token.call_args
            self.assertTrue(kwargs["is_owner"])

            # API failure handled gracefully
            mock_provider.create_participant_token.side_effect = VideoProviderError("Daily API 503")
            err_join = self.client.get(
                reverse("interviews:join_interview", args=[iv.pk]), follow=True
            )
            self.assertContains(err_join, "Daily API 503")

            # Cancellation cleans up Daily room & clears URL
            self.client.logout()
            self._login(self.senior_a.email)
            self.client.post(
                reverse("interviews:hr_interview_cancel", args=[iv.pk]),
                {"reason": "Role paused"},
            )
            iv.refresh_from_db()
            self.assertEqual(iv.status, Interview.Status.CANCELLED)
            self.assertEqual(iv.meeting_room_url, "")
            mock_provider.delete_room.assert_called_once_with("hl-r1-abcdef12")

    def test_interviewer_workspace_evaluation_mandatory_reason_and_revisions(self):
        _, iv = self._schedule_sample(start_offset_minutes=5)

        # Org B HR cannot access workspace or HR detail (cross-tenant 404)
        self.client.logout()
        self._login(self.hr_b.email)
        self.assertEqual(
            self.client.get(reverse("interviews:hr_interview_detail", args=[iv.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse("interviews:interviewer_workspace", args=[iv.pk])).status_code,
            404,
        )

        # Unassigned Org A interviewer gets 403 on workspace
        unassigned_int_a = User.objects.create_user(
            email="unassigned_a@orga.test", full_name="Unassigned Panelist", password=self.password
        )
        OrganizationMembership.objects.create(
            user=unassigned_int_a, organization=self.org_a, role=OrganizationMembership.Role.INTERVIEWER
        )
        self.client.logout()
        self._login(unassigned_int_a.email)
        self.assertEqual(
            self.client.get(reverse("interviews:interviewer_workspace", args=[iv.pk])).status_code,
            403,
        )

        # Assigned interviewer opens workspace, saves draft notes, completes interview
        self.client.logout()
        self._login(self.int_a1.email)
        ws_url = reverse("interviews:interviewer_workspace", args=[iv.pk])
        ws_res = self.client.get(ws_url)
        self.assertEqual(ws_res.status_code, 200)
        self.assertContains(ws_res, "Maya Candidate")

        qid = iv.question_snapshot[0]["id"]
        self.client.post(
            ws_url,
            {
                "form_type": "save_notes",
                f"asked_{qid}": "on",
                f"answer_{qid}": "Candidate explained middleware execution order.",
                "observations": "Clear and concise explanation.",
            },
        )
        note = InterviewNote.objects.get(interview=iv, interviewer=self.int_a1)
        self.assertTrue(note.is_draft)
        self.assertEqual(note.observations, "Clear and concise explanation.")

        self.client.post(ws_url, {"form_type": "complete_interview"})
        iv.refresh_from_db()
        self.assertEqual(iv.status, Interview.Status.COMPLETED)

        # Missing mandatory recommendation reason rejected
        bad_eval = self.client.post(
            ws_url,
            {
                "form_type": "evaluation",
                "strengths": "Solid Python fundamentals.",
                "recommendation": InterviewEvaluation.Recommendation.SELECT,
                "recommendation_reason": "   ",
            },
        )
        self.assertEqual(bad_eval.status_code, 200)
        self.assertContains(bad_eval, "mandatory")
        self.assertEqual(InterviewEvaluation.objects.filter(interview=iv).count(), 0)

        # Valid evaluation submitted + revised -> revision history preserved
        self.client.post(
            ws_url,
            {
                "form_type": "evaluation",
                "technical_understanding_score": "5",
                "problem_solving_score": "4",
                "communication_score": "5",
                "strengths": "Solid Python fundamentals.",
                "areas_for_improvement": "Could practice larger distributed caches.",
                "recommendation": InterviewEvaluation.Recommendation.SELECT,
                "recommendation_reason": "Answered all backend design questions accurately.",
            },
        )
        ev = InterviewEvaluation.objects.get(interview=iv, interviewer=self.int_a1)
        self.assertEqual(ev.recommendation, InterviewEvaluation.Recommendation.SELECT)

        self.client.post(
            ws_url,
            {
                "form_type": "evaluation",
                "strengths": "Solid Python fundamentals and testing.",
                "recommendation": InterviewEvaluation.Recommendation.HOLD,
                "recommendation_reason": "Wait for Round 2 architecture check.",
            },
        )
        ev.refresh_from_db()
        self.assertEqual(ev.recommendation, InterviewEvaluation.Recommendation.HOLD)
        self.assertEqual(len(ev.revision_history), 1)
        self.assertEqual(ev.revision_history[0]["previous_recommendation"], "select")

        # Timeline & notifications recorded
        self.assertTrue(
            CandidateTimelineEvent.objects.filter(
                organization=self.org_a,
                candidate_profile=self.cand_a,
                event_type=CandidateTimelineEvent.EventType.EVALUATION_SUBMITTED,
            ).exists()
        )
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.senior_a,
                category=Notification.Category.EVALUATION_SUBMITTED,
            ).exists()
        )

    def test_calendar_feeds_ics_export_and_candidate_privacy(self):
        self._login(self.senior_a.email)
        tpl = InterviewTemplate.objects.create(
            organization=self.org_a,
            name="Confidential Set",
            questions=[
                {
                    "id": "q1",
                    "order": 1,
                    "category": "technical",
                    "difficulty": "hard",
                    "prompt": "TOP SECRET QUESTION",
                    "expected_points": "TOP SECRET ANSWER",
                }
            ],
            created_by=self.senior_a,
        )
        _, iv = self._schedule_sample(start_offset_minutes=5, template=tpl)

        # HR calendar feed returns interview
        hr_feed = self.client.get(reverse("interviews:hr_interview_calendar_feed"))
        self.assertEqual(hr_feed.status_code, 200)
        self.assertEqual(len(hr_feed.json()), 1)

        # Reschedule interview increments ICS sequence and updates status
        new_start = iv.scheduled_start + timedelta(days=1)
        self.client.post(
            reverse("interviews:hr_interview_reschedule", args=[iv.pk]),
            {
                "scheduled_start": new_start.strftime("%Y-%m-%dT%H:%M"),
                "duration_minutes": 60,
                "timezone_name": "UTC",
                "reason": "Panel conflict resolved",
            },
        )
        iv.refresh_from_db()
        self.assertEqual(iv.status, Interview.Status.RESCHEDULED)
        self.assertEqual(iv.calendar_sequence, 1)

        # Candidate dashboard & ICS download never leak secret questions or internal notes
        self.client.logout()
        self._login(self.cand_user.email)
        cand_dash = self.client.get(reverse("core:candidate_dashboard"))
        self.assertEqual(cand_dash.status_code, 200)
        self.assertContains(cand_dash, "Panel conflict resolved")
        self.assertNotContains(cand_dash, "TOP SECRET QUESTION")
        self.assertNotContains(cand_dash, "TOP SECRET ANSWER")

        ics_res = self.client.get(reverse("interviews:download_interview_ics", args=[iv.pk]))
        self.assertEqual(ics_res.status_code, 200)
        self.assertIn(b"BEGIN:VCALENDAR", ics_res.content)
        self.assertIn(b"SEQUENCE:1", ics_res.content)
        self.assertNotIn(b"TOP SECRET QUESTION", ics_res.content)

        # Candidate can view and mark notification read
        notif = Notification.objects.filter(recipient=self.cand_user).first()
        self.assertIsNotNone(notif)
        self.client.post(reverse("core:mark_notification_read", args=[notif.pk]))
        notif.refresh_from_db()
        self.assertTrue(notif.is_read)
