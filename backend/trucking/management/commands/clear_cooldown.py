from __future__ import annotations

from django.core.management.base import BaseCommand

from trucking.providers.ors_guard import clear_ors_cooldowns


class Command(BaseCommand):
    help = "Clear any active ORS cooldown keys in Redis and local process memory."

    def handle(self, *args, **options) -> None:
        result = clear_ors_cooldowns()
        self.stdout.write(
            self.style.SUCCESS(
                f"Cleared ORS cooldowns (local={result['cleared_local']}, redis={result['cleared_redis']})."
            )
        )
