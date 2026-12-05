"""اختبار حمل بسيط لأحر 5 نقاط نهاية — عميل اختبار Django (بلا خادم).

الاستخدام (من backend/، وقاعدة البيانات موجودة):
    DEBUG=true DATABASE_URL=postgres://erp:erp_dev_local@localhost:5432/erp_v3_bundle_c \
        python scripts/load_test.py [--requests 20]

يبني شركة مزروعة (دليل حسابات + 30 منتجًا + 20 فاتورة مبيعات + قيودها)
ثم يضرب كل نقطة نهاية N مرة ويطبع الوسيط والأقصى لكل نقطة. الأرقام
المقاسة تُسجَّل في README — لا أرقام مخترعة.
"""

import argparse
import statistics
import sys
import time
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "erp_v3.settings")

import django  # noqa: E402

django.setup()

from django.test import Client  # noqa: E402
from rest_framework.authtoken.models import Token  # noqa: E402

from accounting.services import get_account, post_journal, seed_default_chart  # noqa: E402
from core.models import User  # noqa: E402
from core.services import create_company_with_setup  # noqa: E402
from modules.services import activate_activity, activate_core_modules  # noqa: E402
from permissions.services import assign_role, seed_default_roles  # noqa: E402
from retail.models import Product, SalesInvoice, SalesInvoiceLine  # noqa: E402


def seed():
    company = create_company_with_setup(name="شركة اختبار الحمل")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=f"loadtest-{int(time.time())}",
        password="loadtest-pass",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    token = Token.objects.create(user=user)

    cash = get_account(company, "1000")
    revenue = get_account(company, "4000")
    # 30 منتجًا + 20 فاتورة مبيعات مرحّلة (قيودها تمر من post_journal).
    products = []
    for i in range(30):
        products.append(
            Product.objects.create(
                company=company,
                name=f"منتج {i}",
                sku=f"SKU-{i:03d}",
                sale_price=Decimal("100"),
                purchase_price=Decimal("60"),
            )
        )
    for i in range(20):
        post_journal(
            company=company,
            entry_date=date(2026, 11, 10 + (i % 15)),
            description=f"قيد حمل {i}",
            lines=[
                {"account": cash, "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": revenue, "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
        )
    for i in range(10):
        inv = SalesInvoice.objects.create(
            company=company,
            branch=branch,
            number=f"INV-{i:04d}",
            invoice_date=date(2026, 11, 20),
            status=SalesInvoice.Status.DRAFT,
            total=Decimal("200"),
            subtotal=Decimal("200"),
            created_by=user,
        )
        SalesInvoiceLine.objects.create(
            invoice=inv,
            product=products[i],
            quantity=Decimal("2"),
            unit_price=Decimal("100"),
        )
    return company, token.key


def hammer(client, label, url, n):
    times = []
    for _ in range(n):
        start = time.perf_counter()
        resp = client.get(url)
        times.append(time.perf_counter() - start)
        assert resp.status_code == 200, f"{label}: HTTP {resp.status_code} — {resp.content[:200]}"
    times.sort()
    print(
        f"{label:28s} n={n:3d}  median={statistics.median(times) * 1000:7.1f} ms  "
        f"p95={times[int(n * 0.95) - 1] * 1000:7.1f} ms  max={times[-1] * 1000:7.1f} ms"
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--requests", type=int, default=20)
    args = parser.parse_args()

    company, token = seed()
    client = Client(HTTP_AUTHORIZATION=f"Token {token}")
    cid = company.pk
    print(f"شركة مزروعة: id={cid} — {args.requests} طلبًا لكل نقطة نهاية")
    hammer(client, "trial-balance", f"/api/accounting/trial-balance/?company={cid}", args.requests)
    hammer(client, "ar-aging", f"/api/reports/ar-aging/?company={cid}", args.requests)
    hammer(client, "alerts (dashboard)", f"/api/alerts/list/?company={cid}", args.requests)
    hammer(client, "invoices list", f"/api/retail/invoices/?company={cid}", args.requests)
    hammer(client, "stock list", f"/api/retail/stock/?company={cid}", args.requests)


if __name__ == "__main__":
    main()
