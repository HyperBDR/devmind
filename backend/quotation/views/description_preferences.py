from hashlib import sha256

from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from quotation.permissions import DeskAccess
from quotation.models import HiddenQuoteDescription, QuoteDescriptionPrice
from quotation.permissions import HasQuotationPlatformAccess


class HiddenQuoteDescriptionSerializer(serializers.Serializer):
    """Validate a description key from the merged suggestion list."""

    category = serializers.ChoiceField(
        choices=HiddenQuoteDescription.Category.choices,
    )
    description = serializers.CharField(max_length=20000)


class HiddenQuoteDescriptionView(APIView):
    """Read and update only the signed-in user's hidden suggestions."""

    permission_classes = [HasQuotationPlatformAccess, DeskAccess]

    def get(self, request):
        hidden = HiddenQuoteDescription.objects.filter(user=request.user)
        return Response(
            list(hidden.values("category", "description")),
            headers={"Cache-Control": "private, no-store"},
        )

    def post(self, request):
        serializer = HiddenQuoteDescriptionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        category = serializer.validated_data["category"]
        description = serializer.validated_data["description"].lower()
        HiddenQuoteDescription.objects.get_or_create(
            user=request.user,
            category=category,
            description_digest=sha256(
                description.encode("utf-8"),
            ).hexdigest(),
            defaults={"description": description},
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class QuoteDescriptionPriceView(APIView):
    """Expose only the authenticated user's list-price preferences."""

    permission_classes = [HasQuotationPlatformAccess, DeskAccess]

    def get(self, request):
        prices = QuoteDescriptionPrice.objects.filter(user=request.user)
        return Response(
            list(prices.values(
                "category", "currency", "candidate_key", "candidate_label",
                "entered_price",
            )),
            headers={"Cache-Control": "private, no-store"},
        )
