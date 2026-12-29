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

    def test_all_create_links_match_the_post_endpoint_permission(self):
        from django.urls import resolve

        # The mapping pairs UI routes with what the form actually submits.
        # "all_branches" is separate because some views apply it after the DRF check.
        all_branches = {
            "cash_commitments/new",
            "cost-centers/new",
            "currency/new",
            "hr/job-grades/new",
            "hr/job-positions/new",
            "hr/payroll/new",
            "hr/rules/new",
            "price-lists/new",
            "tax/tax-codes/new",
            "tax/vat-return/new",
        }
        endpoints = {
            "accruals/new": "/api/accruals/accruals/",
            "approvals/requests/new": "/api/approvals/requests/",
            "assets/insurance-claims/new": "/api/assets/insurance-claims/",
            "assets/movements/new": "/api/assets/movements/",
            "assets/physical-counts/new": "/api/assets/physical-inventories/",
            "assets/register/new": "/api/assets/assets/",
            "cash_commitments/new": "/api/cash_commitments/commitments/",
            "cheques/new": "/api/cheques/cheques/",
            "contracting/billings/new": "/api/contracting/billings/",
            "contracting/boq/new": "/api/contracting/boq-items/",
            "contracting/contracts/new": "/api/contracting/contracts/",
            "contracting/expenses/new": "/api/contracting/direct-expenses/",
            "contracting/material-issues/new": "/api/contracting/material-issues/",
            "contracting/material-losses/new": "/api/contracting/material-losses/",
            "contracting/resource-costs/new": "/api/contracting/project-resource-costs/",
            "contracting/projects/new": "/api/contracting/projects/",
            "contracting/retention-releases/new": "/api/contracting/subcontractor-retention-releases/",
            "contracting/sub-certificates/new": "/api/contracting/subcontractor-certificates/",
            "contracting/sub-contracts/new": "/api/contracting/subcontractor-contracts/",
            "contracting/sub-payments/new": "/api/contracting/subcontractor-payments/",
            "contracting/subcontractors/new": "/api/contracting/subcontractors/",
            "cost-centers/new": "/api/cost_centers/cost-centers/",
            "accounting/journals/new": "/api/accounting/journals/",
            "currency/new": "/api/currency/rates/",
            "custody/new": "/api/custody/custodies/",
            "hr/attendance/new": "/api/hr/attendance/",
            "hr/bonus-runs/new": "/api/hr/bonus-runs/",
            "hr/business-trips/new": "/api/hr/business-trips/",
            "hr/departments/new": "/api/hr/departments/",
            # شاشة الجزاءات: المسار بيحفظ على سجل الجزاءات مباشرة.
            "hr/disciplinary/new": "/api/hr/employee-disciplinary/",
            "hr/employees/new": "/api/hr/employees/",
            "hr/end-of-service/new": "/api/hr/eos-settlements/",
            "hr/job-grades/new": "/api/hr/job-grades/",
            "hr/job-positions/new": "/api/hr/job-positions/",
            "hr/leave/new": "/api/hr/leave-requests/",
            "hr/loans/new": "/api/hr/employee-loans/",
            "hr/payroll-components/new": "/api/hr/payroll-components/",
            "hr/payroll/new": "/api/hr/payroll-cycles/",
            "hr/recruitment/new": "/api/hr/recruitment-requests/",
            "hr/rules/new": "/api/hr/payroll-rule-sets/",
            "hr/salary-increases/new": "/api/hr/salary-increase-decisions/",
            "contracting/penalty-settlements/new": "/api/contracting/contract-penalty-settlements/",
            "hr/settlements/new": "/api/hr/payroll-liability-settlements/",
            "hr/insurance-settlements/new": "/api/hr/insurance-settlements/",
            "integrations/zakat/new": "/api/integrations/zakat-returns/",
            "logistics/waybills/new": "/api/logistics/waybills/",
            "medical/appointments/new": "/api/medical/appointments/",
            "medical/patients/new": "/api/medical/patients/",
            "medical/visits/new": "/api/medical/visits/",
            "permissions/roles/new": "/api/permissions/roles/",
            "petty_cash/new": "/api/petty_cash/funds/",
            "prepaid/new": "/api/accruals/prepayments/",
            "price-lists/new": "/api/price_lists/price-lists/",
            "procurement/customer-refunds/new": "/api/procurement/customer-refunds/",
            "procurement/landed-costs/new": "/api/procurement/landed-costs/",
            "procurement/requisitions/new": "/api/procurement/requisitions/",
            "procurement/service-acceptances/new": "/api/procurement/service-acceptances/",
            "procurement/supplier-refunds/new": "/api/procurement/supplier-refunds/",
            "purchasing/branch-policies/new": "/api/purchasing/branch-purchase-policies/",
            "purchasing/goods-receipts/new": "/api/purchasing/goods-receipts/",
            "foreigntrade/lcs/new": "/api/foreigntrade/letters-of-credit/",
            "foreigntrade/shipments/new": "/api/foreigntrade/shipments/",
            "purchasing/invoices/new": "/api/purchasing/invoices/",
            "purchasing/orders/new": "/api/purchasing/orders/",
            "purchasing/exchanges/new": "/api/purchasing/exchanges/",
            "purchasing/payments/new": "/api/purchasing/payments/",
            "purchasing/returns/new": "/api/purchasing/returns/",
            "purchasing/rfqs/new": "/api/purchasing/rfqs/",
            "purchasing/supplier-advances/new": "/api/purchasing/supplier-advances/",
            "reconciliation/new": "/api/reconciliation/reconciliations/",
            "restaurant/orders/new": "/api/restaurant/orders/",
            "retail/adjustments/new": "/api/retail/adjustments/",
            "retail/customer-advances/new": "/api/retail/customer-advances/",
            "retail/delivery-notes/new": "/api/retail/delivery-notes/",
            "retail/exchanges/new": "/api/retail/exchanges/",
            "retail/invoices/new": "/api/retail/invoices/",
            "retail/nrv-assessments/new": "/api/retail/nrv-assessments/",
            "retail/orders/new": "/api/retail/orders/",
            "retail/products/new": "/api/retail/products/",
            "retail/quotations/new": "/api/retail/quotations/",
            "retail/receipts/new": "/api/retail/customer-receipts/",
            "retail/returns/new": "/api/retail/returns/",
            "retail/stock-counts/new": "/api/retail/stock-counts/",
            "retail/transfers/new": "/api/retail/transfers/",
            "services/contracts/new": "/api/services/contracts/",
            "services/orders/new": "/api/services/orders/",
            "tax/tax-codes/new": "/api/tax/tax-codes/",
            "tax/vat-return/new": "/api/tax/vat-returns/",
            "treasury/accounts/new": "/api/treasury/accounts/",
            "treasury/fx/new": "/api/treasury/fx-transactions/",
            "treasury/movements/new": "/api/treasury/transactions/",
            "treasury/transfers/new": "/api/treasury/transfers/",
            "warehouses/transfers/new": "/api/warehouses/transfers/",
            "warehouses/warehouses/new": "/api/warehouses/warehouses/",
        }
        policies = (FRONTEND / "createPerm.ts").read_text(encoding="utf-8")
        segments = dict(re.findall(r'^\s*"?([\w-]+)"?: "([\w-]+)",$', policies, re.MULTILINE))
        overrides = dict(re.findall(r'^\s*"([\w/-]+)": \[([^\]]+)\],', policies, re.MULTILINE))
        routes = {
            route.strip("/")
            for page in FRONTEND.rglob("*.tsx")
            if "__tests__" not in page.parts and not page.name.endswith(".test.tsx")
            for route in re.findall(r'<CreateLink\b[^>]*\bto="([^"]+)"', page.read_text(encoding="utf-8"))
        }
        self.assertEqual(routes, set(endpoints))
        self.assertLessEqual(set(overrides), routes)
        for route, endpoint in endpoints.items():
            with self.subTest(route=route, endpoint=endpoint):
                callback = resolve(endpoint).func
                action = callback.actions["post"]
                pairs = callback.cls.permission_map[action]
                # زوج واحد (module, action) أو بدائل either(...) — يُقارَن
                # كل بديل باسمه المركّب، والواجهة لازم تطابق المجموعة نفسها.
                server = [":".join(pair) for pair in ((pairs,) if isinstance(pairs[0], str) else pairs)]
                if route in all_branches:
                    server.append("core:branch_all")
                if route in overrides:
                    frontend = re.findall(r'"([^"]+)"', overrides[route])
                else:
                    frontend = [f"{segments[route.split('/', 1)[0]]}:create"]
                self.assertEqual(frontend, server)

    def test_trade_document_action_column_grants(self):
        from django.urls import resolve

        from printing.documents import DOCUMENTS

        for module, names in {
            "retail": ("sales_invoice", "sales_quotation", "sales_order", "sales_return"),
            "purchasing": ("purchase_invoice",),
        }.items():
            callback = resolve(f"/api/{module}/invoices/1/").func
            self.assertEqual(callback.cls.permission_map[callback.actions["get"]], (module, "view"))
            self.assertEqual(callback.cls.permission_map[callback.actions["delete"]], (module, "delete"))
            for name in names:
                with self.subTest(document=name):
                    self.assertEqual(DOCUMENTS[name].permission, (module, "view"))

    def test_generic_crud_screens_use_distinct_grants_for_all_write_methods(self):
        from django.urls import resolve

        source = (FRONTEND / "pages" / "Stubs.tsx").read_text(encoding="utf-8")
        stubs = re.findall(r'<Stub\s+[^>]*?endpoint="([^"]+)"(.*?)fields=', source, re.DOTALL)
        self.assertTrue(stubs)
        for endpoint, props in stubs:
            declared = dict(re.findall(r'(create|edit|delete)Perm="([^"]+)"', props))
            for method, prop in (("post", "create"), ("patch", "edit"), ("delete", "delete")):
                with self.subTest(endpoint=endpoint, method=method):
                    callback = resolve(f"/api{endpoint}" + ("" if method == "post" else "1/")).func
                    self.assertEqual(
                        declared.get(prop), ":".join(callback.cls.permission_map[callback.actions[method]])
                    )
            self.assertEqual("requireAllBranches" in props, endpoint == "/restaurant/menu-items/")
