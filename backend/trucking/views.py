from __future__ import annotations

import secrets

from django.conf import settings
from django.core.cache import cache
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.request import Request
from rest_framework.response import Response

from .providers.base import (
    NoRouteFoundError,
    ProviderError,
    ProviderTimeoutError,
    RateLimitError,
)
from .providers.ors import OrsGeocodingProvider
from .serializers import AnalyzeRequestSerializer
from .services.analyze import TripValidationError, analyze_trip
from .services.usage import compute_usage_report


def _rate_limit_response(exc: RateLimitError) -> Response:
    headers: dict[str, str] = {}
    if exc.retry_after_seconds:
        headers["Retry-After"] = str(exc.retry_after_seconds)
    return Response(
        {"detail": str(exc)},
        status=status.HTTP_429_TOO_MANY_REQUESTS,
        headers=headers,
    )


@api_view(["GET"])
def health_view(request: Request) -> Response:
    return Response(
        {
            "status": "ok",
            "wind_basis": settings.WIND_BASIS,
            "forecast_horizon_days": settings.FORECAST_HORIZON_DAYS,
        }
    )


@api_view(["GET"])
def geocode_view(request: Request) -> Response:
    query = str(request.query_params.get("q") or "").strip()
    if len(query) < 2:
        return Response(
            {"detail": "Query parameter 'q' must be at least 2 characters."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        provider = OrsGeocodingProvider()
        candidates = provider.geocode(query, limit=5)
    except ProviderTimeoutError as exc:
        return Response(
            {"detail": str(exc)},
            status=status.HTTP_504_GATEWAY_TIMEOUT,
        )
    except RateLimitError as exc:
        return _rate_limit_response(exc)
    except ProviderError as exc:
        return Response(
            {"detail": str(exc)},
            status=status.HTTP_502_BAD_GATEWAY,
        )

    return Response(
        {
            "results": [
                {
                    "label": c.label,
                    "lat": c.lat,
                    "lon": c.lon,
                    "country": c.country,
                }
                for c in candidates
            ]
        }
    )


@api_view(["POST"])
def analyze_view(request: Request) -> Response:
    serializer = AnalyzeRequestSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(
            {"detail": "Invalid trip parameters.", "errors": serializer.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )

    data = serializer.validated_data
    try:
        result = analyze_trip(
            origin_input=data["origin"],
            destination_input=data["destination"],
            departure_time_raw=data["departure_time"],
            load_lb=data["load_lb"],
        )
    except TripValidationError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    except NoRouteFoundError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)
    except ProviderTimeoutError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_504_GATEWAY_TIMEOUT)
    except RateLimitError as exc:
        return _rate_limit_response(exc)
    except ProviderError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)

    return Response(result, status=status.HTTP_200_OK)


@api_view(["GET"])
def heatmap_view(request: Request, analysis_id: str) -> Response:
    cached = cache.get(f"analysis:{analysis_id}")
    if cached is None:
        return Response(
            {
                "detail": (
                    "Analysis has expired or was not found. "
                    "Please re-run the route analysis."
                )
            },
            status=status.HTTP_410_GONE,
        )
    heatmap = cached["heatmap"]
    return Response(
        {
            "analysis_id": analysis_id,
            "start_time": heatmap["start_time"],
            "step_hours": heatmap["step_hours"],
            "points": heatmap["points"],
        },
        status=status.HTTP_200_OK,
    )


@api_view(["GET"])
def usage_view(request: Request) -> Response:
    expected_token = getattr(settings, "USAGE_DASHBOARD_TOKEN", "")
    if expected_token:
        provided = str(request.headers.get("X-Usage-Token") or "").strip()
        if not provided:
            auth_hdr = str(request.headers.get("Authorization") or "")
            if auth_hdr.lower().startswith("bearer "):
                provided = auth_hdr[7:].strip()
        if not provided or not secrets.compare_digest(provided, expected_token):
            return Response(
                {"detail": "Unauthorized usage dashboard access."},
                status=status.HTTP_403_FORBIDDEN,
            )

    window = str(request.query_params.get("window") or "24h").strip()
    try:
        report = compute_usage_report(window=window)
    except ValueError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    return Response(report, status=status.HTTP_200_OK)
