import logging
import threading

from django.db import close_old_connections
from django.http import HttpResponse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from core.models import InterviewSession
from core.services.interview_session_service import InterviewSessionService
from core.services.whatsapp import WhatsAppService, splitMessage

logger = logging.getLogger(__name__)


def build_twiml_reply(text: str) -> HttpResponse:
    from twilio.twiml.messaging_response import MessagingResponse

    response = MessagingResponse()
    for piece in splitMessage(text):
        response.message(piece)
    return HttpResponse(str(response), content_type="application/xml")


def run_pipeline_in_background(to_number: str, parsed) -> None:
    close_old_connections()
    try:
        reply_text = WhatsAppService.handle(parsed, to_number)  # runs the AI agents
        WhatsAppService.send(to_number, reply_text)  # sends the result back
    except Exception:  # noqa: BLE001
        logger.exception("Background WhatsApp job failed")
        WhatsAppService.send(
            to_number,
            "⚠️ Sorry, the screening job failed. Please try again.",
        )
    finally:
        close_old_connections()


def run_evaluation_in_background(session_id: int) -> None:
    close_old_connections()
    session = None
    try:
        session = InterviewSession.objects.select_related("candidate").get(pk=session_id)
        evaluation = InterviewSessionService.evaluate(session)
        WhatsAppService.send(
            session.hr_number,
            InterviewSessionService.format_evaluation_for_hr(evaluation),
        )
    except Exception:  # noqa: BLE001
        logger.exception("Background interview evaluation failed")
        if session is not None and session.hr_number:
            WhatsAppService.send(
                session.hr_number,
                f"⚠️ Evaluation failed for {session.candidate.full_name}.",
            )
    finally:
        close_old_connections()


@method_decorator(csrf_exempt, name="dispatch")
class TwilioWhatsAppWebhookView(View):
    def get(self, request, *args, **kwargs):
        return HttpResponse("WhatsApp webhook is live. Set this URL in Twilio.")

    def post(self, request, *args, **kwargs):
        message_text = request.POST.get("Body", "")
        from_number = request.POST.get("From", "")

        session = InterviewSessionService.find_active_session(from_number)
        if session is not None:
            result = InterviewSessionService.record_reply(session, message_text)
            if result["finished"] and WhatsAppService.can_send():
                threading.Thread(
                    target=run_evaluation_in_background,
                    args=(session.id,),
                    daemon=True,
                ).start()
            return build_twiml_reply(result["reply"])

        parsed = WhatsAppService.parse(message_text)
        can_reply_later = WhatsAppService.can_send() and from_number

        if WhatsAppService.is_slow(parsed) and can_reply_later:
            threading.Thread(
                target=run_pipeline_in_background,
                args=(from_number, parsed),
                daemon=True,
            ).start()
            return build_twiml_reply(
                "⏳ Screening started. I'll send the report and interview "
                "questions here in a moment."
            )

        reply_text = WhatsAppService.handle(parsed, from_number)
        return build_twiml_reply(reply_text)