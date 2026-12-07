from django.http import JsonResponse
from django.shortcuts import render


def home(request):
    """Render the Phase 1 workspace landing page."""
    return render(request, "core/home.html")


def health_check(request):
    """Lightweight liveness endpoint for Render and monitoring."""
    return JsonResponse({"status": "ok", "service": "hirelens-ai"})
