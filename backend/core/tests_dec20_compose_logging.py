"""بند ١٤٢: سجلات Docker بلا تدوير تملأ قرص السيرفر.

كل خدمة في ملفي compose كانت تُشغَّل بمشغّل السجل الافتراضي (`json-file`)
بلا `max-size` ولا `max-file`: سجل الحاوية ينمو بلا سقف حتى يمتلئ القرص،
فتتوقف القاعدة والبرنامج معًا، والنسخ الاحتياطية تفشل لأنها لا تجد مكانًا
تكتب فيه. الإصلاح إعدادات تدوير لكل خدمة، لا في `daemon.json` (لا نتحكم
في مضيف العميل).

تستات نصية على الملفين: لا Docker في بيئة التطوير، فالتحقق الحقيقي يحتاج
تشغيلًا على سيرفر.
"""

from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2]
FILES = {
    "LAN": ROOT / "docker-compose.yml",
    "CLOUD": ROOT / "docker-compose.cloud.yml",
}
REQUIRED_OPTIONS = ("max-size", "max-file")


def service_blocks(path: Path) -> dict[str, str]:
    """اسم كل خدمة ونصّ جسمها (تحليل بالإزاحة، بلا مكتبة YAML)."""
    services: dict[str, list[str]] = {}
    current = None
    in_services = False
    for raw in path.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if raw.rstrip() == "services:":
            in_services = True
            continue
        if in_services and raw[:1] not in (" ", ""):
            in_services = False
            current = None
        if not in_services:
            continue
        if len(raw) - len(raw.lstrip()) == 2 and raw.rstrip().endswith(":"):
            current = raw.strip()[:-1]
            services[current] = []
            continue
        if current:
            services[current].append(raw)
    return {name: "\n".join(body) for name, body in services.items()}


class DockerLogRotationTests(SimpleTestCase):
    def test_every_service_rotates_its_log(self):
        for label, path in FILES.items():
            blocks = service_blocks(path)
            self.assertTrue(blocks, f"{label}: لم تُقرأ أي خدمة من {path.name}")
            for name, body in blocks.items():
                with self.subTest(file=label, service=name):
                    self.assertIn("logging:", body, f"{label}/{name}: بلا إعداد سجل")
                    self.assertIn("driver:", body, f"{label}/{name}: بلا مشغّل سجل صريح")

    def test_rotation_limits_are_set(self):
        for label, path in FILES.items():
            for name, body in service_blocks(path).items():
                for option in REQUIRED_OPTIONS:
                    with self.subTest(file=label, service=name, option=option):
                        self.assertIn(option + ":", body, f"{label}/{name}: {option} غير مضبوط")

    def test_rotation_limits_are_not_unlimited(self):
        """الغياب الأخطر: قيمة صفر أو سالبة تُلغي التدوير وتُبقي السجل ينمو."""
        for label, path in FILES.items():
            for name, body in service_blocks(path).items():
                for line in body.splitlines():
                    text = line.strip()
                    if text.startswith(("max-size:", "max-file:")):
                        value = text.split(":", 1)[1].strip().strip('"').strip("'")
                        self.assertNotIn(value.lower(), {"0", "0m", "0g", "unlimited", ""}, f"{label}/{name}: {text}")
