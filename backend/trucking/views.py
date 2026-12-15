from __future__ import annotations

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
        return Response(
            {"detail": str(exc)},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )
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
        return Response({"detail": str(exc)}, status=status.HTTP_429_TOO_MANY_REQUESTS)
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
