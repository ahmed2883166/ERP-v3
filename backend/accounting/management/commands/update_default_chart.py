"""تحديث الدليل الافتراضي وفئات الأصول للشركات القائمة.

المشكلة التي يحلها: ``seed_default_chart`` تُنادى مرة واحدة وقت إنشاء الشركة،
فأي حساب يُضاف للقالب بعدها (مثل 1410 مجمع الإهلاك و6400 مصروف الإهلاك
و6401 خسائر الاستبعاد) لا يصل شركة أُنشئت قبله. وفئات الأصول تُبذر من شاشة
الفئات بحسابات «الموجود وقتها» فقط، فتبقى الفئات القديمة بلا ربط ويرفض
قيد الإهلاك.

ما يفعله الأمر — ولا شيء غيره:

1. يضيف الحسابات الغائبة من قالب الدليل فقط.
2. ``seed_asset_categories(company)``: ينشئ فئات الأصول السبع الغائبة فقط.
3. يربط كل حقل حساب ناقص في الفئة بالحساب القياسي الذي صار موجودًا.
4. يربط حقلي مخصص الإجازات الفارغين بحسابيهما القياسيين فقط.

ما لا يفعله: لا يحذف حسابًا، ولا يغيّر اسمًا أو كودًا، ولا يمسّ ربطًا اختاره
المستخدم بنفسه، ولا يكتب على فئة ترث حسابها من فئة أعلى (الربط الموروث
فعّال، وكتابة حساب قياسي عليه كانت ستغيّر الحساب الفعلي للأصل).

التشغيل الافتراضي معاينة بلا كتابة. التنفيذ بـ``--apply``::

    python manage.py update_default_chart                     # معاينة كل الشركات
    python manage.py update_default_chart --company 3         # معاينة شركة واحدة
    python manage.py update_default_chart --company 3 --apply # تنفيذ

إعادة التشغيل بعد التنفيذ لا تجد شيئًا تضيفه، فلا تكتب.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounting.models import AccountingSettings, ChartOfAccount
from accounting.services import (
    ACCOUNT_SETTING_LABELS,
    DEFAULT_CHART,
    LEAVE_PROVISION_DEFAULT_CODES,
    seed_missing_chart_accounts,
)
from assets.models import AssetCategory
from assets.services import (
    ASSET_ACCOUNT_FIELDS,
    ASSET_ACCOUNT_LABELS,
    ASSET_STANDARD_ACCOUNT_CODES,
    DEFAULT_CATEGORIES,
    inherited_asset_accounts,
    seed_asset_categories,
)
from core.models import Company


def _leave_provision_links(company, added_codes=()):
    """Use one eligibility check for the preview and the actual links."""
    default_codes = LEAVE_PROVISION_DEFAULT_CODES
    settings = AccountingSettings.objects.filter(company=company).first()
    candidates = ChartOfAccount.objects.filter(company=company, code__in=default_codes.values())
    accounts = {account.code: account for account in candidates}
    template = {code: (name, kind) for code, name, kind in DEFAULT_CHART if code in default_codes.values()}
    links, skipped, kept = [], [], 0
    for field, code in default_codes.items():
        if settings is not None and getattr(settings, f"{field}_id") is not None:
            kept += 1
            continue
        account = accounts.get(code)
        if account is not None and account.is_active and (account.name_ar, account.kind) == template[code]:
            links.append((field, code, account.pk))
        elif account is None and code in added_codes:
            links.append((field, code, None))
        else:
            skipped.append((field, code))
    return links, skipped, kept


def build_plan(company):
    """خطة الشركة: ما سيُضاف ويُربط، وما سيُترك كما هو — بلا أي كتابة.

    الخطة تُحسب على الحالة **بعد** البذر: الحسابات التي ستُضاف الآن تُحسب
    موجودة، لأن الربط يجري بعدها في نفس التشغيل — فتقرير المعاينة يطابق
    ما سينفّذه ``--apply`` بالحرف.
    """
    existing_codes = set(ChartOfAccount.objects.filter(company=company).values_list("code", flat=True))
    # نفس مصدر ``seed_missing_chart_accounts`` بالحرف: بلد له حزمة يُبذر من
    # حزمته لا من القالب العام. حساب في القالب وغير موجود في الحزمة كان
    # يظهر في المعاينة «سيُضاف» ثم لا يُضاف في التنفيذ — معاينة تخالف الواقع.
    from countries.services import chart_for_seed

    accounts_to_add = [
        (code, name_ar) for code, name_ar, _kind in chart_for_seed(company.country) if code not in existing_codes
    ]

    category_codes = [code for code, _name in DEFAULT_CATEGORIES]
    existing_category_codes = set(
        AssetCategory.objects.filter(company=company, code__in=category_codes).values_list("code", flat=True)
    )
    categories_to_create = [code for code in category_codes if code not in existing_category_codes]

    # الحساب القياسي «موجود» بعد البذر: إما في الدليل الآن، وإما من ضمن ما سيُضاف.
    added_codes = {code for code, _name in accounts_to_add}
    wanted_codes = set(ASSET_STANDARD_ACCOUNT_CODES.values())
    available_after = (existing_codes & wanted_codes) | added_codes

    links = []
    kept_manual = 0
    inherited_kept = 0
    missing_standard = []
    for category in AssetCategory.objects.filter(company=company).order_by("code"):
        inherited = inherited_asset_accounts(category)
        for field in ASSET_ACCOUNT_FIELDS:
            if getattr(category, f"{field}_id", None) is not None:
                kept_manual += 1
                continue
            if field in inherited:
                # الربط الموروث من فئة أعلى فعّال بالفعل — تركه كما هو.
                inherited_kept += 1
                continue
            account_code = ASSET_STANDARD_ACCOUNT_CODES[field]
            if account_code not in available_after:
                # لا حساب قياسي ولا سيُضاف (حالة نظرية: القالب لا يحتويه).
                missing_standard.append((category.code, field))
                continue
            links.append((category.code, field, account_code))

    settings_links, settings_skipped, settings_kept = _leave_provision_links(company, added_codes)
    return {
        "accounts_to_add": accounts_to_add,
        "categories_to_create": categories_to_create,
        "links": links,
        "settings_links": settings_links,
        "settings_skipped": settings_skipped,
        "kept_manual": kept_manual + settings_kept,
        "inherited_kept": inherited_kept,
        "missing_standard": missing_standard,
    }


def apply_plan(company):
    """تنفيذ البذر والربط، وإرجاع ما تم فعلًا (لا ما كانت الخطة تقوله)."""
    with transaction.atomic():
        # نفس قفل seed_asset_categories: بذران متزامنان كانا يصطدمان بقيد
        # unique_together (company, code) فيرد أحدهما 500.
        Company.objects.select_for_update().filter(pk=company.pk).first()
        before = set(ChartOfAccount.objects.filter(company=company).values_list("code", flat=True))
        seed_missing_chart_accounts(company, before)
        seed_asset_categories(company)
        after = set(ChartOfAccount.objects.filter(company=company).values_list("code", flat=True))

        accounts_by_code = {
            account.code: account
            for account in ChartOfAccount.objects.filter(
                company=company, code__in=set(ASSET_STANDARD_ACCOUNT_CODES.values())
            )
        }
        linked, skipped = [], []
        # الفئات تُقرأ بعد البذر: الفئات المنشأة الآن مربوطة أصلًا، والباقي
        # يُفحص مرة أخرى من قاعدة البيانات لا من خطة قديمة.
        for category in AssetCategory.objects.filter(company=company).order_by("code"):
            inherited = inherited_asset_accounts(category)
            changed_fields = []
            for field in ASSET_ACCOUNT_FIELDS:
                if getattr(category, f"{field}_id", None) is not None:
                    continue
                if field in inherited:
                    continue
                account = accounts_by_code.get(ASSET_STANDARD_ACCOUNT_CODES[field])
                if account is None:
                    skipped.append((category.code, field))
                    continue
                setattr(category, field, account)
                changed_fields.append(field)
                linked.append((category.code, field, account.code))
            if changed_fields:
                category.save(update_fields=changed_fields)
        settings_links, settings_skipped, _settings_kept = _leave_provision_links(company)
        settings_linked = []
        if settings_links:
            settings, _created = AccountingSettings.objects.get_or_create(company=company)
            for field, code, account_id in settings_links:
                # Recheck NULL at write time so a concurrent manual choice wins.
                changed = AccountingSettings.objects.filter(pk=settings.pk, **{f"{field}__isnull": True}).update(
                    **{f"{field}_id": account_id}
                )
                if changed:
                    settings_linked.append((field, code))
    return {
        "accounts_added": sorted(after - before),
        "links": linked,
        "skipped": skipped,
        "settings_links": settings_linked,
        "settings_skipped": settings_skipped,
    }


class Command(BaseCommand):
    help = (
        "يضيف الحسابات الافتراضية الغائبة للشركات القائمة ويربط فئات الأصول "
        "وحقول مخصص الإجازات الفارغة بالحسابات القياسية — بلا تغيير لربط يدوي. الافتراضي معاينة."
    )

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, help="معرّف الشركة (افتراضي: كل الشركات)")
        parser.add_argument("--all", action="store_true", help="كل الشركات (الافتراضي عند غياب --company).")
        parser.add_argument("--apply", action="store_true", help="نفّذ التحديث (الافتراضي معاينة بلا كتابة).")
        parser.add_argument("--dry-run", action="store_true", help="معاينة صريحة — لا تكتب شيئًا (الافتراضي).")

    def handle(self, *args, **options):
        if options["apply"] and options["dry_run"]:
            raise CommandError("--apply و--dry-run لا يُجمعان: اختر تنفيذًا أو معاينة.")
        apply = options["apply"]

        companies = Company.objects.all().order_by("id")
        if options["company"]:
            companies = companies.filter(pk=options["company"])
            if not companies.exists():
                raise CommandError(f"لا توجد شركة بالمعرّف {options['company']}.")
        elif not options["all"]:
            # التنفيذ على كل الشركات لا يحدث بالغلط: أمر بلا هدف يُكتب فيه
            # على كل قاعدة الشركات. المعاينة تفضل مسموحة لأنها لا تكتب.
            if options["apply"]:
                raise CommandError(
                    "حدّد --company <id> لشركة واحدة، أو --all لكل الشركات صريحًا. "
                    "التنفيذ بلا هدف كان يكتب على كل الشركات."
                )
            self.stdout.write("لم يُحدَّد --company ولا --all — معاينة لكل الشركات (بلا كتابة).")

        totals = {"accounts": 0, "categories": 0, "links": 0, "kept": 0, "skipped": 0}
        for company in companies:
            plan = build_plan(company)
            self.stdout.write("")
            self.stdout.write(f"شركة {company.pk} — {company.name}:")
            if plan["accounts_to_add"]:
                codes = "، ".join(code for code, _name in plan["accounts_to_add"])
                self.stdout.write(f"  حسابات ستُضاف ({len(plan['accounts_to_add'])}): {codes}")
            if plan["categories_to_create"]:
                codes = "، ".join(plan["categories_to_create"])
                self.stdout.write(f"  فئات أصول ستُنشأ ({len(plan['categories_to_create'])}): {codes}")
            if plan["links"]:
                self.stdout.write(f"  فئات ستُربط بالحسابات القياسية ({len(plan['links'])}):")
                for category_code, field, account_code in plan["links"]:
                    self.stdout.write(f"    {category_code}: {ASSET_ACCOUNT_LABELS[field]} ← {account_code}")
            if plan["missing_standard"]:
                self.stdout.write(
                    f"  حسابات قياسية غير موجودة ولن تُربط ({len(plan['missing_standard'])}): "
                    + "، ".join(f"{code}.{field}" for code, field in plan["missing_standard"])
                )
            if plan["settings_links"]:
                self.stdout.write("  روابط مخصص الإجازات التي ستُنشأ:")
                for field, account_code, _account_id in plan["settings_links"]:
                    self.stdout.write(f"    {ACCOUNT_SETTING_LABELS[field]} ← {account_code}")
            for field, code in plan["settings_skipped"]:
                self.stdout.write(
                    self.style.WARNING(
                        f"  {ACCOUNT_SETTING_LABELS[field]}: الحساب {code} غير نشط أو ليس الحساب القياسي؛ اربطه يدويًا."
                    )
                )
            # صيغة «العنوان: الرقم» — تتجنب خطأ مطابقة العدد والمعدود في العربية.
            kept_line = f"  متروك كما هو — روابط قائمة: {plan['kept_manual']}"
            if plan["inherited_kept"]:
                kept_line += f"؛ روابط موروثة من فئة أعلى: {plan['inherited_kept']}"
            self.stdout.write(kept_line)

            nothing_to_do = not (
                plan["accounts_to_add"] or plan["categories_to_create"] or plan["links"] or plan["settings_links"]
            )
            if nothing_to_do:
                self.stdout.write(self.style.SUCCESS("  لا شيء يحتاج تحديثًا — الدليل والفئات مطابقون للقالب."))
                totals["kept"] += plan["kept_manual"]
                totals["skipped"] += len(plan["settings_skipped"])
                continue

            if not apply:
                totals["accounts"] += len(plan["accounts_to_add"])
                totals["categories"] += len(plan["categories_to_create"])
                totals["links"] += len(plan["links"]) + len(plan["settings_links"])
                totals["kept"] += plan["kept_manual"]
                continue

            result = apply_plan(company)
            added_codes = "، ".join(result["accounts_added"]) or "لا شيء"
            links_created = len(result["links"]) + len(result["settings_links"])
            self.stdout.write(
                self.style.SUCCESS(
                    f"  نُفِّذ — حسابات مضافة: {len(result['accounts_added'])} ({added_codes})؛"
                    f" روابط منشأة: {links_created}."
                )
            )
            if result["skipped"]:
                self.stdout.write(
                    self.style.WARNING(
                        f"  حقول لم تُربط (الحساب القياسي غير موجود في الدليل): {len(result['skipped'])}."
                    )
                )
            totals["accounts"] += len(result["accounts_added"])
            totals["links"] += links_created
            totals["skipped"] += len(result["skipped"]) + len(result["settings_skipped"])
            totals["kept"] += plan["kept_manual"]

        self.stdout.write("")
        if apply:
            self.stdout.write(
                self.style.SUCCESS(
                    f"انتهى — حسابات مضافة: {totals['accounts']}؛ روابط منشأة: {totals['links']}؛ "
                    f"روابط قائمة متروكة كما هي: {totals['kept']}؛ حقول بلا حساب قياسي: {totals['skipped']}."
                )
            )
        else:
            self.stdout.write(
                self.style.WARNING(
                    f"معاينة — حسابات ستُضاف: {totals['accounts']}؛ فئات أصول ستُنشأ: {totals['categories']}؛ "
                    f"روابط ستُنشأ: {totals['links']}؛ روابط قائمة تُترك كما هي: {totals['kept']}. "
                    "لم يُكتب شيء — أعد التشغيل بـ--apply للتنفيذ."
                )
            )
