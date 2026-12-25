"""عينة تجريبية: شركة + موظفون + دورة مرتبات معتمدة، وتوليد عينات القسائم
والملف البنكي من المسارات الحقيقية (نفس ما يفعله المستخدم في الشاشة)."""

import datetime
import os
from decimal import Decimal

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "erp_v3.settings")
django.setup()

from django.test import Client  # noqa: E402

from accounting.services import seed_default_chart  # noqa: E402
from core.models import Branch, User  # noqa: E402
from core.services import create_company_with_setup, create_fiscal_year  # noqa: E402
from hr.models import (  # noqa: E402
    AttendanceRecord,
    Employee,
    EmployeeComponent,
    EmployeeLoan,
    LoanInstallment,
    PayrollComponent,
    PayrollCycle,
    PayrollRuleSet,
)
from hr.services import assign_default_components, seed_company_hr_defaults  # noqa: E402
from modules.services import activate_core_modules  # noqa: E402
from permissions.services import assign_role, seed_default_roles  # noqa: E402

OUT = "/downloads"


def make_iban(country, bban):
    rearranged = bban + country + "00"
    digits = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    return f"{country}{98 - (int(digits) % 97):02d}{bban}"


def main():
    company = create_company_with_setup(name="شركة تجريبية للعرض", currency_code="EGP", country="EG")
    company.tax_number = "512-847-963"
    company.phone = "040-3331234"
    company.address = "شارع الجيش، طنطا، الغربية"
    company.save()
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    seed_company_hr_defaults(company)
    create_fiscal_year(company, 2027)
    main_branch = company.branches.filter(is_main=True).first()
    tanta = Branch.objects.create(company=company, name="فرع طنطا", address="ميدان الساعة، طنطا")

    admin = User.objects.create_user(
        username="sample_admin", password="x", role=User.Role.ADMIN, company=company, branch=main_branch
    )
    assign_role(admin, roles["admin"], company, main_branch)
    approver = User.objects.create_user(
        username="sample_approver", password="x", role=User.Role.ADMIN, company=company, branch=main_branch
    )
    assign_role(approver, roles["admin"], company, main_branch)

    # بدل مواصلات + ساعات إضافية — يظهران كبنود في القسيمة.
    allowance = PayrollComponent.objects.create(
        company=company,
        code="TRANS",
        name_ar="بدل مواصلات",
        kind=PayrollComponent.Kind.EARNING,
        method=PayrollComponent.Method.FIXED,
        default_value=Decimal("800"),
        # خاضع: المادة (١٣) تعفي البدل الذي يقابل مصروفًا فعليًا **بمستندات**؛
        # وبدل مقطوع بلا مستندات دخل خاضع كأي مستحق آخر (م ٩).
        affects_taxable_base=True,
    )
    overtime = PayrollComponent.objects.create(
        company=company,
        code="OT",
        name_ar="ساعات إضافية",
        kind=PayrollComponent.Kind.EARNING,
        method=PayrollComponent.Method.PER_HOUR,
        default_value=Decimal("120"),
        # خاضع: الأجر الإضافي دخل مرتبات بالكتاب الدوري ٦ لسنة ٢٠١٩ صراحةً.
        affects_taxable_base=True,
    )

    def employee(code, name, job, basic, branch, bank=None, insured=True, extra=True):
        emp = Employee.objects.create(
            company=company,
            code=code,
            full_name_ar=name,
            full_name_en="",
            branch=branch,
            hire_date=datetime.date(2025, 3, 1),
            basic_salary=Decimal(basic),
            currency=company.currency,
            is_insured=insured,
            insurance_wage=Decimal(basic),
            payment_method="bank" if bank else "cash",
            bank_name="البنك الأهلي المصري" if bank else "",
            bank_account=bank or "",
            position=None,
        )
        assign_default_components(emp)
        if extra:
            EmployeeComponent.objects.create(
                employee=emp, component=allowance, value=Decimal("800"), effective_from=emp.hire_date
            )
            EmployeeComponent.objects.create(
                employee=emp, component=overtime, value=Decimal("120"), effective_from=emp.hire_date
            )
        return emp

    ahmed = employee(
        "E001", "أحمد محمود عبد الله", "محاسب", "12000", main_branch, make_iban("EG", "0019000500000000026318000")
    )
    sara = employee(
        "E002", "سارة علي حسن", "مسؤول مبيعات", "9000", main_branch, make_iban("EG", "0019001200000000044123000")
    )
    mohamed = employee("E003", "محمد إبراهيم السيد", "فني صيانة", "7000", tanta, None)
    hala = employee("E004", "هالة سمير فؤاد", "سكرتيرة", "8000", tanta, "EG99001900050000000026318000")

    # حضور بأوفرتايم لأحمد وسارة في يناير 2027.
    for day in (4, 5, 6, 7, 11, 12, 13):
        AttendanceRecord.objects.create(
            employee=ahmed,
            work_date=datetime.date(2027, 1, day),
            status=AttendanceRecord.Status.PRESENT,
            worked_hours=Decimal("8"),
            overtime_hours=Decimal("2"),
        )
        AttendanceRecord.objects.create(
            employee=sara,
            work_date=datetime.date(2027, 1, day),
            status=AttendanceRecord.Status.PRESENT,
            worked_hours=Decimal("8"),
            overtime_hours=Decimal("1"),
        )
    for emp in (mohamed, hala):
        for day in range(3, 31):
            date = datetime.date(2027, 1, day)
            if date.weekday() in (4, 5):
                continue
            AttendanceRecord.objects.create(
                employee=emp,
                work_date=date,
                status=AttendanceRecord.Status.PRESENT,
                worked_hours=Decimal("8"),
            )

    # سلفة لسارة: 6000 على 6 أقساط، قسط يناير مستحق.
    loan = EmployeeLoan.objects.create(
        employee=sara,
        company=company,
        reference="SL-2026-014",
        issue_date=datetime.date(2026, 11, 1),
        principal=Decimal("6000"),
        installment_count=6,
        installment_amount=Decimal("1000"),
        outstanding_balance=Decimal("6000"),
    )
    LoanInstallment.objects.create(loan=loan, due_date=datetime.date(2027, 1, 20), amount=Decimal("1000"))

    ruleset = PayrollRuleSet.objects.get(company=company)
    cycle = PayrollCycle.objects.create(
        company=company,
        period_start=datetime.date(2027, 1, 1),
        period_end=datetime.date(2027, 1, 31),
        payment_date=datetime.date(2027, 2, 5),
        rule_set=ruleset,
        created_by=admin,
    )

    client = Client()
    client.force_login(admin)
    for step in ("calculate", "send_to_review"):
        resp = client.post(f"/api/hr/payroll-cycles/{cycle.pk}/{step}/", {}, content_type="application/json")
        print(step, resp.status_code, resp.content[:200])
    client.force_login(approver)
    resp = client.post(f"/api/hr/payroll-cycles/{cycle.pk}/approve/", {}, content_type="application/json")
    print("approve", resp.status_code, resp.content[:200])
    client.force_login(admin)

    html = client.get(f"/api/hr/payroll-cycles/{cycle.pk}/payslips/print/")
    print("print", html.status_code, len(html.content))
    with open(f"{OUT}/payslip_sample.html", "wb") as fh:
        fh.write(html.content)

    xlsx = client.get(f"/api/hr/payroll-cycles/{cycle.pk}/bank-file/?file=xlsx")
    print("xlsx", xlsx.status_code, len(xlsx.content))
    with open(f"{OUT}/bank_transfer_sample.xlsx", "wb") as fh:
        fh.write(xlsx.content)

    csv = client.get(f"/api/hr/payroll-cycles/{cycle.pk}/bank-file/?file=csv")
    print("csv", csv.status_code, len(csv.content))
    with open(f"{OUT}/bank_transfer_sample.csv", "wb") as fh:
        fh.write(csv.content)

    preview = client.get(f"/api/hr/payroll-cycles/{cycle.pk}/bank-file/?file=json")
    print("preview", preview.status_code, preview.json()["count"], len(preview.json()["problems"]))

    payslips = client.get(f"/api/hr/payroll-cycles/{cycle.pk}/payslips/").json()
    for p in payslips["payslips"]:
        print(p["employee"]["code"], p["totals"]["net"], "سلف:", p["loan_remaining"])


main()
