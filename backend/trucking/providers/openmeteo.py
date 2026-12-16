from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Sequence

import httpx
from django.conf import settings
from django.core.cache import cache

from .base import HourlyForecast, ProviderError, request_json_with_retry

WEATHER_CACHE_TTL_SECONDS = 6 * 3600  # 6 hours
OPENMETEO_CHUNK_SIZE = 50


def round_weather_coord(lat: float, lon: float) -> tuple[float, float]:
    """Round coordinates to 0.25 degrees for weather deduplication and cache keys."""
    return (round(round(lat * 4.0) / 4.0, 2), round(round(lon * 4.0) / 4.0, 2))


def _parse_iso_gmt(ts: str) -> datetime:
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _to_optional_float_list(values: Sequence[Any] | None) -> list[float | None]:
    if not values:
        return []
    return [float(v) if v is not None else None for v in values]


class OpenMeteoWeatherProvider:
    BASE_URL = "https://api.open-meteo.com/v1/forecast"

    def __init__(
        self,
        client: httpx.Client | None = None,
        timeout: float | None = None,
        connect_timeout: float | None = None,
        use_cache: bool = True,
        chunk_size: int = OPENMETEO_CHUNK_SIZE,
    ) -> None:
        self._client = client
        self.timeout = (
            timeout if timeout is not None else settings.OPEN_METEO_TIMEOUT_SECONDS
        )
        self.connect_timeout = (
            connect_timeout
            if connect_timeout is not None
            else settings.CONNECT_TIMEOUT_SECONDS
        )
        self.use_cache = use_cache
        self.chunk_size = chunk_size

    def fetch_hourly(
        self,
        locations: Sequence[tuple[float, float]],
        forecast_days: int = 16,
    ) -> dict[tuple[float, float], HourlyForecast]:
        unique_coords = list(
            dict.fromkeys(round_weather_coord(lat, lon) for lat, lon in locations)
        )
        if not unique_coords:
            return {}

        results: dict[tuple[float, float], HourlyForecast] = {}
        missing: list[tuple[float, float]] = []

        if self.use_cache:
            key_by_coord = {
                coord: self._cache_key(coord, forecast_days) for coord in unique_coords
            }
            cached_map = cache.get_many(list(key_by_coord.values()))
            for coord, key in key_by_coord.items():
                cached = cached_map.get(key)
                if cached is not None:
                    results[coord] = self._deserialize(cached)
                else:
                    missing.append(coord)
        else:
            missing = unique_coords

        if missing:
            chunks = [
                missing[i : i + self.chunk_size]
                for i in range(0, len(missing), self.chunk_size)
            ]
            if len(chunks) == 1:
                fetched_list = [self._fetch_chunk(chunks[0], forecast_days)]
            else:
                with ThreadPoolExecutor(max_workers=min(3, len(chunks))) as pool:
                    fetched_list = list(
                        pool.map(lambda c: self._fetch_chunk(c, forecast_days), chunks)
                    )

            to_cache: dict[str, dict[str, Any]] = {}
            for chunk_coords, chunk_forecasts in zip(chunks, fetched_list):
                for coord, forecast in zip(chunk_coords, chunk_forecasts):
                    results[coord] = forecast
                    if self.use_cache:
                        to_cache[self._cache_key(coord, forecast_days)] = self._serialize(
                            forecast
                        )
            if to_cache:
                cache.set_many(to_cache, timeout=WEATHER_CACHE_TTL_SECONDS)

        return results

    def _fetch_chunk(
        self, chunk: Sequence[tuple[float, float]], forecast_days: int
    ) -> list[HourlyForecast]:
        params = {
            "latitude": ",".join(f"{lat:.2f}" for lat, _ in chunk),
            "longitude": ",".join(f"{lon:.2f}" for _, lon in chunk),
            "hourly": "wind_speed_10m,wind_gusts_10m,rain,snowfall",
            "wind_speed_unit": "mph",
            "precipitation_unit": "inch",
            "timezone": "GMT",
            "forecast_days": str(forecast_days),
        }
        if self._client is not None:
            data = request_json_with_retry(
                self._client,
                "GET",
                self.BASE_URL,
                params=params,
                timeout=self.timeout,
                connect_timeout=self.connect_timeout,
                retries=1,
                rate_limit_retries=1,
                provider_label="Open-Meteo",
                operation="weather",
            )
        else:
            with httpx.Client() as client:
                data = request_json_with_retry(
                    client,
                    "GET",
                    self.BASE_URL,
                    params=params,
                    timeout=self.timeout,
                    connect_timeout=self.connect_timeout,
                    retries=1,
                    rate_limit_retries=1,
                    provider_label="Open-Meteo",
                    operation="weather",
                )
        return self.parse_chunk_response(data, chunk)

    @staticmethod
    def parse_chunk_response(
        data: Any, requested_coords: Sequence[tuple[float, float]]
    ) -> list[HourlyForecast]:
        entries = data if isinstance(data, list) else [data]
        if len(entries) != len(requested_coords):
            raise ProviderError(
                f"Open-Meteo returned {len(entries)} entries for {len(requested_coords)} points."
            )

        forecasts: list[HourlyForecast] = []
        for (req_lat, req_lon), entry in zip(requested_coords, entries):
            hourly = entry.get("hourly") or {}
            raw_times = hourly.get("time") or []
            times_utc = [_parse_iso_gmt(ts) for ts in raw_times]
            forecasts.append(
                HourlyForecast(
                    lat=req_lat,
                    lon=req_lon,
                    times_utc=times_utc,
                    wind_speed_mph=_to_optional_float_list(hourly.get("wind_speed_10m")),
                    wind_gusts_mph=_to_optional_float_list(hourly.get("wind_gusts_10m")),
                    rain_in_hr=_to_optional_float_list(hourly.get("rain")),
                    snowfall_in_hr=_to_optional_float_list(hourly.get("snowfall")),
                )
            )
        return forecasts

    @staticmethod
    def _cache_key(coord: tuple[float, float], forecast_days: int) -> str:
        return f"weather:v2:{coord[0]:.2f}:{coord[1]:.2f}:{forecast_days}"

    @staticmethod
    def _serialize(forecast: HourlyForecast) -> dict[str, Any]:
        return {
            "lat": forecast.lat,
            "lon": forecast.lon,
            "times_utc": [t.isoformat() for t in forecast.times_utc],
            "wind_speed_mph": forecast.wind_speed_mph,
            "wind_gusts_mph": forecast.wind_gusts_mph,
            "rain_in_hr": forecast.rain_in_hr,
            "snowfall_in_hr": forecast.snowfall_in_hr,
        }

    @staticmethod
    def _deserialize(payload: dict[str, Any]) -> HourlyForecast:
        return HourlyForecast(
            lat=float(payload["lat"]),
            lon=float(payload["lon"]),
            times_utc=[_parse_iso_gmt(ts) for ts in payload["times_utc"]],
            wind_speed_mph=list(payload["wind_speed_mph"]),
            wind_gusts_mph=list(payload["wind_gusts_mph"]),
            rain_in_hr=list(payload["rain_in_hr"]),
            snowfall_in_hr=list(payload["snowfall_in_hr"]),
        )
