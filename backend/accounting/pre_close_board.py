"""شاشة «قبل ما تقفل السنة» — كل ما هو معلّق قبل الإقفال في مكان واحد.

الفكرة: العميل يسأل سؤالًا واحدًا قبل الإقفال — «فاضل إيه؟» — بدل أن
يفتح عشر شاشات. هذه اللوحة لا تفحص شيئًا بنفسها: مصدر الموانع الوحيد هو
``accounting.closing.pre_close_check`` (ومعه مانعا «السنة لم تنتهِ» و«سنة
أقدم مفتوحة» وتنبيهات ``pre_close_notices``)، فما يمنع الإقفال فعلًا هو
ما يظهر هنا بالحرف، ولا يوجد فحص ثانٍ يتفرّق عن الأول مع الوقت.

الجديد هنا هو التجميع والعرض فقط: كل مانع يُنسب لمجموعة واحدة (فواتير،
مستحقات ومقدمات، مخزون، قيود ومسودات، بنود إقفال، موانع أخرى)، ولكل صف
عدده ومبلغه (من صفوف المانع نفسها) ومساره في البرنامج ليُفتح بضغطة.
مانع نوعه غير معروف لهذه اللوحة لا يُسقط ولا يُخفى: يسقط في «موانع أخرى»،
فإضافة مانع جديد في closing.py تظهر هنا تلقائيًا.
"""

from decimal import Decimal, ROUND_HALF_UP

from .closing import preview_close

CENT = Decimal("0.01")


# مجموعات الشاشة بترتيب العرض: (المفتاح، العنوان، أنواع الموانع).
# كل نوع في مجموعة واحدة فقط — التكرار في مجموعتين كان يعرض المستند
# مرتين ويضاعف الإجمالي في نظر المستخدم.
GROUPS = [
    (
        "invoices",
        "فواتير بيع وشراء غير مرحّلة",
        (
            "sales_invoices",
            "purchase_invoices",
            "sales_returns",
            "purchase_returns",
            "visit_invoices",
            "uninvoiced_visits",
            "service_orders_done_uninvoiced",
            "restaurant_unpaid_orders",
            "goods_receipts",
        ),
    ),
    (
        "settlements",
        "مستحقات ومقدمات غير مسوّاة",
        (
            "progress_billings",
            "subcontractor_certificates",
            "advance_schedule_due",
            "prepayment_amortization_due",
            "logistics_owner_advance_draft",
            "logistics_owner_claim_draft",
        ),
    ),
    (
        "inventory",
        "مخزون وتكلفة غير مسوّاة",
        (
            "stock_adjustments",
            "nrv_assessments",
            "landed_cost_drafts",
            "material_issues",
            "material_issue_returns",
            "material_losses",
            "vehicle_expense_drafts",
        ),
    ),
    (
        "journals",
        "قيود ومسودات يدوية",
        (
            "draft_journals",
            "project_resource_costs",
            "customs_declaration_drafts",
            "asset_impairment_reversals",
            "logistics_insurance_draft",
        ),
    ),
    (
        "closing_items",
        "بنود الإقفال الناقصة (جرد، إهلاك، مطابقة بنك)",
        (
            "stock_count_sessions",
            "depreciation_due",
            "leave_provision_due",
            "bank_reconciliation",
            "fx_revaluation",
        ),
    ),
    (
        "other",
        "موانع أخرى",
        (
            "payroll_cycles",
            "payroll_months_missing",
            "logistics_waybills_open",
            "prior_year_open",
            "early_close",
        ),
    ),
]

REVIEW_GROUP = ("review", "بنود تحتاج مراجعة قبل الإقفال — لا تمنع الإقفال")


def _money(value):
    """نص مبلغ موحّد بمنزلتين، أو None."""
    if value in (None, ""):
        return None
    return str(Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP))


def _row(entry, section_key):
    """صف واحد في اللوحة من مانع/تنبيه كما أعاده الفحص."""
    return {
        "section": section_key,
        "kind": entry.get("kind", ""),
        "title": entry.get("title", ""),
        "path": entry.get("path", ""),
        "count": int(entry.get("count") or 0),
        # None يعني «مانع بلا مبلغ» (جلسة جرد، شهر بلا مرتبات) لا صفرًا.
        "amount": _money(entry.get("amount")),
        "amount_rows": int(entry.get("amount_rows") or 0),
        "hint": entry.get("hint", ""),
        "items": list(entry.get("items") or []),
    }


def _section(key, title, rows):
    amounts = [Decimal(row["amount"]) for row in rows if row["amount"]]
    return {
        "key": key,
        "title": title,
        "rows": rows,
        "count": sum(row["count"] for row in rows),
        "amount": str(sum(amounts, Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)) if amounts else None,
        "ok": not rows,
    }


def pre_close_board(company, fiscal_year, **confirmations):
    """لوحة «قبل ما تقفل السنة» لسنة مالية.

    ``confirmations`` تُمرَّر كما هي إلى ``preview_close`` (تجاوزات صريحة
    مسجَّلة: أشهر بلا مرتبات، مخصص إجازات غير مرحَّل، بوالص/تأمين نقل،
    مطابقة بنك) — فما يراه العميل هنا هو نفس ما سيحكم به الإقفال.
    """
    preview = preview_close(company, fiscal_year, **confirmations)
    blockers = preview.get("blockers") or []
    notices = preview.get("notices") or []

    by_kind = {}
    for entry in blockers:
        by_kind.setdefault(entry.get("kind"), []).append(entry)

    known = set()
    sections = []
    for key, title, kinds in GROUPS:
        rows = []
        for kind in kinds:
            known.add(kind)
            for entry in by_kind.get(kind, []):
                rows.append(_row(entry, key))
        sections.append(_section(key, title, rows))

    # أي مانع نوعه غير مذكور أعلاه يظهر في «موانع أخرى» بدل أن يختفي.
    leftover = [entry for kind, entries in by_kind.items() if kind not in known for entry in entries]
    if leftover:
        other = next(section for section in sections if section["key"] == "other")
        other["rows"].extend(_row(entry, "other") for entry in leftover)
        other.update(_section("other", other["title"], other["rows"]))

    review_rows = [_row(entry, "review") for entry in notices]
    review = _section(REVIEW_GROUP[0], REVIEW_GROUP[1], review_rows)

    pending_sections = [section for section in sections if not section["ok"]]
    amounts = [Decimal(section["amount"]) for section in pending_sections if section["amount"]]
    return {
        "fiscal_year": fiscal_year.pk,
        "fiscal_year_name": fiscal_year.name,
        "start_date": str(fiscal_year.start_date),
        "end_date": str(fiscal_year.end_date),
        "can_close": bool(preview.get("can_close")),
        "ready": not blockers,
        "sections": sections,
        "review": review,
        # ملخص أعلى الشاشة: عدد البنود المعلّقة (لا المستندات) ومجموع مبالغها.
        "blockers_count": len(blockers),
        "blockers_total": str(sum(amounts, Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)) if amounts else None,
        "notices_count": len(notices),
        "net_profit": preview.get("net_profit"),
        "has_activity": preview.get("has_activity", False),
    }
