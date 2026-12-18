"""Static deployment contract; no service launch or credentials required."""

import re
from pathlib import Path
from unittest import skipUnless

from django.test import SimpleTestCase


COMPOSE_PATH = Path(__file__).resolve().parents[2] / "docker-compose.yml"


@skipUnless(COMPOSE_PATH.is_file(), "Docker Compose source is not part of the backend runtime image")
class LanComposeDefaultsTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.compose = COMPOSE_PATH.read_text(encoding="utf-8")

    def _value(self, name):
        return re.search(rf"^      {name}: (.+)$", self.compose, re.MULTILINE).group(1).strip('"')

    def test_lan_has_no_debug_or_known_secret_fallback(self):
        self.assertEqual(self._value("DEBUG"), "false")
        self.assertEqual(self._value("SECRET_KEY"), "${SECRET_KEY:-}")
        self.assertTrue(self._value("POSTGRES_PASSWORD").startswith("${POSTGRES_PASSWORD:?"))

    def test_lan_uses_local_hosts_secure_cookies_and_loopback_binding_by_default(self):
        self.assertEqual(self._value("ALLOWED_HOSTS"), "localhost,127.0.0.1,${LAN_ALLOWED_HOSTS:-}")
        self.assertEqual(self._value("SECURE_COOKIES"), "${LAN_SECURE_COOKIES:-true}")
        self.assertIn('"${LAN_WEB_BIND:-127.0.0.1}:80:80"', self.compose)
