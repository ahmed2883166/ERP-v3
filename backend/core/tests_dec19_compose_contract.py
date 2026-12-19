"""عقد ملفي compose: الحجوم الدائمة، تمرير الأسرار، وإعادة التشغيل.

هذه تستات نصية على الملفين، **ولا تدّعي أن حاوية شُغّلت**: لا Docker في بيئة
الوكيل. إعادة إنشاء الحاوية مع `media` و`client_license` لم تُجرَّب فعليًا؛
الذي أُثبت هنا أن الربط والتمرير مكتوبان في الملفين كما يجب.
"""

from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parents[2]
LAN = ROOT / "docker-compose.yml"
CLOUD = ROOT / "docker-compose.cloud.yml"
FILES = {"LAN": LAN, "CLOUD": CLOUD}

SECRET_KEYS = (
    "FIELD_ENCRYPTION_KEY",
    "LICENSE_ENFORCEMENT",
    "ERP_LICENSE_FILE",
    "ERP_MACHINE_ID",
    "EMAIL_HOST",
    "EMAIL_PORT",
    "EMAIL_HOST_USER",
    "EMAIL_HOST_PASSWORD",
    "EMAIL_USE_TLS",
    "DEFAULT_FROM_EMAIL",
)


def _parse(path: Path) -> tuple[dict[str, str], list[str]]:
    """(خدمات → نصّ جسمها، الحجوم المعلنة) — تحليل بالإزاحة بلا مكتبة YAML.

    PyYAML ليس في متطلبات التشغيل ولا في متطلبات CI، فلا يُستورد هنا.
    """
    services: dict[str, list[str]] = {}
    volumes: list[str] = []
    current: str | None = None
    in_services = in_volumes = False
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split(" #")[0] if " #" in raw else raw
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if indent == 0:
            in_services = stripped.startswith("services:")
            in_volumes = stripped.startswith("volumes:")
            current = None
            continue
        if in_services and indent == 2 and stripped.endswith(":"):
            current = stripped[:-1]
            services[current] = []
            continue
        if in_services and current is not None:
            services[current].append(stripped)
        elif in_volumes and indent == 2:
            volumes.append(stripped.rstrip(":"))
    return {name: "\n".join(body) for name, body in services.items()}, volumes


class ComposeContractTests(SimpleTestCase):
    def test_both_files_parse_into_the_three_services(self):
        for label, path in FILES.items():
            services, _ = _parse(path)
            self.assertEqual(set(services), {"db", "backend", "web"}, label)

    def test_every_service_restarts_unless_stopped(self):
        """بند ٤: بلا restart، أعادة تشغيل السيرفر تترك الحاويات ميتة."""
        for label, path in FILES.items():
            services, _ = _parse(path)
            for name, body in services.items():
                self.assertIn("restart: unless-stopped", body, f"{label}/{name}")

    def test_backend_keeps_media_in_a_named_volume(self):
        """بند ٢: بلا حجم، المرفقات تُمسح مع كل إعادة إنشاء للحاوية."""
        for label, path in FILES.items():
            services, volumes = _parse(path)
            self.assertIn("- media:/app/media", services["backend"], label)
            self.assertIn("media", volumes, label)

    def test_signed_license_lives_in_a_named_volume(self):
        """بند ١: الترخيص داخل حجم دائم — لا يضيع مع إعادة الإنشاء."""
        for label, path in FILES.items():
            services, volumes = _parse(path)
            self.assertIn("- client_license:/app/client-license", services["backend"], label)
            self.assertIn("client_license", volumes, label)
            self.assertIn("ERP_LICENSE_FILE: /app/client-license/license.json", services["backend"], label)

    def test_database_data_stays_in_its_volume(self):
        for label, path in FILES.items():
            services, volumes = _parse(path)
            self.assertIn("- pgdata:/var/lib/postgresql", services["db"], label)
            self.assertIn("pgdata", volumes, label)

    def test_backend_receives_the_env_keys_explicitly(self):
        """بند ٣: ما لا يُمرَّر في compose لا يصل الحاوية."""
        for label, path in FILES.items():
            services, _ = _parse(path)
            for key in SECRET_KEYS:
                self.assertIn(f"{key}:", services["backend"], f"{label}: {key}")

    def test_cloud_passes_field_key_and_license_switch(self):
        services, _ = _parse(CLOUD)
        backend = services["backend"]
        self.assertIn("FIELD_ENCRYPTION_KEY: ${FIELD_ENCRYPTION_KEY:-}", backend)
        self.assertIn("LICENSE_ENFORCEMENT: ${LICENSE_ENFORCEMENT:-on}", backend)
        self.assertIn("ERP_MACHINE_ID: ${ERP_MACHINE_ID:-}", backend)

    def test_healthcheck_points_at_the_health_endpoint(self):
        """بند ١: الفحص الذي يفرّق الترخيص من العطل هو ما تقرأه الحاوية."""
        for label, path in FILES.items():
            services, _ = _parse(path)
            self.assertIn("healthcheck:", services["backend"], label)
            self.assertIn("/api/health/", services["backend"], label)

    def test_no_secret_is_hardcoded(self):
        for label, path in FILES.items():
            text = path.read_text(encoding="utf-8")
            for needle in ("FIELD_ENCRYPTION_KEY: erp", "POSTGRES_PASSWORD: erp\n", "SECRET_KEY: erp"):
                self.assertNotIn(needle, text, label)
