import re

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core.models import (
    InterviewAnswer,
    InterviewQuestionSet,
    InterviewSession,
    ScreeningResult,
)


class InterviewSessionService:

    @staticmethod
    def normalize_phone(raw: str) -> str:
        """'whatsapp:+962 79-123 4567' -> '+962791234567'."""
        cleaned = (raw or "").replace("whatsapp:", "")
        cleaned = re.sub(r"[\s\-]", "", cleaned)
        if cleaned and not cleaned.startswith("+"):
            cleaned = "+" + cleaned
        return cleaned

    @staticmethod
    def send_invite(candidate, job_position, hr_number: str = ""):
        """Create a session and return (session, invite_text)."""
        screening = (
            ScreeningResult.objects.filter(candidate=candidate, job_position=job_position)
            .order_by("-generated_at")
            .first()
        )
        if screening is None:
            raise ValueError("Run screening first.")
        if screening.recommendation == "reject":
            raise ValueError("Rejected candidates are not interviewed.")

        question_set = (
            InterviewQuestionSet.objects.filter(candidate=candidate, job_position=job_position)
            .order_by("-generated_at")
            .first()
        )
        if question_set is None:
            raise ValueError("No interview questions found. Run the pipeline first.")

        if not candidate.phone:
            raise ValueError("Candidate has no phone number.")

        if InterviewSession.objects.filter(
            candidate=candidate, status__in=["invited", "in_progress"]
        ).exists():
            raise ValueError("An interview is already in progress for this candidate.")

        questions = []
        for category, items in (
            ("technical", question_set.technical_questions),
            ("behavioral", question_set.behavioral_questions),
            ("follow_up", question_set.follow_up_questions),
        ):
            for text in items or []:
                questions.append({"category": category, "text": text})

        questions = questions[:settings.INTERVIEW_MAX_QUESTIONS]

        session = InterviewSession.objects.create(
            candidate=candidate,
            job_position=job_position,
            question_set=question_set,
            screening_result=screening,
            questions=questions,
            status="invited",
            candidate_number=InterviewSessionService.normalize_phone(candidate.phone),
            hr_number=hr_number,
        )
        first_name = candidate.full_name.split()[0]
        invite = (
            f"Hi {first_name}, you've been invited to a short written interview "
            f"for {job_position.title} ({session.total_questions} questions). "
            f"Reply START when you're ready."
        )
        return session, invite

    @staticmethod
    def find_active_session(from_number: str):
        """Return the invited/in_progress session for this phone, or None."""
        return (
            InterviewSession.objects.filter(
                candidate_number=InterviewSessionService.normalize_phone(from_number),
                status__in=["invited", "in_progress"],
            )
            .order_by("-created_at")
            .first()
        )

    @staticmethod
    def record_reply(session, text: str) -> dict:
        """Handle one candidate message. Return {"reply": str, "finished": bool}."""
        text = (text or "").strip()

        with transaction.atomic():
            InterviewSession.objects.select_for_update().get(pk=session.pk)
            session.refresh_from_db()

            if session.status == "invited":
                if text.lower() == "start":
                    session.status = "in_progress"
                    session.started_at = timezone.now()
                    session.save()
                    return {
                        "reply": InterviewSessionService.format_question(session),
                        "finished": False,
                    }
                return {"reply": "Reply START when you're ready.", "finished": False}

            if session.status == "in_progress":
                if not text:
                    return {
                        "reply": InterviewSessionService.format_question(session),
                        "finished": False,
                    }

                question = session.questions[session.current_index]
                InterviewAnswer.objects.create(
                    session=session,
                    order=session.current_index + 1,
                    category=question["category"],
                    question_text=question["text"],
                    answer_text=text,
                )
                session.current_index += 1
                finished = session.current_index >= session.total_questions
                if finished:
                    session.status = "completed"
                    session.completed_at = timezone.now()
                session.save()

                if finished:
                    return {
                        "reply": "Thank you, that's everything. HR will be in touch.",
                        "finished": True,
                    }
                return {
                    "reply": InterviewSessionService.format_question(session),
                    "finished": False,
                }

            raise ValueError("This interview is not active.")

    @staticmethod
    def evaluate(session):
        """Run the evaluation flow and return the AnswerEvaluation."""
        if session.status != "completed":
            raise ValueError("The interview is not completed yet.")
        from core.flows.interview_evaluation.flow import InterviewEvaluationFlow

        InterviewEvaluationFlow().kickoff(session_id=session.id)
        session.refresh_from_db()
        return session.evaluation

    @staticmethod
    def format_question(session) -> str:
        """'Question 3 of 12 (technical):\\n<text>'"""
        question = session.questions[session.current_index]
        return (
            f"Question {session.current_index + 1} of {session.total_questions} "
            f"({question['category']}):\n{question['text']}"
        )

    @staticmethod
    def format_evaluation_for_hr(evaluation) -> str:
        """The WhatsApp message HR receives at the end."""
        session = evaluation.session
        screening_score = (
            session.screening_result.score if session.screening_result else "—"
        )
        strengths = ", ".join(evaluation.strengths) if evaluation.strengths else "—"
        concerns = ", ".join(evaluation.concerns) if evaluation.concerns else "—"
        return (
            f"*Interview result* — {session.candidate.full_name} / {session.job_position.title}\n"
            f"Screening score: {screening_score}\n"
            f"Interview score: {evaluation.interview_score}\n"
            f"Final score: {evaluation.final_score}\n"
            f"Recommendation: {evaluation.get_final_recommendation_display()}\n"
            f"Strengths: {strengths}\n"
            f"Concerns: {concerns}\n"
            f"Summary: {evaluation.summary or '—'}"
        )