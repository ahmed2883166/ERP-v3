"""اختبارات مفاتيح العملاء (py/erp_client_keys.py) — stdlib unittest.

تُشغَّل: python -m unittest discover -s tools/owner-toolkit/py -p "test_erp_client_keys.py"
"""

import base64
import json
import tempfile
import unittest
from pathlib import Path

import erp_client_keys as keys


class GenerateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.package = self.root / "ERP-Client-X"
        self.package.mkdir()
        self.registry = self.root / "registry.json"

    def _generate(self, customer="شركة النور", **kwargs):
        args = type(
            "Args",
            (),
            {
                "customer": customer,
                "package_dir": str(self.package),
                "registry": str(self.registry),
                "force": kwargs.get("force", False),
            },
        )()
        return keys.command_generate(args)

    def test_generate_writes_key_inside_package_and_registers(self):
        result = self._generate()
        self.assertEqual(result["status"], "created")
        path = keys.package_key_path(self.package)
        self.assertTrue(path.is_file())
        # صلاحية الملف: 0600 على POSIX.
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        text = keys.read_key_file(path)
        self.assertEqual(len(base64.urlsafe_b64decode(text)), 32)
        # السجل يحمل المفتاح نفسه بلا طبعه في المخرجات.
        data = json.loads(self.registry.read_text(encoding="utf-8"))
        self.assertEqual(data["clients"][0]["key"], text)
        self.assertEqual(data["clients"][0]["key_id"], result["key_id"])
        self.assertNotIn(text, json.dumps(result, ensure_ascii=False))

    def test_generate_is_idempotent_without_force(self):
        first = self._generate()
        second = self._generate()
        self.assertEqual(second["status"], "existing")
        self.assertEqual(first["key_id"], second["key_id"])

    def test_generate_with_force_keeps_history(self):
        first = self._generate()
        second = self._generate(force=True)
        self.assertNotEqual(first["key_id"], second["key_id"])
        data = json.loads(self.registry.read_text(encoding="utf-8"))
        entry = data["clients"][0]
        self.assertEqual(len(entry["history"]), 1)
        # المفتاح القديم محفوظ في التاريخ (نسخه القديمة تحتاجه).
        self.assertEqual(keys.key_id(entry["history"][0]["key"]), first["key_id"])

    def test_each_client_gets_a_different_key(self):
        other = self.root / "ERP-Client-Y"
        other.mkdir()
        first = self._generate("شركة أ")
        args = type(
            "Args",
            (),
            {"customer": "شركة ب", "package_dir": str(other), "registry": str(self.registry), "force": False},
        )()
        second = keys.command_generate(args)
        self.assertNotEqual(first["key_id"], second["key_id"])


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.registry = self.root / "registry.json"
        self.key_text = keys.generate_key()
        keys.register_client("شركة النور", self.key_text, path=self.registry)

    def test_export_to_file(self):
        destination = self.root / "flash" / "key.txt"
        result = keys.command_export(
            type("Args", (), {"customer": "شركة النور", "dest": str(destination), "registry": str(self.registry)})()
        )
        self.assertEqual(result["status"], "exported")
        self.assertEqual(keys.read_key_file(destination), self.key_text)
        self.assertEqual(destination.stat().st_mode & 0o777, 0o600)

    def test_export_to_directory_makes_named_file(self):
        folder = self.root / "flash"
        folder.mkdir()
        result = keys.command_export(
            type("Args", (), {"customer": "شركة النور", "dest": str(folder), "registry": str(self.registry)})()
        )
        self.assertTrue(Path(result["path"]).is_file())
        self.assertEqual(keys.read_key_file(result["path"]), self.key_text)

    def test_unknown_client_is_a_clear_error(self):
        with self.assertRaises(keys.ClientKeyError):
            keys.command_export(
                type(
                    "Args",
                    (),
                    {"customer": "شركة غير مسجلة", "dest": str(self.root / "x"), "registry": str(self.registry)},
                )()
            )

    def test_register_from_file_for_old_package(self):
        source = self.root / "old.key"
        keys.write_key_file(source, self.key_text)
        result = keys.command_register(
            type("Args", (), {"customer": "عميل قديم", "key_file": str(source), "registry": str(self.registry)})()
        )
        self.assertEqual(result["status"], "registered")
        listing = keys.command_list(type("Args", (), {"registry": str(self.registry)})())
        customers = {item["customer"] for item in listing["clients"]}
        self.assertIn("عميل قديم", customers)


class ValidationTests(unittest.TestCase):
    def test_rejects_short_key(self):
        with self.assertRaises(keys.ClientKeyError):
            keys.validate_key(base64.urlsafe_b64encode(b"short").decode())

    def test_rejects_non_base64(self):
        with self.assertRaises(keys.ClientKeyError):
            keys.validate_key("not base64 !!")

    def test_registry_is_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.json"
            keys.save_registry({"version": 1, "clients": []}, path)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
