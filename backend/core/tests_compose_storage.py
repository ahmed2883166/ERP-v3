"""حارس تخزين قاعدة البيانات في Docker.

سبب الوجود: من PostgreSQL 18 صارت `PGDATA` داخل الصورة الرسمية
`/var/lib/postgresql/<الإصدار>/docker`، وصار `VOLUME` هو `/var/lib/postgresql`.
ربط الحجم المسمّى على `/var/lib/postgresql/data` (الطريقة القديمة) يجعل البيانات
تُكتب في حجم مجهول، فتُفتح قاعدة فارغة بعد `docker compose down` ثم `up`.

هذا الاختبار يقرأ ملفي التركيب ويؤكد أن ربط قاعدة البيانات على المسار الصحيح،
فلا تعود المشكلة بصمت في تعديل لاحق. لا يحتاج Docker ولا قاعدة بيانات.
"""

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR).parent
COMPOSE_FILES = ("docker-compose.yml", "docker-compose.cloud.yml")
CORRECT_TARGET = "/var/lib/postgresql"
WRONG_TARGET = "/var/lib/postgresql/data"


def db_volume_targets(path: Path) -> list[str]:
    """مسارات ربط الحجوم في خدمة db — قراءة سطرية بسيطة بلا اعتماد على PyYAML."""
    lines = path.read_text(encoding="utf-8").splitlines()
    targets: list[str] = []
    in_db = False
    in_volumes = False
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 2 and stripped.endswith(":"):
            in_db = stripped == "db:"
            in_volumes = False
            continue
        if not in_db:
            continue
        if indent == 4 and stripped == "volumes:":
            in_volumes = True
            continue
        if in_volumes:
            if indent <= 4:
                in_volumes = False
                continue
            if stripped.startswith("- ") and ":" in stripped:
                targets.append(stripped[2:].split(":", 1)[1].strip().strip('"').strip("'"))
    return targets


class ComposeStorageTests(SimpleTestCase):
    def test_db_volume_mounts_the_postgresql_root(self):
        for name in COMPOSE_FILES:
            with self.subTest(compose=name):
                path = ROOT / name
                self.assertTrue(path.is_file(), f"ملف التركيب غير موجود: {path}")
                targets = db_volume_targets(path)
                self.assertTrue(targets, f"لم أجد أي ربط حجم لخدمة db في {name}")
                self.assertIn(
                    CORRECT_TARGET,
                    targets,
                    f"{name}: ربط قاعدة البيانات لازم يكون على {CORRECT_TARGET} (PGDATA في PostgreSQL 18+ داخل هذا المجلد).",
                )
                self.assertNotIn(
                    WRONG_TARGET,
                    targets,
                    f"{name}: {WRONG_TARGET} هو مسار ما قبل PostgreSQL 18 — البيانات ستضيع مع إعادة إنشاء الحاوية.",
                )

    def test_readme_does_not_promise_the_old_path(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn(
            "pgdata:/var/lib/postgresql/data",
            readme,
            "README يذكر ربط الحجم بالمسار القديم — تصحيحه مطلوب.",
        )
