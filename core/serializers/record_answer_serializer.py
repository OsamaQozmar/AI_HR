from rest_framework import serializers


class RecordAnswerSerializer(serializers.Serializer):
    text = serializers.CharField(allow_blank=True)