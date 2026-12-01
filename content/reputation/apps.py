"""The reputation app: a site's Google Business Profile — its public profile,
its reviews, the replies drafted to them and edits to the profile, each going
to Google only once a person approved it (reputation/README.md)."""

from django.apps import AppConfig


class ReputationConfig(AppConfig):
    name = "reputation"
    verbose_name = "Reputation"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from ai.crypto import credentials_rotated

        # The registry's tools and the outbox consumer register themselves on import.
        from . import consumers, services, tools  # noqa: F401

        # A profile's credential is under the AI layer's keys, so rotating those keys rotates it too.
        credentials_rotated.connect(services.rotate_credentials, dispatch_uid="reputation.profiles")
