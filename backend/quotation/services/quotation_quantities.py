"""Manual quotation quantities are positive integers; imports stay intact."""
from decimal import Decimal, InvalidOperation

from rest_framework.exceptions import ValidationError


def validate_manual_quantity(value):
    try:
        quantity = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        quantity = Decimal("0")
    if (
        not quantity.is_finite() or quantity < 1
        or quantity != quantity.to_integral_value()
    ):
        raise ValidationError({"qty": "Quantity must be a positive integer."})
    return quantity.to_integral_value()


def canonical_quantity_inputs(item):
    inputs = dict(item.input_decimals or {})
    inputs["qty"] = format(validate_manual_quantity(item.qty), "f")
    return inputs


def validate_manual_items(items):
    for item in items:
        raw = item.get("qty") if isinstance(item, dict) else item.qty
        validate_manual_quantity(raw)
