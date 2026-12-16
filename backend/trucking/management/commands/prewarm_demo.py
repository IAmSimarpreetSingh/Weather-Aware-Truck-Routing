from __future__ import annotations

from datetime import datetime, timezone

from django.conf import settings
from django.core.management.base import BaseCommand

from trucking.providers.ors import OrsRoutingProvider


class Command(BaseCommand):
    help = "Pre-warm ORS route cache for the Dallas, TX -> Denver, CO (42,000 lb) example trip."

    def handle(self, *args, **options) -> None:
        if not settings.ORS_API_KEY:
            self.stdout.write(self.style.WARNING("ORS_API_KEY not set; skipping prewarm."))
            return
        provider = OrsRoutingProvider()
        routes = provider.fetch_routes(
            origin=(32.7767, -96.797),
            destination=(39.7392, -104.9903),
            load_lb=42_000,
            departure_utc=datetime.now(timezone.utc),
            alternatives=2,
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Pre-warmed Dallas -> Denver (42,000 lb): {len(routes)} route(s) cached."
            )
        )
