"""Explicit authorization for regressions unrelated to the approval flow."""

from accounts.models import Role
from quotation.models import (
    QuoteAuthorizationAssignment,
    QuoteAuthorizationConfig,
    QuoteAuthorizationPlan,
)


def allow_fixture_writers(*users, exempt=True):
    """Grant actual Quote Desk write access and, if needed, a release rule."""
    writer, _ = Role.objects.get_or_create(
        name="QA quote writer",
        defaults={
            "visible_features": ["quotation_management"],
        },
    )
    writer.users.add(*users)
    if exempt:
        plan, _ = QuoteAuthorizationPlan.objects.get_or_create(
            name="QA explicitly exempt",
            defaults={"unrestricted": True},
        )
        for user in users:
            QuoteAuthorizationAssignment.objects.update_or_create(
                user=user,
                defaults={"plan": plan},
            )
        QuoteAuthorizationConfig.objects.update_or_create(
            pk=1,
            defaults={"default_plan": plan},
        )
