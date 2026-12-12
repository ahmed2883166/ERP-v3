"""يطبع بصمة هذا الجهاز — ما يُرسَل للمرخِّص لإصدار ترخيص."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from licensing.fingerprint import DEFAULT_THRESHOLD, fingerprint_document


class Command(BaseCommand):
    help = "يطبع بصمة الجهاز (أجزاء مجزَّأة) لإصدار ترخيص أو تجديده."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="إخراج JSON فقط — هذا ما يُرسَل للمرخِّص.")
        parser.add_argument("--threshold", type=int, default=DEFAULT_THRESHOLD, help="عدد الأجزاء المطلوب تطابقها.")

    def handle(self, *args, **options):
        document = fingerprint_document(options["threshold"])
        if options["json"]:
            self.stdout.write(json.dumps(document, ensure_ascii=False))
            return
        parts = document["parts"]
        if not parts:
            self.stderr.write("لم يُقرأ أي جزء من بصمة الجهاز — أبلغ المرخِّص بهذه الحالة.")
            return
        self.stdout.write(f"بصمة الجهاز (العتبة {document['threshold']} من {len(parts)}):")
        for name, value in sorted(parts.items()):
            self.stdout.write(f"  {name:10s} {value}")
        self.stdout.write("")
        self.stdout.write("أرسل الناتج التالي للمرخِّص كما هو:")
        self.stdout.write(json.dumps(document, ensure_ascii=False))
