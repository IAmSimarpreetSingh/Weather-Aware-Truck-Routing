from __future__ import annotations

from rest_framework import serializers

from .services.analyze import PlaceInput


class PlaceField(serializers.Field):
    """Accept either a string query or an object with label, lat, and lon."""

    def to_internal_value(self, data: object) -> PlaceInput:
        if isinstance(data, str):
            cleaned = data.strip()
            if not cleaned:
                raise serializers.ValidationError("Location string cannot be empty.")
            return PlaceInput(label=cleaned)
        if isinstance(data, dict):
            label = str(data.get("label") or "").strip()
            lat = data.get("lat")
            lon = data.get("lon")
            if lat is not None and lon is not None:
                try:
                    lat_f = float(lat)
                    lon_f = float(lon)
                except (TypeError, ValueError) as exc:
                    raise serializers.ValidationError("lat and lon must be numbers.") from exc
                if not (-90.0 <= lat_f <= 90.0) or not (-180.0 <= lon_f <= 180.0):
                    raise serializers.ValidationError("lat/lon out of valid bounds.")
                return PlaceInput(label=label or f"{lat_f:.4f}, {lon_f:.4f}", lat=lat_f, lon=lon_f)
            if label:
                return PlaceInput(label=label)
            raise serializers.ValidationError("Provide either 'label' or 'lat' and 'lon'.")
        raise serializers.ValidationError("Expected a location string or {label, lat, lon} object.")

    def to_representation(self, value: PlaceInput) -> dict[str, object]:
        return {"label": value.label, "lat": value.lat, "lon": value.lon}


class AnalyzeRequestSerializer(serializers.Serializer):
    origin = PlaceField()
    destination = PlaceField()
    departure_time = serializers.CharField(max_length=64)
    load_lb = serializers.FloatField(min_value=0.0, max_value=200_000.0)
