#!/usr/bin/env python
"""نقطة دخول النسخة المترجمة من خلفية ERP-v3.

ملف واحد يُترجم بـNuitka إلى ملف تنفيذي واحد يدعم:
  erp-backend migrate            (وكل أوامر manage.py الأخرى)
  erp-backend runserver 127.0.0.1:8000 --noreload
  erp-backend serve [--host 0.0.0.0] [--port 8000]
        تشغيل WSGI حقيقي (ThreadingWSGIServer) بلا runserver وبلا autoreload —
        هو مسار الخدمة المقترح على جهاز العميل.

لماذا ملف دخول منفصل بدل manage.py مباشرة؟
  * manage.py لا يعرف شيئًا عن تشغيل WSGI؛ نضيف أمرًا واحدًا (`serve`) بلا
    أي تعديل في كود المشروع نفسه.
  * يبقى كل ما عداه سلوك Django القياسي حرفيًا (نفس execute_from_command_line).
"""

import os
import sys


def _reconfigure_streams():
    """نفس حماية manage.py: طباعة عربية على صفحة كود غير UTF-8 ما تسقّطش العملية.

    النسخة المترجمة لا تمرّ على manage.py، فالإصلاح لازم يكون هنا كذلك، وإلا
    فشل `erp-backend backup_now` على جهاز عميل بصفحة cp1252.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            continue


def _serve(argv):
    """تشغيل تطبيق WSGI داخل العملية نفسها (خيط لكل طلب)."""
    host = "0.0.0.0"
    port = 8000
    rest = list(argv)
    i = 0
    while i < len(rest):
        a = rest[i]
        if a == "--host" and i + 1 < len(rest):
            host = rest[i + 1]
            i += 2
        elif a == "--port" and i + 1 < len(rest):
            port = int(rest[i + 1])
            i += 2
        else:
            i += 1

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "erp_v3.settings")

    from django.core.servers.basehttp import run
    from django.core.wsgi import get_wsgi_application

    application = get_wsgi_application()
    print(f"ERP-v3 WSGI على http://{host}:{port}/ — Ctrl+C للإيقاف", flush=True)
    run(host, port, application, threading=True)


def main():
    _reconfigure_streams()
    argv = sys.argv
    if len(argv) > 1 and argv[1] == "serve":
        _serve(argv[2:])
        return

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "erp_v3.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(argv)


if __name__ == "__main__":
    main()
