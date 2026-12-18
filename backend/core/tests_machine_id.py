"""معرّف الجهاز من نظام التشغيل لا من متغير بيئة (البند ٥ من المراجعة).

الترخيص المرتبط بجهاز كان يقارن `ERP_MACHINE_ID` فقط، ومن ينسخ الترخيص إلى
جهاز آخر ينسخ معه المتغير فيمرّ. هنا: المصدر هو الجهاز، والمتغير تجاوز
للاختبارات وأداة المالك، ويُتجاهل تمامًا داخل حزمة عميل.
"""

import os
import sys
import types
from unittest import mock

from django.test import SimpleTestCase, override_settings

from core import license_gate
from core import machine_id as machine_source


class OsMachineIdTests(SimpleTestCase):
    def test_linux_reads_machine_id_file(self):
        with mock.patch.object(machine_source, "_linux_machine_id", return_value="abc-123"):
            self.assertEqual(machine_source.os_machine_id(), "abc-123")

    def test_windows_reads_machine_guid_from_the_registry(self):
        fake = types.SimpleNamespace(
            HKEY_LOCAL_MACHINE=object(),
            OpenKey=lambda root, path: mock.MagicMock(__enter__=lambda s: s, __exit__=lambda *a: None),
            QueryValueEx=lambda key, name: ("GUID-42", 1),
        )
        with mock.patch.dict(sys.modules, {"winreg": fake}):
            with mock.patch.object(sys, "platform", "win32"):
                self.assertEqual(machine_source.os_machine_id(), "GUID-42")

    def test_windows_without_the_key_returns_empty(self):
        fake = types.SimpleNamespace(
            HKEY_LOCAL_MACHINE=object(),
            OpenKey=mock.Mock(side_effect=OSError),
            QueryValueEx=mock.Mock(),
        )
        with mock.patch.dict(sys.modules, {"winreg": fake}):
            with mock.patch.object(sys, "platform", "win32"):
                self.assertEqual(machine_source.os_machine_id(), "")

    def test_os_value_wins_over_the_environment(self):
        with mock.patch.object(machine_source, "os_machine_id", return_value="from-os"):
            with mock.patch.dict(os.environ, {"ERP_MACHINE_ID": "from-env"}):
                self.assertEqual(machine_source.resolve_machine_id(), "from-os")

    def test_environment_is_a_fallback_when_the_os_gives_nothing(self):
        with mock.patch.object(machine_source, "os_machine_id", return_value=""):
            with mock.patch.dict(os.environ, {"ERP_MACHINE_ID": "from-env"}):
                self.assertEqual(machine_source.resolve_machine_id(), "from-env")
                self.assertEqual(machine_source.resolve_machine_id(allow_env=False), "")


class GateMachineIdTests(SimpleTestCase):
    def test_client_package_ignores_the_environment(self):
        with mock.patch.object(machine_source, "os_machine_id", return_value=""):
            with mock.patch.dict(
                os.environ, {"ERP_MACHINE_ID": "copied-to-another-machine", "ERP_CLIENT_PACKAGE": "1"}
            ):
                self.assertEqual(license_gate.machine_id(), "")

    def test_owner_machine_can_still_override(self):
        with mock.patch.object(machine_source, "os_machine_id", return_value=""):
            env = {"ERP_MACHINE_ID": "owner-override"}
            with mock.patch.dict(os.environ, env):
                os.environ.pop("ERP_CLIENT_PACKAGE", None)
                self.assertEqual(license_gate.machine_id(), "owner-override")

    @override_settings(LICENSE_MACHINE_ID="from-settings")
    def test_settings_value_is_the_last_resort(self):
        with mock.patch.object(machine_source, "os_machine_id", return_value=""):
            with mock.patch.dict(os.environ):
                os.environ.pop("ERP_MACHINE_ID", None)
                os.environ.pop("ERP_CLIENT_PACKAGE", None)
                self.assertEqual(license_gate.machine_id(), "from-settings")
