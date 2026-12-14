"""Preserve the decimal scale of entered values separately from rounding."""
from decimal import Decimal
from rest_framework import serializers


class EnteredDecimalField(serializers.DecimalField):
    def quantize(self, value):
        # DRF validation still enforces the maximum scale. Don't pad the input.
        return value


def remember_decimal_inputs(attrs, fields, previous=None):
    entered = {key: format(attrs[key], "f") for key in fields
               if isinstance(attrs.get(key), Decimal)}
    if entered:
        attrs["input_decimals"] = {**(previous or {}), **entered}


def entered_value(source, field, value, *, grouped=False):
    inputs = source.get("input_decimals") if isinstance(source, dict) else getattr(source, "input_decimals", {})
    raw = (inputs or {}).get(field)
    if raw is None:
        return None
    decimal = Decimal(raw)
    return format(decimal, ",f" if grouped else "f")
