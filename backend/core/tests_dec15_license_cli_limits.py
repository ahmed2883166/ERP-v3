"""أداة إصدار الترخيص: الحدود السالبة تُرفض، والصفر يعني بلا حد."""

from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path

from django.test import SimpleTestCase

_TOOL = Path(__file__).resolve().parents[2] / "build" / "package" / "make_license.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("make_license_under_test", _TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LicenseCliLimitTests(SimpleTestCase):
    def setUp(self):
        self.tool = _load_tool()

    def test_positive_limit_is_accepted(self):
        self.assertEqual(self.tool._non_negative_int("3"), 3)

    def test_zero_means_no_limit(self):
        self.assertEqual(self.tool._non_negative_int("0"), 0)

    def test_negative_limit_is_refused(self):
        with self.assertRaises(argparse.ArgumentTypeError):
            self.tool._non_negative_int("-1")

    def test_cli_refuses_negative_branches_and_users(self):
        for flag in ("--branches", "--users"):
            with self.assertRaises(SystemExit) as caught:
                self.tool.main(
                    [
                        "issue",
                        "--private-key",
                        "/tmp/missing-key.pem",
                        "--customer",
                        "عميل",
                        "--out",
                        "/tmp/license.json",
                        flag,
                        "-1",
                    ]
                )
            self.assertEqual(caught.exception.code, 2, f"{flag} -1 كان لازم يُرفض قبل أي عمل")
