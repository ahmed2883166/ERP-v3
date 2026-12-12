"""يطبع حالة الترخيص الحالية ومساره وبصمة الجهاز."""

from __future__ import annotations

from django.core.management.base import BaseCommand

from licensing import guard


class Command(BaseCommand):
    help = "يطبع حالة الترخيص: ساري/منتهٍ/بصمة غير مطابقة، والأيام المتبقية."

    def handle(self, *args, **options):
        current = guard.status(force=True)
        self.stdout.write(f"ملف الترخيص: {guard.license_file_path()}")
        self.stdout.write(f"الحالة: {'ساري' if current['ok'] else 'غير ساري'} ({current['reason']})")
        self.stdout.write(f"الرسالة: {current['message']}")
        if current["customer"]:
            self.stdout.write(f"العميل: {current['customer']}")
        if current["expires_on"]:
            self.stdout.write(f"ينتهي: {current['expires_on']} (متبقٍ {current['days_left']} يومًا)")
        if current["required"]:
            self.stdout.write(f"تطابق البصمة: {current['matched']} من {current['required']} مطلوبة")
        if current.get("warning"):
            self.stdout.write(self.style.WARNING(current["warning"]))
        self.stdout.write("")
        self.stdout.write("شهود الوقت (يكشفون رجوع ساعة الجهاز):")
        for witness in current.get("witnesses", []):
            moment = witness.get("moment") or "—"
            self.stdout.write(f"  {witness['name']:14s} {moment}  {witness.get('detail', '')}")
