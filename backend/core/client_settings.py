"""قيم تُحسب من البيئة لوضع حزمة العميل: كوكيز HTTP، ومجلد أدوات PostgreSQL.

دالتان نقيّتان تُستدعيان من `settings.py` وتُختبران مباشرة بلا تحميل إعدادات:
قرار علم Secure على الكوكيز، وإضافة مجلد أدوات PostgreSQL إلى PATH.

القاعدة في الاثنتين: القيمة غير المضبوطة تُبقي السلوك القديم بالحرف، فلا
يتغيّر أي نشر قائم (سحابة، تطوير، اختبارات).
"""

from __future__ import annotations

import os

_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off"}


def secure_cookies_enabled(raw, *, debug, testing):
    """هل تُعلَّم كوكيز الجلسة وCSRF بـSecure؟

    الافتراضي (غير مضبوط، أو أي قيمة غير معروفة) = True في الإنتاج، وهو نفس
    سلوك ما قبل وجود المفتاح: لا يُرسَل كوكي عبر HTTP.

    `SECURE_COOKIES=false` يسمح بتشغيل البرنامج على HTTP داخل شبكة مكتب.
    الثمن صريح: الكوكيز تسافر نصًّا صريحًا، وأي أحد على نفس الشبكة يمكنه
    اعتراضها. لا بديل عملي بلا شهادة TLS، ولهذا يُضبط في حزمة العميل فقط.

    في التطوير والاختبارات لا تُعلَّم الكوكيز أبدًا (كما كان قبل المفتاح).
    """
    if debug or testing:
        return False
    value = (raw or "").strip().lower()
    if value in _FALSY:
        return False
    return True


def pg_bin_dir(raw):
    """مجلد أدوات PostgreSQL إن كان مضبوطًا، وإلا None."""
    value = (raw or "").strip().strip('"')
    if not value:
        return None
    return value


def prepend_pg_bin(environ, raw=None):
    """يضع مجلد أدوات PostgreSQL في مقدمة PATH للعملية الحالية.

    السبب: `backup/services.py` يبحث عن `pg_dump` و`pg_restore` بـ
    `shutil.which`، وإن لم يكن مجلد `bin` على PATH ظهر النسخ الاحتياطي
    «غير متاح» بلا خطأ ظاهر. الحزمة المترجمة لا تعرف أين ثبّت العميل
    PostgreSQL، فتقوله بالمفتاح بدل الاعتماد على PATH النظامي.

    لا يكرر مسارًا موجودًا، ولا يمسّ PATH النظامي (العملية وورثتها فقط)،
    ويرجع المجلد الذي أُضيف أو None إن لم يتغيّر شيء.
    """
    directory = pg_bin_dir(raw if raw is not None else environ.get("PG_BIN_DIR", ""))
    if directory is None:
        return None
    current = environ.get("PATH", "") or ""
    parts = [part for part in current.split(os.pathsep) if part]
    normalized = directory.rstrip("\\/").lower()
    if any(part.strip('"').rstrip("\\/").lower() == normalized for part in parts):
        return None
    environ["PATH"] = directory + os.pathsep + current if current else directory
    return directory
