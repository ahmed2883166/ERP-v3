"""Keep permission names used by the UI in sync with the backend registry."""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from modules.registry import REGISTRY
from permissions.services import DEFAULT_ACTIONS, PER_MODULE_ACTIONS

FRONTEND = Path(settings.BASE_DIR).parent / "frontend" / "src"


class FrontendPermissionRegistryTests(SimpleTestCase):
    def test_frontend_permission_checks_use_registered_permissions(self):
        registered = {
            f"{entry['code']}:{action}"
            for entry in REGISTRY
            for action in PER_MODULE_ACTIONS.get(entry["code"], DEFAULT_ACTIONS)
        }
        policy = (FRONTEND / "createPerm.ts").read_text(encoding="utf-8")
        segments = dict(re.findall(r'^\s*"?([\w-]+)"?: "([\w-]+)",$', policy, re.MULTILINE))
        overrides = set(re.findall(r'^\s*"([\w/-]+)": \[', policy, re.MULTILINE))
        unknown = [
            f"createPerm.ts: {segment} derives {module}:create"
            for segment, module in segments.items()
            if f"{module}:create" not in registered
        ]

        for path in sorted(FRONTEND.rglob("*.ts*")):
            if "__tests__" in path.parts or path.name.endswith((".test.ts", ".test.tsx")):
                continue
            source = path.read_text(encoding="utf-8")
            relative = path.relative_to(FRONTEND)
            # Covers literal checks, permission props and path-specific policies.
            for perm in set(re.findall(r"""["']([a-z][a-z0-9_-]*:[a-z][a-z0-9_-]*)["']""", source)) - {"module:action"}:
                if perm not in registered:
                    unknown.append(f"{relative}: {perm}")
            for route in re.findall(r'<CreateLink\b[^>]*\bto="([^"]+)"', source):
                clean = re.split(r"[?#]", route, maxsplit=1)[0].strip("/")
                if clean not in overrides and clean.split("/", 1)[0] not in segments:
                    unknown.append(f"{relative}: {route} has no create permission policy")

        self.assertEqual(sorted(unknown), [], "Frontend permissions must match the backend registry")

    def test_special_create_links_match_the_endpoint_permission(self):
        from django.urls import resolve

        # The frontend policies declare server-required scope separately from the DRF action.
        policies = {
            "purchasing/payments/new": ("/api/purchasing/payments/", False),
            "purchasing/supplier-advances/new": ("/api/purchasing/supplier-advances/", False),
            "contracting/retention-releases/new": ("/api/contracting/subcontractor-retention-releases/", False),
            "treasury/movements/new": ("/api/treasury/transactions/", False),
            "treasury/transfers/new": ("/api/treasury/transfers/", False),
            "treasury/fx/new": ("/api/treasury/fx-transactions/", False),
            "currency/new": ("/api/currency/rates/", True),
            "tax/tax-codes/new": ("/api/tax/tax-codes/", True),
            "tax/vat-return/new": ("/api/tax/vat-returns/", True),
            "integrations/zakat/new": ("/api/integrations/zakat-returns/", False),
            "price-lists/new": ("/api/price_lists/price-lists/", True),
            "cost-centers/new": ("/api/cost_centers/cost-centers/", True),
            "cash_commitments/new": ("/api/cash_commitments/commitments/", True),
        }
        source = (FRONTEND / "createPerm.ts").read_text(encoding="utf-8")
        frontend = dict(re.findall(r'^\s*"([\w/-]+)": \[([^\]]+)\],', source, re.MULTILINE))
        self.assertEqual(set(frontend), set(policies))
        for route, (endpoint, all_branches) in policies.items():
            with self.subTest(route=route, endpoint=endpoint):
                callback = resolve(endpoint).func
                action = callback.actions["post"]
                server = [":".join(callback.cls.permission_map[action])]
                if all_branches:
                    server.append("core:branch_all")
                self.assertEqual(re.findall(r'"([^"]+)"', frontend[route]), server)
