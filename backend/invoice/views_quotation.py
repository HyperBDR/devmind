"""Explicit conversion of an authorized quotation revision to an invoice."""

from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from invoice.permissions import HasInvoiceAccess
from invoice.services.quotation_conversion import convert_quotation
from quotation.audit import record_audit_event
from quotation.models import AuditEvent


class ConvertQuoteSerializer(serializers.Serializer):
    quotation_id = serializers.UUIDField()
    revision = serializers.IntegerField(min_value=1)


class InvoiceFromQuotationView(APIView):
    permission_classes = [HasInvoiceAccess]

    def post(self, request):
        serializer = ConvertQuoteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        invoice, created = convert_quotation(
            request,
            str(data["quotation_id"]),
            data["revision"],
        )
        if created:
            record_audit_event(
                request=request,
                module="invoice",
                action="quotation_converted",
                target_type="invoice",
                target_id=invoice.pk,
                quotation_id=str(data["quotation_id"]),
                result=AuditEvent.RESULT_SUCCEEDED,
            )
        return Response({"id": invoice.pk}, status=201 if created else 200)
