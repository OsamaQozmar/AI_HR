from rest_framework import serializers

from core.models import InterviewSession
from .answer_evaluation_serializer import AnswerEvaluationSerializer
from .interview_answer_serializer import InterviewAnswerSerializer


class InterviewSessionSerializer(serializers.ModelSerializer):
    answers = InterviewAnswerSerializer(many=True, read_only=True)
    evaluation = AnswerEvaluationSerializer(read_only=True, allow_null=True)

    class Meta:
        model = InterviewSession
        fields = [
            "id",
            "candidate",
            "job_position",
            "question_set",
            "screening_result",
            "questions",
            "current_index",
            "status",
            "candidate_number",
            "hr_number",
            "created_at",
            "started_at",
            "completed_at",
            "answers",
            "evaluation",
        ]
        read_only_fields = fields