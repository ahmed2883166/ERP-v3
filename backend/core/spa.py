"""خدمة الواجهة المبنية (frontend/dist) من نفس عملية الخلفية.

وضع حزمة العميل: عملية واحدة على 127.0.0.1 تخدم الـ API والواجهة معًا، بلا
Caddy وبلا Node على جهاز العميل. في التطوير (Vite) والسحابة (Caddy) لا يُضبط
`FRONTEND_DIST`، فيردّ هذا المسار 404 كما كان قبل وجود الملف — لا تغيير سلوكي.

المسار يُركَّب آخر مسار في `erp_v3/urls.py`، ولا يمسّ /api أو /admin أو /static
أو /media (انظر النمط هناك).
"""

from __future__ import annotations

import mimetypes
from pathlib import Path

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse
from django.views.generic import View

_ASSET_PREFIX = "assets/"


def dist_root():
    """جذر الواجهة المبنية إن كان مضبوطًا ويحوي index.html، وإلا None."""
    raw = (getattr(settings, "FRONTEND_DIST", "") or "").strip()
    if not raw:
        return None
    root = Path(raw)
    if not (root / "index.html").is_file():
        return None
    return root


def resolve_target(root, rel):
    """الملف المطابق للمسار `rel` داخل الواجهة المبنية، أو None (يُخدم index.html).

    الأمان: أي مسار فيه `..`، أو يخرج عن الجذر (بما في ذلك رابط رمزي يشير
    لخارج المجلد)، أو ليس ملفًا — يرجّع None فلا يُقرأ شيء من خارج الحزمة.
    """
    rel = (rel or "").strip().lstrip("/").replace("\\", "/")
    if not rel or rel.endswith("/"):
        return None
    parts = [part for part in rel.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None
    try:
        base = Path(root).resolve()
        target = base.joinpath(*parts).resolve()
    except OSError:
        return None
    if not target.is_relative_to(base) or not target.is_file():
        return None
    return target


def _index_response(root):
    try:
        body = (Path(root) / "index.html").read_bytes()
    except OSError as exc:
        raise Http404("الواجهة المبنية غير مقروءة.") from exc
    response = HttpResponse(body, content_type="text/html; charset=utf-8")
    # index.html يحمل اسم حزمة الأصول الحالية: تخزينه يعني أن المتصفح يفتح
    # نسخة قديمة بعد تحديث البرنامج — لا يُخزَّن أبدًا.
    response["Cache-Control"] = "no-store"
    return response


def _file_response(target, rel):
    content_type, _ = mimetypes.guess_type(target.name)
    response = FileResponse(target.open("rb"), content_type=content_type or "application/octet-stream")
    normalized = (rel or "").strip().lstrip("/").replace("\\", "/")
    # أصول Vite تحمل بصمة في اسم الملف، فالتخزين الطويل آمن ومقصود.
    response["Cache-Control"] = (
        "public, max-age=31536000, immutable" if normalized.startswith(_ASSET_PREFIX) else "no-store"
    )
    return response


class SpaView(View):
    """يخدم ملفًا من الواجهة المبنية، وأي مسار غير معروف يرجّع index.html.

    الواجهة React Router: كل مسار داخلي (/invoices/42) لازم يوصل index.html
    والخادم لا يعرف هذه المسارات، فالسقوط إلى index.html هو القاعدة.
    """

    http_method_names = ["get", "head"]

    def get(self, request, path=""):
        root = dist_root()
        if root is None:
            raise Http404("الواجهة المبنية غير مضبوطة (FRONTEND_DIST).")
        target = resolve_target(root, path)
        if target is None:
            return _index_response(root)
        return _file_response(target, path)
