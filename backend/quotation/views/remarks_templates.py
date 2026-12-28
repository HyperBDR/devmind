from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.access import get_effective_feature_keys
from quotation.models import QuoteRemarksTemplate, QuotationMembershipRole
from quotation.permissions import desk_role
from quotation.services.remarks_templates import save_remarks_template


class RemarksTemplateAccess(BasePermission):
    """Only quote editors can read and quote admins can manage."""

    def has_permission(self, request, view):
        user = request.user
        if not user.is_authenticated:
            return False
        if not (user.is_staff or user.is_superuser) and (
            "quotation_management" not in get_effective_feature_keys(user)
        ):
            return False
        role = desk_role(user)
        request.remarks_role = role
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return role in (
                QuotationMembershipRole.ADMIN,
                QuotationMembershipRole.USER,
            )
        return role == QuotationMembershipRole.ADMIN


class RemarksTemplateSerializer(serializers.ModelSerializer):
    is_default = serializers.BooleanField(required=False)
    body = serializers.CharField(
        trim_whitespace=False,
        max_length=20000,
    )

    class Meta:
        model = QuoteRemarksTemplate
        fields = ("id", "name", "body", "enabled", "is_default", "updated_at")
        read_only_fields = ("id", "updated_at")
        # Switching defaults is handled transactionally by the service.
        validators = []

    def validate_body(self, value):
        if not value.strip():
            raise serializers.ValidationError("Template body is required.")
        return value


class QuoteRemarksTemplateListView(APIView):
    permission_classes = [IsAuthenticated, RemarksTemplateAccess]

    def get(self, request):
        templates = QuoteRemarksTemplate.objects.all()
        if not (
            request.query_params.get("manage") == "1"
            and request.remarks_role == QuotationMembershipRole.ADMIN
        ):
            templates = templates.filter(enabled=True)
        return Response(RemarksTemplateSerializer(templates, many=True).data)

    def post(self, request):
        serializer = RemarksTemplateSerializer(data=request.data)
        template = save_remarks_template(serializer)
        return Response(
            RemarksTemplateSerializer(template).data,
            status=status.HTTP_201_CREATED,
        )


class QuoteRemarksTemplateDetailView(APIView):
    permission_classes = [IsAuthenticated, RemarksTemplateAccess]

    def patch(self, request, template_id):
        template = get_object_or_404(QuoteRemarksTemplate, pk=template_id)
        serializer = RemarksTemplateSerializer(
            template, data=request.data, partial=True
        )
        template = save_remarks_template(serializer)
        return Response(RemarksTemplateSerializer(template).data)
