from django.urls import path

from . import views

urlpatterns = [
    path("health/", views.health_view, name="health"),
    path("geocode/", views.geocode_view, name="geocode"),
    path("analyze/", views.analyze_view, name="analyze"),
    path("heatmap/<str:analysis_id>/", views.heatmap_view, name="heatmap"),
    path("usage/", views.usage_view, name="usage"),
]
