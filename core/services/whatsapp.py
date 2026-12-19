import logging
import time
from dataclasses import dataclass
from typing import Optional
from django.conf import settings
from core.services.interview_session_service import InterviewSessionService
from core.services.pipeline_service import PipelineService, ResolutionError
from core.models import InterviewSession

logger = logging.getLogger(__name__)

MAX_WHATSAPP_CHARS = 1500
HELP_TEXT = (
    "AI-HRMS bot\n\n"
    "Send one of these:\n"
    "  run <candidate> ; <job>  -> screen + interview questions\n"
    "  get <candidate> ; <job>  -> fetch the latest stored results\n"
    "  send <candidate> ; <job>  -> send the interview to the candidate\n\n"
    "Candidate and job can be an id or a name.\n"
    "Examples:\n"
    "  run Jane Doe ; Backend Engineer\n"
    "  get 1 ; 2"
)
@dataclass
class ParsedCommand:
    action: Optional[str] = None
    candidate_ref: str =""
    job_ref: str = ""
    error: str = ""

def splitMessage( text: str , limit: int=MAX_WHATSAPP_CHARS) -> list:
    return [text[i:i + limit] for i in range(0, len(text), limit)]


class WhatsAppService:
    @staticmethod
    def parse(body: str) -> ParsedCommand:
        text = (body or "").strip()
        if not text or text.lower() == "help":
            return ParsedCommand(action="help")
        first_word, _, rest = text.partition(" ")
        if first_word.lower() in ("run", "get", "send"):
            action = first_word.lower()
            text = rest.strip()

        else:
            action = None

        if ";" not in text:
            return ParsedCommand(action=None, error=(
                    "Please separate the candidate and job with ';'.\n"
                    "Example: run Jane Doe ; Backend Engineer"
                ),
                )
        candidate_ref, _, job_ref = text.partition(";")
        candidate_ref = candidate_ref.strip()
        job_ref = job_ref.strip()
        if not candidate_ref or not job_ref:
            return ParsedCommand(
                action=None,
                error="I need BOTH a candidate and a job.\nExample: run 1 ; 2",
            )

        if action is None:
            both_are_ids = candidate_ref.isdigit() and job_ref.isdigit()
            action = "get" if both_are_ids else "run"

        return ParsedCommand(
            action=action, candidate_ref=candidate_ref, job_ref=job_ref)
    @staticmethod
    def handle(parsed: ParsedCommand, from_number: str = "") -> str :
        if parsed.action == "help":
            return HELP_TEXT
        if parsed.error:
            return "⚠️ " + parsed.error + "\n\nSend 'help' for usage."
        try:
            candidate = PipelineService.resolve_candidate(parsed.candidate_ref)
            job = PipelineService.resolve_job(parsed.job_ref)
        except ResolutionError as exc:
            return "⚠️ " + str(exc)

        if parsed.action == "send":
            if not WhatsAppService.can_send():
                return "Twilio is not configured, so I can't message the candidate."
            try:
                session, invite = InterviewSessionService.send_invite(
                    candidate, job, hr_number=from_number
                )
            except ValueError as exc:
                return "⚠️ " + str(exc)

            try:
                WhatsAppService.send("whatsapp:" + session.candidate_number, invite)

            except Exception as exc:
                session.status = InterviewSession.Status.CANCELLED
                session.save(update_fields=["status"])

                return f"Invite not delivered: {exc}"

            return (
                f"✅ Interview sent to {candidate.full_name} "
                f"({session.total_questions} questions). I'll message you when it's scored."
            )

        try:
            if parsed.action == "get":
                screening, questions = PipelineService.latest(candidate, job)
                if screening is None:
                    return f"⚠️ No stored results found for candidate '{candidate.full_name}' and job '{job.title}'."
            else:
                # this to run the crew
                screening, questions = PipelineService.run(candidate, job)
        except Exception as exc:
            logger.exception("PipelineService failed")
            return f"⚠️ Screening job failed: {exc}"
        
        return WhatsAppService.format_results(candidate, job, screening, questions)
    
     
    @staticmethod
    def format_results(candidate, job, screening, questions) -> str:
        text = _format_screening(candidate, job, screening)
        if questions is not None:
            text += "\n\n" + _format_questions(candidate, job, questions)
        elif screening.recommendation == "reject":
            text += "\n\nNo interview questions: the candidate was rejected at screening."
        return text

    @staticmethod
    def is_slow(parsed: ParsedCommand) -> bool:
        """Return True if the screening job is expected to take a while."""
        return parsed.action == "run"

    @staticmethod
    def can_send() -> bool:
        """Return True if the Twilio client is configured and can send messages."""
        return bool(
            settings.TWILIO_ACCOUNT_SID
            and settings.TWILIO_AUTH_TOKEN
            and settings.TWILIO_WHATSAPP_FROM
        )

    @staticmethod
    def send(to_number: str, text: str) -> None:
        from twilio.rest import Client
        client = Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN)
        for index, piece in enumerate(splitMessage(text)):
            if index > 0:
                time.sleep(3)
            client.messages.create(
                body=piece,
                from_=settings.TWILIO_WHATSAPP_FROM,
                to=to_number,
            )


def _format_screening(candidate, job, screening) -> str:
    strengths = ", ".join(screening.strengths) if screening.strengths else "—"
    missing = ", ".join(screening.missing_skills) if screening.missing_skills else "—"

    # Show 85 instead of 85.0 when the score has no decimals.
    score = screening.score
    if float(score).is_integer():
        score = int(score)

    return (
        f"*Screening* — {candidate.full_name} / {job.title}\n"
        f"Score: {score}/100\n"
        f"Recommendation: {screening.get_recommendation_display()}\n"
        f"Strengths: {strengths}\n"
        f"Missing skills: {missing}\n"
        f"Summary: {screening.summary or '—'}"
    )


def _format_questions(candidate, job, questions) -> str:

    def block(title, items):
        """Format one group of questions as a numbered list."""
        if not items:
            return f"{title}:\n  —"
        lines = "\n".join(f"  {number}. {q}" for number, q in enumerate(items, start=1))
        return f"{title}:\n{lines}"

    return (
        f"*Interview questions* — {candidate.full_name} / {job.title}\n"
        + block("Technical", questions.technical_questions) + "\n"
        + block("Behavioral", questions.behavioral_questions) + "\n"
        + block("Follow-up", questions.follow_up_questions)
    )