def _init_sentry():
    """Initialize Sentry error tracking if configured."""
    from core.settings.sentry import (
        SENTRY_DSN,
        SENTRY_ENABLED,
        SENTRY_ENVIRONMENT,
        SENTRY_PROFILING_SAMPLE_RATE,
        SENTRY_RELEASE,
        SENTRY_SEND_DEFAULT_PII,
        SENTRY_TRACES_SAMPLE_RATE,
    )

    if not SENTRY_ENABLED or not SENTRY_DSN:
        return

    try:
        import sentry_sdk
    except ModuleNotFoundError:
        return
    from sentry_sdk.integrations.celery import CeleryIntegration
    from sentry_sdk.integrations.django import DjangoIntegration
    from sentry_sdk.integrations.redis import RedisIntegration

    from .sentry import before_send

    options = {
        "dsn": SENTRY_DSN,
        "environment": SENTRY_ENVIRONMENT,
        "release": SENTRY_RELEASE or None,
        "traces_sample_rate": SENTRY_TRACES_SAMPLE_RATE,
    }
    # sentry-sdk 3.0 removed profiles_sample_rate in favour of
    # profile_session_sample_rate with the trace lifecycle.
    version = tuple(int(part) for part in sentry_sdk.VERSION.split(".")[:2])
    if version >= (3, 0):
        options["profile_session_sample_rate"] = SENTRY_PROFILING_SAMPLE_RATE
        options["profile_lifecycle"] = "trace"
        if not SENTRY_SEND_DEFAULT_PII:
            # SDK 3 collects more data by default than SDK 2 without PII.
            identity_filter = {
                "mode": "denylist",
                "terms": ["forwarded", "-ip", "remote-", "via", "-user"],
            }
            options["data_collection"] = {
                "user_info": False,
                "http_bodies": [],
                "graphql": {"document": False, "variables": False},
                "gen_ai": {"inputs": False, "outputs": False},
                "mcp": {"inputs": False, "outputs": False},
                "database_query_data": False,
                "queues": False,
                "stack_frame_variables": False,
                "http_headers": {"request": identity_filter},
                "cookies": identity_filter,
                "url_query_params": identity_filter,
            }
    else:
        options["send_default_pii"] = SENTRY_SEND_DEFAULT_PII
        options["profiles_sample_rate"] = SENTRY_PROFILING_SAMPLE_RATE

    sentry_sdk.init(
        **options,
        integrations=[
            DjangoIntegration(),
            CeleryIntegration(),
            RedisIntegration(),
        ],
        before_send=before_send,
    )


_init_sentry()

# Load the project Celery app when Django imports the project package.
# Without this, shared_task.delay() in web requests can fall back to Celery's
# default app and publish messages to the default "celery" queue.
from .celery import app as celery_app

__all__ = ("celery_app",)
