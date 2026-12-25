from django.db import transaction
from rest_framework.exceptions import ValidationError

from quotation.models import QuoteRemarksTemplate


@transaction.atomic
def save_remarks_template(serializer):
    """Serialize default changes without modifying stored quotations."""
    # The seeded row is never deleted. Lock shared rows in stable order
    # so concurrent writes cannot install two defaults.
    list(
        QuoteRemarksTemplate.objects.select_for_update()
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    if serializer.instance:
        serializer.instance.refresh_from_db()
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    current = serializer.instance
    enabled = data.get("enabled", current.enabled if current else True)
    default = data.get("is_default", current.is_default if current else False)
    if current and current.is_default and (not enabled or not default):
        raise ValidationError({"detail": "Choose another default first."})
    if default and not enabled:
        raise ValidationError(
            {"detail": "A default template must be enabled."}
        )
    if default:
        others = QuoteRemarksTemplate.objects.filter(is_default=True)
        if current:
            others = others.exclude(pk=current.pk)
        others.update(is_default=False)
    return serializer.save()
