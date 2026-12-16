from __future__ import annotations

from django.db import models


class OrsApiCallLog(models.Model):
    """Persisted OpenRouteService usage and diagnostic telemetry (never stores keys or PII)."""

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    request_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    endpoint = models.CharField(max_length=32, db_index=True)  # "directions" | "geocode"
    url_path = models.CharField(max_length=160)
    http_method = models.CharField(max_length=8)
    variant = models.CharField(max_length=48, blank=True, default="")
    status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    duration_ms = models.FloatField(default=0.0)
    attempt = models.PositiveSmallIntegerField(default=1)
    reached_heigit = models.BooleanField(default=False, db_index=True)
    is_cache_hit = models.BooleanField(default=False, db_index=True)
    is_rate_limited = models.BooleanField(default=False, db_index=True)
    success = models.BooleanField(default=False)
    error_category = models.CharField(max_length=48, blank=True, default="", db_index=True)
    rate_limit_source = models.CharField(max_length=48, blank=True, default="")
    retry_after_seconds = models.IntegerField(null=True, blank=True)
    rate_limit_limit = models.IntegerField(null=True, blank=True)
    rate_limit_remaining = models.IntegerField(null=True, blank=True)
    rate_limit_reset = models.BigIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["endpoint", "created_at"]),
            models.Index(fields=["is_cache_hit", "created_at"]),
            models.Index(fields=["error_category", "created_at"]),
        ]
