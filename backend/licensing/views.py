"""عرض حالة الترخيص — يبقى متاحًا حتى عند الحجب لتُقرأ الحالة من المتصفح."""

from __future__ import annotations

from django.http import JsonResponse

from .guard import status


def status_view(request):
    current = status(force=True)
    payload = {key: current[key] for key in ("ok", "reason", "message", "days_left", "customer", "expires_on")}
    payload["matched_parts"] = current["matched"]
    payload["required_parts"] = current["required"]
    payload["warning"] = current["warning"]
    return JsonResponse(payload, json_dumps_params={"ensure_ascii": False})
