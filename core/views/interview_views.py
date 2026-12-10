import logging

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from core.models import InterviewSession
from core.serializers import (
    AnswerEvaluationSerializer,
    InterviewSessionSerializer,
    RecordAnswerSerializer,
    SendInterviewSerializer,
)
from core.services.interview_session_service import InterviewSessionService
from core.services.pipeline_service import PipelineService
from core.services.whatsapp import WhatsAppService

logger = logging.getLogger(__name__)


@api_view(["POST"])
def send_interview(request):
    """POST /api/interviews/send/"""
    serializer = SendInterviewSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    try:
        candidate = PipelineService.resolve_candidate(serializer.validated_data["candidate_id"])
        job = PipelineService.resolve_job(serializer.validated_data["job_position_id"])
        session, invite = InterviewSessionService.send_invite(candidate, job)
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except Exception:
        logger.exception("Unexpected error while sending interview")
        return Response(
            {"detail": "An unexpected error occurred."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    data = {
        "session": InterviewSessionSerializer(session).data,
        "invite_text": invite,
    }
    if WhatsAppService.can_send():
        try:
            WhatsAppService.send("whatsapp:" + session.candidate_number, invite)
        except Exception as exc:
            data["warning"] = f"Invite not delivered: {exc}"
    return Response(data, status=status.HTTP_201_CREATED)


@api_view(["GET"])
def get_interview_session(request, pk):
    """GET /api/interviews/<pk>/"""
    session = get_object_or_404(InterviewSession, pk=pk)
    return Response(InterviewSessionSerializer(session).data, status=status.HTTP_200_OK)


@api_view(["POST"])
def record_answer(request, pk):
    """POST /api/interviews/<pk>/answer/"""
    session = get_object_or_404(InterviewSession, pk=pk)
    serializer = RecordAnswerSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    try:
        result = InterviewSessionService.record_reply(session, serializer.validated_data["text"])
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except Exception:
        logger.exception("Unexpected error while recording answer")
        return Response(
            {"detail": "An unexpected error occurred."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    return Response(
        {"reply": result["reply"], "finished": result["finished"], "status": session.status},
        status=status.HTTP_200_OK,
    )


@api_view(["POST"])
def evaluate_interview(request, pk):
    """POST /api/interviews/<pk>/evaluate/"""
    session = get_object_or_404(InterviewSession, pk=pk)
    try:
        evaluation = InterviewSessionService.evaluate(session)
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except Exception:
        logger.exception("Unexpected error while evaluating interview")
        return Response(
            {"detail": "An unexpected error occurred."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )
    return Response(AnswerEvaluationSerializer(evaluation).data, status=status.HTTP_201_CREATED)