#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""

import os
import sys


def _reconfigure_streams():
    """اجعل طباعة العربية لا تُسقِط الأمر على صفحة كود غير UTF-8.

    على ويندوز بصفحة cp1252، أي أمر إداري يطبع عربيًا (نسخة احتياطية، فحص
    ترخيص، تقرير) يرفع UnicodeEncodeError ويقتل الأمر بعد أن يكون خلّص شغله —
    أو قبل أن يطبع سبب فشله الحقيقي. إعادة الضبط تحفظ ترميز الطرفية كما هو
    وتبدّل سياسة الأخطاء وحدها إلى replace.

    محصّنة: التدفقات التي لا تدعم reconfigure (StringIO في الاختبارات) تُترك
    كما هي، وكذلك التدفق المغلق أو غير القابل للضبط.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            continue


def main():
    """Run administrative tasks."""
    _reconfigure_streams()
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "erp_v3.settings")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
