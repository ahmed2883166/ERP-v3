"""خدمات النواة: إنشاء شركة جديدة بكل بنيتها الافتراضية."""

import calendar
from datetime import date

from django.db import transaction

from .models import Branch, Currency, FiscalYear, Period


def get_or_create_currency(code: str) -> Currency:
    """إرجاع العملة بالكود، أو إنشاؤها بأسماء افتراضية."""
    defaults = {
        "EGP": ("جنيه مصري", "Egyptian Pound", "ج.م"),
        "USD": ("دولار أمريكي", "US Dollar", "$"),
        "SAR": ("ريال سعودي", "Saudi Riyal", "ر.س"),
        "AED": ("درهم إماراتي", "UAE Dirham", "د.إ"),
        "KWD": ("دينار كويتي", "Kuwaiti Dinar", "د.ك"),
        "EUR": ("يورو", "Euro", "€"),
    }
    name_ar, name_en, symbol = defaults.get(code.upper(), (code, code, code))
    currency, _ = Currency.objects.get_or_create(
        code=code.upper(),
        defaults={"name_ar": name_ar, "name_en": name_en, "symbol": symbol},
    )
    return currency


def create_fiscal_year(company, year: int) -> FiscalYear:
    """إنشاء سنة مالية + 12 فترة شهرية."""
    fy, created = FiscalYear.objects.get_or_create(
        company=company,
        name=str(year),
        defaults={"start_date": date(year, 1, 1), "end_date": date(year, 12, 31)},
    )
    if created:
        arabic_months = [
            "يناير",
            "فبراير",
            "مارس",
            "أبريل",
            "مايو",
            "يونيو",
            "يوليو",
            "أغسطس",
            "سبتمبر",
            "أكتوبر",
            "نوفمبر",
            "ديسمبر",
        ]
        for month in range(1, 13):
            last_day = calendar.monthrange(year, month)[1]
            Period.objects.create(
                fiscal_year=fy,
                name=f"{arabic_months[month - 1]} {year}",
                start_date=date(year, month, 1),
                end_date=date(year, month, last_day),
            )
    return fy


@transaction.atomic
def next_number(company, counter_field: str, prefix: str) -> str:
    """رقم متسلسل جديد من عدّاد الشركة (داخل معاملة ذرية)."""
    from .models import Company

    locked = Company.objects.select_for_update().get(pk=company.pk)
    value = getattr(locked, counter_field) + 1
    setattr(locked, counter_field, value)
    locked.save(update_fields=[counter_field])
    return f"{prefix}-{value:05d}"


@transaction.atomic
def create_company_with_setup(
    *, name, currency_code="EGP", tax_number="", phone="", email="", address="", activities=None, country="EG"
):
    """إنشاء شركة + فرع رئيسي + سنة مالية حالية. لا ينشئ دليل الحسابات
    (مسؤولية accounting) ولا يفعّل الموديولات (مسؤولية modules)."""
    from .models import Company

    currency = get_or_create_currency(currency_code)
    company = Company.objects.create(
        name=name,
        tax_number=tax_number,
        phone=phone,
        email=email,
        address=address,
        currency=currency,
        country=country if country in ("EG", "SA") else "EG",
        activities=list(activities or []),
    )
    Branch.objects.create(company=company, name="الفرع الرئيسي", is_main=True)
    create_fiscal_year(company, date.today().year)
    return company
