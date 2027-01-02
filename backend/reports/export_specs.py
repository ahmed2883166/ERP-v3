"""مواصفات تصدير التقارير: أقسام كل تقرير وأعمدته وعناوينه العربية.

كل مواصفة دالة تأخذ قاموس نتيجة الخدمة — نفس ما تعرضه الشاشة — وتُرجع
`Document`. لا حساب ولا جمع جديد هنا إطلاقًا: الأرقام كما وردت من الخدمة،
فالملف المصدَّر يطابق الشاشة رقمًا برقم.

التقرير الذي لا مواصفة له يُصدَّر بالشكل التلقائي (`auto_document`) بدل
أن يُرفض — فيبقى أي تقرير جديد قابلًا للتصدير ولو بلا عناوين مخصصة.
"""

from __future__ import annotations

from .export_engine import (
    AUTO,
    BOOL,
    DATE,
    INT,
    MONEY,
    NUMBER,
    PERCENT,
    TEXT,
    Column,
    Document,
    Section,
    value_of,
)

# ---------------------------------------------------------------------------
# مساعدات بناء الأعمدة
# ---------------------------------------------------------------------------


def _text(key, label):
    return Column(key, label, TEXT)


def _money(key, label):
    return Column(key, label, MONEY)


def _number(key, label):
    return Column(key, label, NUMBER)


def _int(key, label):
    return Column(key, label, INT)


def _date(key, label):
    return Column(key, label, DATE)


def _percent(key, label):
    return Column(key, label, PERCENT)


def _bool(key, label):
    return Column(key, label, BOOL)


def _kv(rows):
    """جدول بند/قيمة — للأرقام المفردة والإجماليات."""
    return Section(title="", columns=[_text("label", "البند"), Column("value", "القيمة", AUTO)], rows=rows)


def _pairs(*items):
    """سطور بند/قيمة من أزواج (العنوان، القيمة)."""
    return [{"label": label, "value": value} for label, value in items]


def _dict_rows(mapping, labels, kind=MONEY):
    """سطور من قاموس بقيم رقمية بترتيب عناوين معروفة."""
    return [{"label": label, "value": (mapping or {}).get(key), "kind": kind} for key, label in labels]


# ---------------------------------------------------------------------------
# القوائم المالية
# ---------------------------------------------------------------------------

_INCOME_LABELS = (
    ("activity_revenue", "إيراد النشاط"),
    ("cogs", "تكلفة البضاعة المباعة"),
    ("project_costs", "تكاليف المشروعات"),
    ("gross_profit", "مجمل الربح"),
    ("other_revenue", "إيرادات أخرى"),
    ("standard_cost_variance", "انحراف التكلفة المعيارية"),
    ("stock_difference", "فروق الجرد"),
    # المصروفات التشغيلية مفصولة (٢٨/١٢): كل مجموعة بند، ومجموعها = other_expenses.
    ("selling_expenses", "مصروفات بيعية وتوزيعية"),
    ("admin_expenses", "مصروفات إدارية وعمومية"),
    ("depreciation_expense", "الإهلاك"),
    ("misc_expenses", "مصروفات أخرى"),
    ("other_expenses", "إجمالي المصروفات التشغيلية"),
    ("net_income", "صافي الربح"),
)

_BALANCE_LABELS = (
    ("assets", "الأصول"),
    ("liabilities", "الخصوم"),
    ("equity", "حقوق الملكية"),
    ("net_income", "صافي ربح الفترات"),
    ("total_equity", "إجمالي حقوق الملكية"),
    ("difference", "الفرق (يجب أن يكون صفرًا)"),
)


def _comparison_section(payload, labels, title):
    """جدول مقارنة (حالي/سابق/الفرق/نسبة التغير) من مفتاح comparison."""
    comparison = payload.get("comparison") or {}
    rows = []
    for key, label in labels:
        line = comparison.get(key) or {}
        rows.append(
            {
                "label": label,
                "current": line.get("current"),
                "prior": line.get("prior"),
                "variance": line.get("variance"),
                "change_pct": line.get("change_pct"),
            }
        )
    return Section(
        title=title,
        columns=[
            _text("label", "البند"),
            _money("current", "الفترة الحالية"),
            _money("prior", "سنة المقارنة"),
            _money("variance", "الفرق"),
            _percent("change_pct", "التغير %"),
        ],
        rows=rows,
        # تفسير خانة النسبة الفارغة: الأساس صفر أو سالب — الفرق معروض
        # والنسبة عليه بلا معنى. السطر يظهر تحت الجدول في Excel/CSV أيضًا،
        # فالملف اللي يسافر للمراجع يحمل نفس التفسير اللي في الشاشة.
        note=payload.get("change_pct_note_ar") or "",
    )


def _income_statement(payload):
    if "comparison" in payload:
        sections = [_comparison_section(payload, _INCOME_LABELS, "قائمة الدخل — مقارنة")]
    else:
        sections = [_kv([{"label": label, "value": payload.get(key)} for key, label in _INCOME_LABELS])]
    return Document(title="قائمة الدخل", sections=sections)


def _balance_sheet(payload):
    if "comparison" in payload:
        labels = _BALANCE_LABELS + (("year_result", "نتيجة السنة (مقفلة/فترة)"),)
        sections = [_comparison_section(payload, labels, "الميزانية العمومية — مقارنة")]
    else:
        rows = [{"label": label, "value": payload.get(key)} for key, label in _BALANCE_LABELS]
        rows.append({"label": "متوازنة", "value": payload.get("balanced"), "kind": BOOL})
        sections = [_kv(rows)]
    return Document(title="الميزانية العمومية", sections=sections)


_EQUITY_MOVEMENTS = (
    ("period_profit", "ربح الفترة"),
    ("profit_closing", "إقفال الربح"),
    ("capital_movements", "حركات رأس المال"),
    ("revaluation_movements", "حركات إعادة التقييم"),
    ("other_movements", "حركات أخرى"),
)


def _equity_statement(payload):
    rows = []
    for component in payload.get("components") or []:
        row = {
            "label": component.get("label") or component.get("key"),
            "opening": component.get("opening"),
            "movement_total": component.get("movement_total"),
            "closing": component.get("closing"),
        }
        movements = component.get("movements") or {}
        for key, _label in _EQUITY_MOVEMENTS:
            row[key] = movements.get(key)
        rows.append(row)
    totals = payload.get("totals") or {}
    totals_movements = totals.get("movements") or {}
    total_row = {"opening": totals.get("opening"), "movement_total": totals.get("movement_total")}
    for key, _label in _EQUITY_MOVEMENTS:
        total_row[key] = totals_movements.get(key)
    total_row["closing"] = totals.get("closing")
    columns = [_text("label", "البند"), _money("opening", "رصيد أول المدة")]
    columns += [_money(key, label) for key, label in _EQUITY_MOVEMENTS]
    columns += [_money("movement_total", "إجمالي الحركة"), _money("closing", "رصيد آخر المدة")]
    table = Section(
        title="مكونات حقوق الملكية",
        columns=columns,
        rows=rows,
        totals=total_row,
    )
    summary = _kv(
        _pairs(
            ("إجمالي حقوق الملكية", payload.get("total_equity")),
            ("إجمالي حقوق الملكية في الميزانية", payload.get("balance_sheet_total_equity")),
            ("الفرق عن الميزانية", payload.get("check_difference")),
        )
    )
    return Document(title="قائمة التغيرات في حقوق الملكية", sections=[table, summary])


def _aging(payload, rows_key, name_key, name_label, title):
    buckets = payload.get("buckets") or {}
    bucket_labels = (
        ("current", "حتى تاريخه"),
        ("1_30", "1-30 يوم"),
        ("31_60", "31-60 يوم"),
        ("61_90", "61-90 يوم"),
        ("over_90", "أكثر من 90 يومًا"),
    )
    # عمود «مقدمات 2140» يخص أعمار العملاء وحدهم: المقدمات غير المستهلكة
    # صارت تُعرض هناك وحدها، وبقي «السلف» لنقد الإيصالات غير المخصص. يظهر
    # العمود فقط حين يرسله الخادم، فلا يتغيّر تصدير أعمار الموردين.
    rows = list(payload.get(rows_key) or [])
    has_advance_2140 = payload.get("advance_2140_total") is not None or any("advance_2140" in row for row in rows)
    summary_pairs = [
        ("إجمالي الذمم", payload.get("total")),
        ("السلف", payload.get("advances")),
    ]
    if has_advance_2140:
        summary_pairs.append(("مقدمات غير مستهلكة (2140)", payload.get("advance_2140_total")))
    summary_pairs += [
        ("الصافي", payload.get("net_total")),
        ("المتأخر", payload.get("overdue")),
    ]
    summary = _kv(_pairs(*summary_pairs))
    bucket_section = Section(
        title="شرائح الأعمار",
        columns=[_text("label", "الشريحة"), _money("value", "القيمة")],
        rows=[{"label": label, "value": buckets.get(key)} for key, label in bucket_labels],
        totals={"value": payload.get("total")},
    )
    columns = [_text(name_key, name_label)]
    columns += [_money(key, label) for key, label in bucket_labels]
    columns += [
        _money("total", "الإجمالي"),
        _money("advances", "السلف"),
    ]
    if has_advance_2140:
        columns.append(_money("advance_2140", "مقدمات (2140)"))
    columns += [
        _money("net_total", "الصافي"),
        _money("overdue", "المتأخر"),
    ]
    totals = {key: buckets.get(key) for key, _label in bucket_labels}
    totals.update(
        {
            "total": payload.get("total"),
            "advances": payload.get("advances"),
            "net_total": payload.get("net_total"),
            "overdue": payload.get("overdue"),
        }
    )
    if has_advance_2140:
        totals["advance_2140"] = payload.get("advance_2140_total")
    table = Section(
        title=title,
        columns=columns,
        rows=rows,
        totals=totals,
    )
    return Document(title=title, sections=[summary, bucket_section, table])


def _ar_aging(payload):
    return _aging(payload, "customers", "customer_name", "العميل", "أعمار الذمم المدينة (العملاء)")


def _as_of_snapshot(payload):
    """لقطة بتاريخ: بنود الميزانية ثم المؤشرات التشغيلية في تاريخ واحد."""
    sheet = payload.get("balance_sheet") or {}
    trial = payload.get("trial_balance") or {}
    receivables = payload.get("receivables") or {}
    payables = payload.get("payables") or {}
    inventory = payload.get("inventory") or {}
    summary = _kv(
        _pairs(
            ("تاريخ اللقطة", payload.get("as_of")),
            ("الأصول", sheet.get("assets")),
            ("الخصوم", sheet.get("liabilities")),
            ("حقوق الملكية", sheet.get("equity")),
            ("الفرق (يجب أن يكون صفرًا)", sheet.get("difference")),
            ("النقدية", payload.get("cash")),
            ("قيمة المخزون", inventory.get("value")),
            ("ذمم مدينة (صافي)", receivables.get("net_total")),
            ("ذمم دائنة (صافي)", payables.get("net_total")),
            ("عدد حسابات الميزان", trial.get("account_count")),
        )
    )
    return Document(title="لقطة بتاريخ", sections=[summary])


def _activity_profitability(payload):
    """ربحية النشاط: صفوف الأنشطة + سطر «غير مُوزَّع» + المطابقة مع القائمة."""
    unallocated = payload.get("unallocated") or {}
    reconciliation = payload.get("reconciliation") or {}
    summary = _kv(
        _pairs(
            ("صافي الأنشطة", reconciliation.get("activities_net")),
            ("غير مُوزَّع", reconciliation.get("unallocated_net")),
            ("صافي قائمة الدخل", reconciliation.get("income_statement_net")),
            ("الفرق", reconciliation.get("difference")),
        )
    )
    rows = list(payload.get("rows") or [])
    rows.append(
        {
            "label": "غير مُوزَّع (مصروفات عامة وإيرادات أخرى)",
            "revenue": unallocated.get("revenue"),
            "direct_cost": unallocated.get("direct_cost"),
            "gross_profit": unallocated.get("net"),
            "margin_pct": None,
        }
    )
    table = Section(
        title="ربحية الأنشطة",
        columns=[
            _text("label", "النشاط"),
            _money("revenue", "الإيراد"),
            _money("direct_cost", "التكلفة المباشرة"),
            _money("gross_profit", "مجمل الربح"),
            _percent("margin_pct", "الهامش %"),
        ],
        rows=rows,
        totals=dict(payload.get("totals") or {}),
    )
    return Document(title="ربحية النشاط الموحدة", sections=[summary, table])


def _period_depreciation(payload):
    """إهلاك الفترة: المطابقة أولًا ثم صف لكل أصل."""
    reconciliation = Section(
        title="مطابقة السجل مع 1400/1410",
        columns=[
            _text("label", "الحساب"),
            _money("register_total", "السجل"),
            _money("ledger_balance", "الدفتر"),
            _money("difference", "الفرق"),
            _text("note", "السبب المحتمل"),
        ],
        rows=list(payload.get("reconciliation") or []),
    )
    table = Section(
        title="إهلاك الفترة",
        columns=[
            _text("code", "الكود"),
            _text("name", "الأصل"),
            _text("category", "الفئة"),
            _money("cost", "التكلفة"),
            _money("opening_accumulated", "مجمع أول الفترة"),
            _money("period_charge", "إهلاك الفترة"),
            _money("closing_accumulated", "مجمع آخر الفترة"),
            _money("net_book_value", "صافي القيمة"),
        ],
        rows=list(payload.get("rows") or []),
        totals=dict(payload.get("totals") or {}),
    )
    return Document(title="إهلاك الفترة ومطابقة 1400/1410", sections=[reconciliation, table])


def _unified_aging(payload):
    """أعمار موحدة: تسوية 1100/2000 أولًا ثم صفوف العملاء والموردين."""
    settlement_rows = []
    for side in payload.get("sides") or []:
        block = side.get("settlement") or {}
        settlement_rows.append(
            {
                "label": f"{side.get('title')} — حساب {block.get('account_code')} ({block.get('direction')})",
                "value": block.get("ledger_balance"),
            }
        )
        settlement_rows.append({"label": "  الدفتري الفرعي (الأعمار)", "value": block.get("subledger_total")})
        settlement_rows.append({"label": "  غير مُوزَّع", "value": block.get("unallocated")})
    settlement = Section(
        title="تسوية الحسابين الرقابيين",
        columns=[_text("label", "البند"), Column("value", "القيمة", AUTO)],
        rows=settlement_rows,
    )
    bucket_labels = (
        ("current", "حتى تاريخه"),
        ("1_30", "1-30 يوم"),
        ("31_60", "31-60 يوم"),
        ("61_90", "61-90 يوم"),
        ("over_90", "أكثر من 90 يومًا"),
    )
    columns = [_text("side_label", "الجانب"), _text("partner_name", "الاسم")]
    columns += [_money(key, label) for key, label in bucket_labels]
    columns += [
        _money("total", "الإجمالي"),
        _money("advances", "السلف"),
        _money("net_total", "الصافي"),
        _money("overdue", "المتأخر"),
    ]
    rows = []
    for row in payload.get("rows") or []:
        rows.append({**row, "side_label": "عميل" if row.get("side") == "customer" else "مورّد"})
    table = Section(
        title="أعمار العملاء والموردين",
        columns=columns,
        rows=rows,
    )
    return Document(title="أعمار موحدة (عملاء وموردون) — تسوية 1100/2000", sections=[settlement, table])


def _aging_side_totals(side):
    """إجماليات جدول جانب: شرائحه من `buckets` كما وردت، والإجمالي كما ورد."""
    totals = {row.get("key"): row.get("total") for row in side.get("buckets") or []}
    totals["total"] = side.get("total")
    return totals


def _custody_petty_cash_aging(payload):
    """أعمار العهد والنثريات: تسوية 1160/1020 أولًا ثم جدول لكل جانب."""
    settlement_rows = []
    for side in payload.get("sides") or []:
        block = side.get("settlement") or {}
        settlement_rows.append(
            {
                "label": f"{side.get('title')} — حساب {block.get('account_code')} ({block.get('direction')})",
                "value": block.get("ledger_balance"),
            }
        )
        settlement_rows.append({"label": "  الدفتري الفرعي (المستندات)", "value": block.get("subledger_total")})
        settlement_rows.append({"label": "  غير مُوزَّع", "value": block.get("unallocated")})
    settlement = Section(
        title="تسوية الحسابين الرقابيين 1160/1020",
        columns=[_text("label", "البند"), Column("value", "القيمة", AUTO)],
        rows=settlement_rows,
    )
    bucket_labels = (
        ("current", "حتى تاريخه"),
        ("1_30", "1-30 يوم"),
        ("31_60", "31-60 يوم"),
        ("61_90", "61-90 يوم"),
        ("over_90", "أكثر من 90 يومًا"),
    )
    sides = {side.get("key"): side for side in payload.get("sides") or []}
    custody = sides.get("custody") or {}
    custody_columns = [
        _text("employee_name", "الموظف"),
        _int("document", "رقم العهدة"),
        _date("document_date", "تاريخ الصرف"),
        _int("days", "العمر (يوم)"),
    ]
    custody_columns += [_money(key, label) for key, label in bucket_labels]
    custody_columns += [_money("amount", "مبلغ العهدة"), _money("settled", "المسوَّى"), _money("total", "المتبقي")]
    custody_table = Section(
        title="أعمار العهد (عهد الموظفين) — 1160",
        columns=custody_columns,
        rows=list(custody.get("rows") or []),
        totals=_aging_side_totals(custody),
    )
    petty = sides.get("petty_cash") or {}
    petty_columns = [
        _text("name", "الصندوق"),
        _text("code", "الكود"),
        _text("custodian_name", "أمين الصندوق"),
        _date("document_date", "آخر تمويل/تعبئة"),
        _int("days", "العمر (يوم)"),
    ]
    petty_columns += [_money(key, label) for key, label in bucket_labels]
    petty_columns += [
        _money("approved_amount", "المبلغ المعتمد"),
        _money("consumed", "المستهلك"),
        _money("total", "الرصيد"),
    ]
    petty_table = Section(
        title="أعمار صناديق النثريات — 1020",
        columns=petty_columns,
        rows=list(petty.get("rows") or []),
        totals=_aging_side_totals(petty),
    )
    return Document(
        title="أعمار العهد والنثريات — تسوية 1160/1020",
        sections=[settlement, custody_table, petty_table],
    )


def _ap_aging(payload):
    return _aging(payload, "suppliers", "supplier_name", "المورّد", "أعمار الذمم الدائنة (الموردون)")


# ---------------------------------------------------------------------------
# تقارير المبيعات والمخزون
# ---------------------------------------------------------------------------


def _sales_analysis(payload):
    group_by = payload.get("group_by") or "customer"
    columns = []
    if group_by in ("customer", "both"):
        columns.append(_text("customer_name", "العميل"))
    if group_by in ("product", "both"):
        columns.append(_text("product_name", "الصنف"))
        columns.append(_text("product_sku", "الكود"))
    columns.extend(
        [
            _number("quantity", "الكمية"),
            _money("net_before_tax", "قبل الضريبة"),
            _money("discount", "الخصم"),
            _money("tax", "الضريبة"),
            _money("net", "الصافي"),
            # أعمدة اختيارية في الشاشة، لكن التصدير يحملها دائمًا فلا يضيع رقم.
            _money("cogs", "التكلفة"),
            _money("gross_profit", "مجمل الربح"),
            _int("documents_count", "عدد المستندات"),
        ]
    )
    totals = payload.get("totals") or {}
    table = Section(
        title="تحليل المبيعات",
        columns=columns,
        rows=list(payload.get("rows") or []),
        totals={
            "quantity": totals.get("quantity"),
            "net_before_tax": totals.get("net_before_tax"),
            "discount": totals.get("discount"),
            "tax": totals.get("tax"),
            "net": totals.get("net"),
            "cogs": totals.get("cogs"),
            "gross_profit": totals.get("gross_profit"),
            "documents_count": totals.get("documents_count"),
        },
    )
    return Document(title="تحليل المبيعات", sections=[table])


def _sales_by_product(payload):
    table = Section(
        title="المبيعات حسب الصنف",
        columns=[
            _text("product_name", "الصنف"),
            _text("sku", "الكود"),
            _number("quantity", "الكمية"),
            _money("revenue", "الإيراد"),
            _money("cogs", "التكلفة"),
            _money("gross_profit", "إجمالي الربح"),
        ],
        rows=list(payload.get("rows") or []),
        totals={"revenue": payload.get("total_revenue")},
    )
    return Document(title="المبيعات حسب الصنف", sections=[table])


def _sales_by_customer(payload):
    table = Section(
        title="المبيعات حسب العميل",
        columns=[
            _text("customer_name", "العميل"),
            _int("invoices_count", "عدد الفواتير"),
            _money("sales", "المبيعات"),
            _money("returns", "المرتجعات"),
            _money("net_sales", "صافي المبيعات"),
        ],
        rows=list(payload.get("rows") or []),
        totals={"net_sales": payload.get("total_net_sales")},
    )
    return Document(title="المبيعات حسب العميل", sections=[table])


def _sales_by_period(payload):
    group = payload.get("group")
    label = "الفترة (يوم)" if group == "day" else "الفترة (شهر)"
    table = Section(
        title="المبيعات حسب الفترة",
        columns=[_text("period", label), _int("count", "عدد الفواتير"), _money("total", "الإجمالي")],
        rows=list(payload.get("rows") or []),
        totals={"total": payload.get("total")},
    )
    return Document(title="المبيعات حسب الفترة", sections=[table])


def _sales_by_invoice(payload):
    """ربحية الفواتير: صافي قبل الضريبة ناقص تكلفة البنود، والهامش.

    بلا صلاحية التكلفة (with_cost=False) تُحذف أعمدة التكلفة والربح
    والهامش من الملف أيضًا — لا عمود فارغ يوحي بأن التكلفة صفر.
    """
    columns = [
        _text("number", "رقم الفاتورة"),
        _date("invoice_date", "التاريخ"),
        _text("customer_name", "العميل"),
        _money("net_sales", "صافي قبل الضريبة"),
        _money("tax", "الضريبة"),
    ]
    totals = {"net_sales": payload.get("total_net_sales")}
    if payload.get("with_cost", True):
        columns += [
            _money("cogs", "التكلفة"),
            _money("gross_profit", "إجمالي الربح"),
            _percent("gross_margin_pct", "هامش الربح %"),
        ]
        totals.update(
            {
                "cogs": payload.get("total_cogs"),
                "gross_profit": payload.get("total_gross_profit"),
            }
        )
    table = Section(title="ربحية الفواتير", columns=columns, rows=list(payload.get("rows") or []), totals=totals)
    return Document(title="ربحية الفواتير", sections=[table])


def _reorder_suggestions(payload):
    """كمية الطلب المقترحة: ما يرفع رصيد الفرع لحد الطلب، والصافي بعد الوارد."""
    summary = _kv(
        _pairs(
            ("عدد الأصناف تحت حد الطلب", payload.get("count")),
            ("إجمالي الكمية المقترحة", payload.get("total_suggested_quantity")),
            ("الصافي المطلوب بعد الوارد", payload.get("total_net_quantity")),
            ("قيمة الشراء التقديرية", payload.get("total_estimated_value")),
        )
    )
    table = Section(
        title="الأصناف تحت حد الطلب",
        columns=[
            _text("product_name", "الصنف"),
            _text("sku", "الكود"),
            _text("branch_name", "الفرع"),
            _number("branch_quantity", "رصيد الفرع"),
            _number("reorder_level", "حد الطلب"),
            _number("suggested_quantity", "الكمية المقترحة"),
            _number("incoming_quantity", "وارد من أوامر شراء"),
            _number("net_suggested_quantity", "الصافي المطلوب"),
            _money("purchase_price", "سعر الشراء"),
            _money("estimated_value", "قيمة الشراء التقديرية"),
        ],
        rows=list(payload.get("rows") or []),
        totals={
            "suggested_quantity": payload.get("total_suggested_quantity"),
            "net_suggested_quantity": payload.get("total_net_quantity"),
            "estimated_value": payload.get("total_estimated_value"),
        },
    )
    return Document(title="كمية الطلب المقترحة", sections=[summary, table])


def _z_report(payload):
    """إغلاق الوردية (Z): مبيعات اليوم وتحصيله ومرتجعه من نفس أرقام الإقفال."""
    summary = _kv(
        _pairs(
            ("التاريخ", payload.get("date")),
            ("الفرع", payload.get("branch_name")),
            ("عدد الفواتير", payload.get("sales_count")),
            ("إجمالي المبيعات", payload.get("sales_total")),
            ("الخصم", payload.get("discount_total")),
            ("الضريبة", payload.get("tax_total")),
            ("تحصيل نقدي", payload.get("cash_total")),
            ("تحصيل بنكي", payload.get("bank_total")),
            ("عدد المرتجعات", payload.get("returns_count")),
            ("إجمالي المرتجعات", payload.get("returns_total")),
            ("مرتجع نقدي من الدرج", payload.get("cash_returns")),
            ("صافي النقدية", payload.get("net_cash")),
            ("الصافي بعد المرتجعات", payload.get("net_total")),
        )
    )
    return Document(title="تقرير إغلاق الوردية (Z)", sections=[summary])


def _restaurant_activity(payload):
    """نشاط المطعم (إيراد فقط): يومًا بيوم، ومطابقة الأستاذ، ونصيب الأصناف."""
    summary = _kv(
        _pairs(
            ("من تاريخ", payload.get("date_from")),
            ("إلى تاريخ", payload.get("date_to")),
            ("أساس التاريخ", "تاريخ الحركة في الدفتر" if payload.get("basis") == "ledger_dates" else None),
            ("تكلفة البضاعة محتسبة", "نعم" if payload.get("cogs_computed") else "لا"),
            ("إيراد الأستاذ", (payload.get("ledger") or {}).get("revenue")),
            ("فرق الإيراد عن الأستاذ", (payload.get("ledger") or {}).get("revenue_difference")),
            ("ضريبة الأستاذ", (payload.get("ledger") or {}).get("vat")),
            ("فرق الضريبة عن الأستاذ", (payload.get("ledger") or {}).get("vat_difference")),
        )
    )
    totals = payload.get("totals") or {}
    days = Section(
        title="الإيراد يومًا بيوم",
        columns=[
            _date("date", "التاريخ"),
            _int("orders", "عدد الطلبات"),
            _money("subtotal", "قبل الضريبة"),
            _money("tax", "الضريبة"),
            _money("total", "الإجمالي"),
            _int("returns", "عدد المرتجعات"),
            _money("returns_total", "المرتجعات"),
            _int("cancelled", "عدد الملغى"),
            _money("cancelled_total", "الملغى"),
            _money("net_subtotal", "صافي قبل الضريبة"),
            _money("net_tax", "صافي الضريبة"),
            _money("net_total", "صافي الإيراد"),
        ],
        rows=list(payload.get("days") or []),
        totals={
            "subtotal": totals.get("subtotal"),
            "tax": totals.get("tax"),
            "total": totals.get("total"),
            "returns_total": totals.get("returns_total"),
            "cancelled_total": totals.get("cancelled_total"),
            "net_subtotal": totals.get("net_subtotal"),
            "net_tax": totals.get("net_tax"),
            "net_total": totals.get("net_total"),
        },
    )
    categories = Section(
        title="نصيب التصنيفات",
        columns=[
            _text("category", "التصنيف"),
            _number("quantity", "الكمية"),
            _money("subtotal", "قبل الضريبة"),
            _money("tax", "الضريبة"),
            _text("reduced_by", "مخفَّض بـ"),
        ],
        rows=list(payload.get("by_category") or []),
        totals={"subtotal": totals.get("net_subtotal"), "tax": totals.get("net_tax")},
    )
    note = payload.get("cost_note")
    if note:
        days.note = str(note)
    return Document(title="تقرير نشاط المطعم (إيراد)", sections=[summary, days, categories])


def _stock(payload):
    table = Section(
        title="أرصدة المخزون",
        columns=[
            _text("product_name", "الصنف"),
            _text("sku", "الكود"),
            _text("branch_name", "الفرع"),
            _text("warehouse_name", "المخزن"),
            _number("quantity", "الكمية"),
            _number("branch_quantity", "كمية الفرع"),
            _money("unit_cost", "تكلفة الوحدة"),
            _money("value", "القيمة"),
            _number("reorder_level", "حد إعادة الطلب"),
            _bool("low_stock", "مخزون منخفض"),
        ],
        rows=list(payload.get("rows") or []),
        totals={"value": payload.get("total_value")},
    )
    return Document(title="تقرير المخزون", sections=[table])


def _dead_stock(payload):
    summary = _kv(
        _pairs(
            ("حد الركود (يوم)", payload.get("threshold_days")),
            ("عدد الأصناف الراكدة", payload.get("count")),
            ("كمية المخزون الراكد", payload.get("total_quantity")),
            ("قيمة المخزون الراكد", payload.get("total_value")),
            ("قيمة المخزون كله", payload.get("inventory_value")),
            ("نسبة الراكد من المخزون %", payload.get("share_pct")),
        )
    )
    table = Section(
        title="الأصناف الراكدة",
        columns=[
            _text("product_name", "الصنف"),
            _text("sku", "الكود"),
            _text("branch_name", "الفرع"),
            _text("warehouse_name", "المخزن"),
            _number("quantity", "الكمية"),
            _money("unit_cost", "تكلفة الوحدة"),
            _money("value", "القيمة"),
            _date("last_movement_date", "آخر حركة"),
            _int("days_since_last_movement", "أيام بلا حركة"),
        ],
        rows=list(payload.get("rows") or []),
        totals={"value": payload.get("total_value")},
    )
    return Document(title="المخزون الراكد", sections=[summary, table])


def _inventory_turnover(payload):
    company = payload.get("company_totals") or {}
    items = payload.get("item_totals") or {}
    summary = _kv(
        _pairs(
            ("أيام الفترة", payload.get("period_days")),
            ("تكلفة البضاعة المباعة (قائمة الدخل)", company.get("cogs")),
            ("متوسط المخزون (الميزانية)", company.get("average_inventory")),
            ("معدل دوران المخزون", company.get("turnover")),
            ("أيام المخزون", company.get("days_on_hand")),
            ("مجموع تكلفة مبيعات الأصناف", items.get("cogs")),
            ("مجموع متوسط مخزون الأصناف", items.get("average_inventory")),
            ("دوران مجموع الأصناف", items.get("turnover")),
        )
    )
    table = Section(
        title="دوران المخزون لكل صنف",
        columns=[
            _text("product_name", "الصنف"),
            _text("sku", "الكود"),
            _number("quantity_sold", "الكمية المباعة"),
            _money("cogs", "تكلفة المبيعات"),
            _money("opening_value", "مخزون أول الفترة"),
            _money("closing_value", "مخزون آخر الفترة"),
            _money("average_value", "متوسط المخزون"),
            _number("turnover", "معدل الدوران"),
            _number("days_on_hand", "أيام المخزون"),
            _text("reason_ar", "ملاحظة"),
        ],
        rows=list(payload.get("rows") or []),
        totals={"cogs": items.get("cogs"), "average_value": items.get("average_inventory")},
    )
    return Document(title="دوران المخزون", sections=[summary, table])


def _working_capital(payload):
    summary = _kv(
        _pairs(
            ("تاريخ التقرير", payload.get("as_of")),
            ("الأصول المتداولة", payload.get("current_assets")),
            ("الخصوم المتداولة", payload.get("current_liabilities")),
            ("رأس المال العامل", payload.get("working_capital")),
            ("تاريخ المقارنة", payload.get("compare_as_of")),
            ("رأس المال العامل في تاريخ المقارنة", payload.get("prior_working_capital")),
            ("التغير", payload.get("change")),
            ("نسبة التداول", payload.get("current_ratio")),
        )
    )
    table = Section(
        title="بنود رأس المال العامل",
        columns=[
            _text("side_ar", "القسم"),
            _text("code", "الكود"),
            _text("name", "الحساب"),
            _money("amount", "المبلغ"),
            _money("prior_amount", "تاريخ المقارنة"),
            _money("change", "التغير"),
        ],
        rows=list(payload.get("rows") or []),
    )
    return Document(title="رأس المال العامل", sections=[summary, table])


def _period_comparison(payload):
    period_a = payload.get("period_a") or {}
    period_b = payload.get("period_b") or {}
    title = f"{period_a.get('from')} ← {period_a.get('to')} مقابل {period_b.get('from')} ← {period_b.get('to')}"
    summary = Section(
        title=title,
        columns=[
            _text("label_ar", "البند"),
            _money("period_a", "الفترة"),
            _money("period_b", "فترة المقارنة"),
            _money("change", "الفرق"),
            _number("change_pct", "نسبة التغير %"),
            _text("note_ar", "ملاحظة"),
        ],
        rows=list(payload.get("summary") or []),
    )
    detail = Section(
        title="تفصيل الحسابات",
        columns=[
            _text("section_label", "القسم"),
            _text("code", "الكود"),
            _text("name", "الحساب"),
            _money("period_a", "الفترة"),
            _money("period_b", "فترة المقارنة"),
            _money("change", "الفرق"),
            _number("change_pct", "نسبة التغير %"),
        ],
        rows=list(payload.get("rows") or []),
    )
    return Document(title="مقارنة فترة بفترة", sections=[summary, detail])


# ---------------------------------------------------------------------------
# ميزان المراجعة والتدفقات النقدية والنسب
# ---------------------------------------------------------------------------


def _trial_balance(payload):
    rows = list(payload.get("rows") or [])
    totals = payload.get("totals") or {}
    if rows and "prior_debit" in rows[0]:
        table = Section(
            title="ميزان المراجعة — مقارنة",
            columns=[
                _text("code", "الكود"),
                _text("account", "الحساب"),
                _money("debit", "مدين (حالي)"),
                _money("credit", "دائن (حالي)"),
                _money("balance", "الرصيد (حالي)"),
                _money("prior_debit", "مدين (سابق)"),
                _money("prior_credit", "دائن (سابق)"),
                _money("prior_balance", "الرصيد (سابق)"),
                _money("variance", "الفرق"),
            ],
            rows=rows,
            totals={
                "debit": totals.get("debit"),
                "credit": totals.get("credit"),
                "prior_debit": totals.get("prior_debit"),
                "prior_credit": totals.get("prior_credit"),
            },
        )
        return Document(title="ميزان المراجعة — مقارنة", sections=[table])
    table = Section(
        title="ميزان المراجعة",
        columns=[
            _text("code", "الكود"),
            _text("account", "الحساب"),
            _money("opening_debit", "رصيد أول المدة مدين"),
            _money("opening_credit", "رصيد أول المدة دائن"),
            _money("debit", "حركة مدين"),
            _money("credit", "حركة دائن"),
            _money("closing_debit", "رصيد آخر المدة مدين"),
            _money("closing_credit", "رصيد آخر المدة دائن"),
        ],
        rows=rows,
        totals={
            "opening_debit": totals.get("opening_debit"),
            "opening_credit": totals.get("opening_credit"),
            "debit": totals.get("debit"),
            "credit": totals.get("credit"),
            "closing_debit": totals.get("closing_debit"),
            "closing_credit": totals.get("closing_credit"),
        },
    )
    return Document(title="ميزان المراجعة", sections=[table])


_CASH_SECTIONS = (
    ("operating", "التدفقات التشغيلية"),
    ("investing", "التدفقات الاستثمارية"),
    ("financing", "التدفقات التمويلية"),
    ("transfers", "التحويلات بين الفروع"),
)


def _cash_flow(payload):
    if "comparison" in payload:
        comparison = payload.get("comparison") or {}
        labels = list(_CASH_SECTIONS) + [
            ("net_cash_flow", "صافي التدفق النقدي"),
            ("closing_cash", "رصيد النقدية آخر الفترة"),
        ]
        rows = []
        for key, label in labels:
            line = comparison.get(key) or {}
            rows.append(
                {
                    "label": label,
                    "current": line.get("current"),
                    "prior": line.get("prior"),
                    "variance": line.get("variance"),
                    "change_pct": line.get("change_pct"),
                }
            )
        table = Section(
            title="التدفقات النقدية — مقارنة",
            columns=[
                _text("label", "البند"),
                _money("current", "الفترة الحالية"),
                _money("prior", "سنة المقارنة"),
                _money("variance", "الفرق"),
                _percent("change_pct", "التغير %"),
            ],
            rows=rows,
        )
        return Document(
            title="قائمة التدفقات النقدية — مقارنة",
            sections=[table],
            # نفس تفسير خانة النسبة الفارغة في تصدير المقارنة.
            notes=[payload["change_pct_note_ar"]] if payload.get("change_pct_note_ar") else [],
        )
    rows = []
    for key, label in _CASH_SECTIONS:
        block = payload.get(key) or {}
        rows.append(
            {
                "label": label,
                "inflows": block.get("inflows"),
                "outflows": block.get("outflows"),
                "net": block.get("net"),
            }
        )
    table = Section(
        title="أقسام التدفقات النقدية",
        columns=[
            _text("label", "القسم"),
            _money("inflows", "التدفقات الداخلة"),
            _money("outflows", "التدفقات الخارجة"),
            _money("net", "الصافي"),
        ],
        rows=rows,
    )
    summary = _kv(
        _pairs(
            ("صافي التدفق النقدي", payload.get("net_cash_flow")),
            ("رصيد النقدية أول الفترة", payload.get("opening_cash")),
            ("رصيد النقدية آخر الفترة", payload.get("closing_cash")),
            ("فرق التحقق (يجب أن يكون صفرًا)", payload.get("check_difference")),
        )
    )
    document = Document(title="قائمة التدفقات النقدية", sections=[table, summary])
    if payload.get("method"):
        document.notes.append(f"طريقة الإعداد: {payload['method']}")
    return document


_RATIO_COMPONENT_LABELS = (
    ("current_assets", "الأصول المتداولة"),
    ("inventory", "المخزون"),
    ("current_liabilities", "الخصوم المتداولة"),
    ("total_assets", "إجمالي الأصول"),
    ("total_liabilities", "إجمالي الخصوم"),
    ("total_equity", "إجمالي حقوق الملكية"),
    ("revenue", "الإيرادات"),
    ("gross_profit", "مجمل الربح"),
    ("net_income", "صافي الربح"),
    ("cogs", "تكلفة البضاعة المباعة"),
    ("receivables", "العملاء"),
    ("payables", "الموردون"),
)


# البنود التي تُحسب نسبها على متوسط أول وآخر الفترة (بنفس مفاتيح الخدمة).
_RATIO_AVERAGED_LABELS = (
    ("inventory", "المخزون"),
    ("receivables", "العملاء"),
    ("payables", "الموردون"),
    ("total_assets", "إجمالي الأصول"),
    ("total_equity", "إجمالي حقوق الملكية"),
)


def _ratios(payload):
    table = Section(
        title="النسب المالية",
        columns=[
            _text("label_ar", "النسبة"),
            _text("category_ar", "التصنيف"),
            _text("formula_ar", "المعادلة"),
            _text("basis_ar", "الأساس"),
            _number("value", "القيمة الحالية"),
            _number("prior_value", "قيمة سنة المقارنة"),
            _number("change", "التغير"),
        ],
        rows=list(payload.get("ratios") or []),
    )
    components = Section(
        title="مكونات النسب",
        columns=[
            _text("label", "البند"),
            _money("current", "الفترة الحالية"),
            _money("prior", "سنة المقارنة"),
        ],
        rows=[
            {
                "label": label,
                "current": (payload.get("components") or {}).get(key),
                "prior": (payload.get("prior_components") or {}).get(key),
            }
            for key, label in _RATIO_COMPONENT_LABELS
        ],
    )
    averaging = payload.get("averaging") or {}
    averaged = Section(
        title="أرصدة أول وآخر الفترة والمتوسط",
        columns=[
            _text("label", "البند"),
            _money("opening", "أول الفترة"),
            _money("closing", "آخر الفترة"),
            _money("average", "المتوسط"),
        ],
        rows=[
            {
                "label": label,
                **(averaging.get("components") or {}).get(key, {}),
            }
            for key, label in _RATIO_AVERAGED_LABELS
        ],
        note=averaging.get("note_ar") or "",
    )
    document = Document(title="النسب المالية", sections=[table, components, averaged])
    if averaging.get("note_ar"):
        document.notes.append(averaging["note_ar"])
    if averaging.get("prior_note_ar"):
        document.notes.append(f"سنة المقارنة: {averaging['prior_note_ar']}")
    return document


# ---------------------------------------------------------------------------
# التقارير الضريبية
# ---------------------------------------------------------------------------


def _payroll_tax(payload):
    totals = payload.get("totals") or {}
    rows = list(payload.get("rows") or [])
    row_keys = {key for row in rows for key in row}
    columns = [
        _text("employee_code", "كود الموظف"),
        _text("employee_name", "الموظف"),
        _date("period_start", "بداية الدورة"),
        _date("period_end", "نهاية الدورة"),
        _money("gross", "الإجمالي"),
        _money("taxable_base", "الوعاء الخاضع"),
        _money("tax", "الضريبة"),
    ]
    # بند ١٨: ضريبة المكافأة (فرق سنوي) مدموجة داخل «الضريبة»، فبلا عمود
    # يميّزها يقرأها المراجع ضريبة شرائح. تُضاف لو الرد يحملها فقط، فلا
    # يظهر عمود فاضي على رد قديم.
    if "bonus_tax" in row_keys:
        columns.append(_money("bonus_tax", "منها ضريبة مكافأة"))
    # بند ١٧: «الضريبة» تشمل دورات معتمدة غير مرحّلة — بلا وسم الترحيل
    # تُقرأ كالتزام قائم في 2110 وهي ليست كذلك بعد.
    if "posted" in row_keys:
        columns.append(_bool("posted", "مرحّل للدفتر"))
    columns.extend(
        [
            _money("tax_settlement", "تسوية ضريبية سنوية"),
            _money("net_pay", "الصافي"),
        ]
    )
    table_totals = {
        "gross": totals.get("gross"),
        "taxable_base": totals.get("taxable_base"),
        "tax": totals.get("tax"),
        "net_pay": totals.get("net_pay"),
    }
    if "bonus_tax" in row_keys:
        table_totals["bonus_tax"] = totals.get("bonus_tax")
    table = Section(
        title="ضريبة كسب العمل على الرواتب",
        columns=columns,
        rows=rows,
        totals=table_totals,
    )
    summary_pairs = _pairs(
        ("البلد", payload.get("country_name_ar")),
        ("جدول الضريبة المطبَّق", payload.get("tax_table")),
        ("المرجع القانوني", payload.get("tax_law_reference")),
        ("عدد الموظفين", totals.get("employee_count")),
        ("عدد الدورات", totals.get("cycle_count")),
    )
    # مطابقة الدفتر (بند ١٧): المرحّل مقابل حركة 2110 داخل الفترة. تُضاف
    # فقط لو الرد يحمل مجاميع المطابقة.
    if any(key in totals for key in ("tax_posted", "tax_unposted", "ledger_tax", "ledger_tax_difference")):
        summary_pairs.extend(
            _pairs(
                ("الضريبة المرحّلة", totals.get("tax_posted")),
                ("الضريبة غير المرحّلة", totals.get("tax_unposted")),
                ("ضريبة كسب العمل في الدفتر (2110)", totals.get("ledger_tax")),
                ("فرق التقرير عن الدفتر", totals.get("ledger_tax_difference")),
            )
        )
    summary = _kv(summary_pairs)
    document = Document(title="تقرير ضريبة كسب العمل", sections=[table, summary])
    if payload.get("note_ar"):
        document.notes.append(payload["note_ar"])
    return document


def _social_insurance(payload):
    totals = payload.get("totals") or {}
    rows = list(payload.get("rows") or [])
    row_keys = {key for row in rows for key in row}
    columns = [
        _text("employee_code", "كود الموظف"),
        _text("employee_name", "الموظف"),
        _date("period_start", "بداية الدورة"),
        _date("period_end", "نهاية الدورة"),
        _money("insurance_base", "الأساس التأميني (معاش/ساند)"),
    ]
    if payload.get("country") == "SA":
        # فرع الأخطار المهنية موجود في GOSI وحدها: عموداه بلا معنى في مصر.
        columns.extend(
            [
                _money("hazard_base", "أجر الأخطار المهنية"),
                _text("hazard_rate", "نسبة الأخطار %"),
            ]
        )
    columns.extend(
        [
            _money("insurance_wage", "الأجر الخاضع"),
            _percent("employee_rate", "نسبة الموظف %"),
            _percent("employer_rate", "نسبة صاحب العمل %"),
            _money("employee_share", "حصة الموظف"),
            _money("employer_share", "حصة صاحب العمل"),
        ]
    )
    # بند ١٨: تأمينات الإجازة بدون راتب المحمَّلة على الموظف (INS-RECV)
    # صارت سطرًا في الرد — بلا عمودها يقل المطبوع عن التزام 2210.
    if "insurance_receivable" in row_keys:
        columns.append(_money("insurance_receivable", "تأمينات يتحملها الموظف (مديونية)"))
    table_totals = {
        "employee_share": totals.get("employee_share"),
        "employer_share": totals.get("employer_share"),
    }
    if "insurance_receivable" in row_keys:
        table_totals["insurance_receivable"] = totals.get("insurance_receivable")
    table = Section(
        title="التأمينات الاجتماعية",
        columns=columns,
        rows=rows,
        totals=table_totals,
    )
    summary_pairs = _pairs(
        ("البلد", payload.get("country_name_ar")),
        ("النظام المطبَّق", payload.get("system_name_ar")),
        ("إجمالي الحصتين", totals.get("total")),
        ("عدد الموظفين", totals.get("employee_count")),
        ("عدد الدورات", totals.get("cycle_count")),
    )
    # مطابقة الدفتر (بند ١٧): المرحّل مقابل حركة 2210 داخل الفترة.
    if any(
        key in totals
        for key in (
            "total_liability",
            "posted_liability",
            "unposted_liability",
            "ledger_insurance",
            "ledger_insurance_difference",
        )
    ):
        summary_pairs.extend(
            _pairs(
                ("إجمالي الالتزام (2210)", totals.get("total_liability")),
                ("المرحّل من الالتزام", totals.get("posted_liability")),
                ("غير المرحّل من الالتزام", totals.get("unposted_liability")),
                ("التأمينات في الدفتر (2210)", totals.get("ledger_insurance")),
                ("فرق التقرير عن الدفتر", totals.get("ledger_insurance_difference")),
            )
        )
    summary = _kv(summary_pairs)
    document = Document(title="تقرير التأمينات الاجتماعية", sections=[table, summary])
    if payload.get("note_ar"):
        document.notes.append(payload["note_ar"])
    return document


_TAX_OUTPUT_LABELS = (
    ("sales_invoices", "عدد فواتير البيع"),
    ("sales_subtotal", "إجمالي المبيعات قبل الضريبة"),
    ("sales_tax", "ضريبة المبيعات"),
    ("sales_returns", "عدد مرتجعات البيع"),
    ("sales_returns_tax", "ضريبة المرتجعات"),
    ("contracting_billings", "عدد مستخلصات المقاولات"),
    ("contracting_subtotal", "قيمة المستخلصات قبل الضريبة"),
    ("contracting_tax", "ضريبة المستخلصات"),
    ("net_output_tax", "صافي ضريبة المخرجات"),
)

_TAX_INPUT_LABELS = (
    ("purchase_invoices", "عدد فواتير الشراء"),
    ("purchase_subtotal", "إجمالي المشتريات قبل الضريبة"),
    ("purchase_tax", "ضريبة المشتريات"),
    ("purchase_tax_recoverable", "الضريبة القابلة للخصم"),
    ("purchase_tax_non_recoverable", "الضريبة غير القابلة للخصم"),
    ("purchase_returns", "عدد مرتجعات الشراء"),
    ("purchase_returns_tax", "ضريبة مرتجعات الشراء"),
    ("purchase_returns_tax_non_recoverable", "ضريبة المرتجعات غير القابلة للخصم"),
    ("net_input_tax", "صافي ضريبة المدخلات"),
)

_COUNT_KEYS = {"sales_invoices", "sales_returns", "contracting_billings", "purchase_invoices", "purchase_returns"}


def _tax_rows(mapping, labels):
    rows = []
    for key, label in labels:
        rows.append({"label": label, "value": (mapping or {}).get(key), "kind": INT if key in _COUNT_KEYS else MONEY})
    return rows


def _sales_tax(payload):
    output = Section(
        title="ضريبة المخرجات",
        columns=[_text("label", "البند"), Column("value", "القيمة", AUTO)],
        rows=_tax_rows(payload.get("output"), _TAX_OUTPUT_LABELS),
    )
    tax_input = Section(
        title="ضريبة المدخلات",
        columns=[_text("label", "البند"), Column("value", "القيمة", AUTO)],
        rows=_tax_rows(payload.get("input"), _TAX_INPUT_LABELS),
    )
    net = _kv(
        _pairs(
            ("صافي الضريبة المستحقة", payload.get("net_payable")),
            ("الصافي في صالح الشركة (رصيد دائن)", payload.get("net_is_credit")),
        )
    )
    monthly = Section(
        title="الضريبة شهريًا",
        columns=[
            _text("month", "الشهر"),
            _money("output_tax", "ضريبة المخرجات"),
            _money("input_tax", "ضريبة المدخلات"),
            _money("net", "الصافي"),
        ],
        rows=list(payload.get("monthly") or []),
    )
    document = Document(title="تقرير ضريبة المبيعات (القيمة المضافة)", sections=[output, tax_input, net, monthly])
    for note in (payload.get("branch_scope_note_ar"), payload.get("note_ar")):
        if note:
            document.notes.append(note)
    return document


# ---------------------------------------------------------------------------
# دفتر الأستاذ وكشف الشريك والمصروفات التحليلية
# ---------------------------------------------------------------------------


def _general_ledger(payload):
    summary = _kv(
        _pairs(
            ("الحساب", f"{payload.get('account', '')} — {payload.get('account_name', '')}".strip(" —")),
            ("رصيد أول المدة", payload.get("opening_balance")),
            ("إجمالي مدين الفترة", (payload.get("totals") or {}).get("debit")),
            ("إجمالي دائن الفترة", (payload.get("totals") or {}).get("credit")),
            ("رصيد آخر المدة", payload.get("closing_balance")),
        )
    )
    table = Section(
        title="حركة الحساب",
        columns=[
            _date("date", "التاريخ"),
            _text("entry_number", "رقم القيد"),
            _text("description", "البيان"),
            _money("debit", "مدين"),
            _money("credit", "دائن"),
            _money("balance", "الرصيد"),
        ],
        rows=list(payload.get("lines") or []),
        totals={
            "debit": (payload.get("totals") or {}).get("debit"),
            "credit": (payload.get("totals") or {}).get("credit"),
        },
    )
    document = Document(title="دفتر الأستاذ العام", sections=[summary, table])
    pagination = payload.get("pagination")
    if pagination:
        document.notes.append(
            "هذا الملف يحتوي الصفحة المطلوبة فقط كما في الشاشة — للتصدير الكامل اطلب التصدير بلا ترقيم صفحات."
        )
    return document


def _partner_statement(payload):
    partner_label = "المورّد" if payload.get("partner_type") == "supplier" else "العميل"
    summary = _kv(
        _pairs(
            (partner_label, payload.get("partner_name")),
            ("رصيد أول المدة", payload.get("opening_balance")),
            ("إجمالي مدين الفترة", (payload.get("totals") or {}).get("debit")),
            ("إجمالي دائن الفترة", (payload.get("totals") or {}).get("credit")),
            ("رصيد آخر المدة", payload.get("closing_balance")),
        )
    )
    table = Section(
        title="حركة الحساب",
        columns=[
            _date("date", "التاريخ"),
            _text("doc_type", "نوع المستند"),
            _text("number", "الرقم"),
            _money("debit", "مدين"),
            _money("credit", "دائن"),
            _money("balance", "الرصيد"),
        ],
        rows=list(payload.get("lines") or []),
        totals={
            "debit": (payload.get("totals") or {}).get("debit"),
            "credit": (payload.get("totals") or {}).get("credit"),
        },
    )
    sections = [summary, table]
    advance_lines = list(payload.get("advance_lines") or [])
    if advance_lines:
        sections.append(
            Section(
                title="حركة السلف",
                columns=[
                    _date("date", "التاريخ"),
                    _text("doc_type", "نوع المستند"),
                    _text("number", "الرقم"),
                    _money("amount", "المبلغ"),
                    _money("balance", "الرصيد"),
                ],
                rows=advance_lines,
            )
        )
        sections.append(
            _kv(
                _pairs(
                    ("رصيد السلف أول المدة", payload.get("advance_opening_balance")),
                    ("رصيد السلف آخر المدة", payload.get("advance_closing_balance")),
                )
            )
        )
    return Document(title=f"كشف حساب {partner_label}", sections=sections)


def _partners_movements(payload):
    """حركات العملاء والموردين — جدول واحد لكل الأطراف."""
    totals = payload.get("totals") or {}
    summary = _kv(
        _pairs(
            ("عدد الحركات", payload.get("row_count")),
            ("عدد الأطراف", payload.get("partners_count")),
            ("إجمالي مدين", totals.get("debit")),
            ("إجمالي دائن", totals.get("credit")),
        )
    )
    table = Section(
        title="حركات العملاء والموردين",
        columns=[
            _date("date", "التاريخ"),
            _text("partner_name", "الطرف"),
            _text("partner_type", "النوع"),
            _text("doc_type", "نوع الحركة"),
            _text("number", "المستند"),
            _money("debit", "مدين"),
            _money("credit", "دائن"),
            _money("balance", "الرصيد بعد الحركة"),
        ],
        rows=list(payload.get("rows") or []),
        totals={"debit": totals.get("debit"), "credit": totals.get("credit")},
    )
    return Document(title="حركات العملاء والموردين", sections=[summary, table])


def _analytical_expenses(payload):
    sections = []
    for center in payload.get("centers") or []:
        title = center.get("name") or "بدون مركز تكلفة"
        if center.get("code"):
            title = f"{center['code']} — {title}"
        sections.append(
            Section(
                title=title,
                columns=[_text("code", "كود الحساب"), _text("name", "الحساب"), _money("amount", "المبلغ")],
                rows=list(center.get("accounts") or []),
                totals={"amount": center.get("total")},
            )
        )
    sections.append(_kv(_pairs(("الإجمالي العام", payload.get("grand_total")))))
    return Document(title="المصروفات التحليلية حسب مركز التكلفة", sections=sections)


# ---------------------------------------------------------------------------
# تحليلات المشتريات
# ---------------------------------------------------------------------------


def _purchase_by_supplier(payload):
    table = Section(
        title="المشتريات حسب المورّد",
        columns=[
            _text("supplier_name", "المورّد"),
            _int("invoice_count", "عدد الفواتير"),
            _money("total", "الإجمالي"),
        ],
        rows=list(payload.get("rows") or []),
        totals={"total": payload.get("grand_total")},
    )
    return Document(title="المشتريات حسب المورّد", sections=[table])


def _purchase_by_product(payload):
    table = Section(
        title="المشتريات حسب الصنف",
        columns=[
            _text("product_name", "الصنف"),
            _text("sku", "الكود"),
            _text("category", "التصنيف"),
            _number("quantity", "الكمية"),
            _money("total", "الإجمالي"),
        ],
        rows=list(payload.get("rows") or []),
        totals={"total": payload.get("grand_total")},
    )
    return Document(title="المشتريات حسب الصنف", sections=[table])


def _purchase_price_variance(payload):
    table = Section(
        title="تغير أسعار الشراء",
        columns=[
            _text("order_number", "أمر الشراء"),
            _date("order_date", "التاريخ"),
            _text("supplier_name", "المورّد"),
            _text("product_name", "الصنف"),
            _money("old_price", "السعر القديم"),
            _money("new_price", "السعر الجديد"),
            _percent("variance_percent", "نسبة التغير %"),
        ],
        rows=list(payload.get("rows") or []),
    )
    summary = _kv(_pairs(("عدد الحالات", payload.get("count"))))
    return Document(title="تغير أسعار الشراء", sections=[table, summary])


def _purchase_on_time_delivery(payload):
    table = Section(
        title="الالتزام بمواعيد التوريد",
        columns=[
            _text("order_number", "أمر الشراء"),
            _date("order_date", "التاريخ"),
            _text("supplier_name", "المورّد"),
            _date("first_receipt_date", "تاريخ أول استلام"),
            _number("days_to_receive", "عدد الأيام"),
            _bool("on_time", "في الموعد"),
        ],
        rows=list(payload.get("rows") or []),
    )
    summary = _kv(
        _pairs(
            ("عدد الأوامر", payload.get("order_count")),
            ("في الموعد", payload.get("on_time_count")),
            ("متأخرة", payload.get("late_count")),
            ("متوسط أيام الاستلام", payload.get("avg_days_to_receive")),
        )
    )
    return Document(title="الالتزام بمواعيد التوريد", sections=[table, summary])


def _top_suppliers(payload):
    table = Section(
        title="أكبر الموردين",
        columns=[
            _text("supplier_name", "المورّد"),
            _int("invoice_count", "عدد الفواتير"),
            _money("total", "الإجمالي"),
        ],
        rows=list(payload.get("rows") or []),
        totals={"total": payload.get("grand_total")},
    )
    return Document(title="أكبر الموردين", sections=[table])


# ---------------------------------------------------------------------------
# لوحة المعلومات (ملخص إداري)
# ---------------------------------------------------------------------------

_AR_BUCKETS = (
    ("current", "حتى تاريخه"),
    ("1_30", "1-30 يوم"),
    ("31_60", "31-60 يوم"),
    ("61_90", "61-90 يوم"),
    ("over_90", "أكثر من 90 يومًا"),
)


def _dashboard_summary(payload):
    counts = payload.get("counts") or {}
    trial = payload.get("trial_balance_totals") or {}
    retail = payload.get("today_retail_sales") or {}
    indicators = _kv(
        _pairs(
            ("عدد الأصناف", counts.get("products")),
            ("عدد العملاء", counts.get("customers")),
            ("عدد الفواتير المرحّلة", counts.get("invoices")),
            ("إجمالي الخزينة", payload.get("treasury_total")),
            ("إجمالي مدين ميزان المراجعة", trial.get("debit")),
            ("إجمالي دائن ميزان المراجعة", trial.get("credit")),
            ("إيراد اليوم", payload.get("today_revenue")),
            ("إيراد الشهر", payload.get("month_revenue")),
            ("إيراد آخر (غير النشاط)", payload.get("month_other_revenue")),
            ("مصروفات الشهر", payload.get("month_expenses")),
            ("صافي ربح الشهر", payload.get("month_net")),
            ("إجمالي ذمم العملاء", payload.get("ar_total")),
            ("مبيعات التجزئة اليوم (قيمة)", retail.get("total")),
            ("مبيعات التجزئة اليوم (عدد)", retail.get("count")),
        )
    )
    buckets = Section(
        title="أعمار ذمم العملاء",
        columns=[_text("label", "الشريحة"), _money("value", "القيمة")],
        rows=[{"label": label, "value": (payload.get("ar_buckets") or {}).get(key)} for key, label in _AR_BUCKETS],
    )
    top_products = Section(
        title="أعلى الأصناف مبيعًا",
        columns=[
            _text("product_name", "الصنف"),
            _number("quantity", "الكمية"),
            _money("revenue", "الإيراد"),
        ],
        rows=list(payload.get("top_products") or []),
    )
    low_stock = Section(
        title="أصناف تحت حد إعادة الطلب",
        columns=[
            _text("product_name", "الصنف"),
            _text("sku", "الكود"),
            _number("quantity", "الكمية"),
            _number("reorder_level", "حد إعادة الطلب"),
        ],
        rows=list(payload.get("low_stock") or []),
    )
    return Document(title="لوحة المعلومات — ملخص إداري", sections=[indicators, buckets, top_products, low_stock])


# ---------------------------------------------------------------------------
# الشكل التلقائي لأي تقرير بلا مواصفة مخصصة
# ---------------------------------------------------------------------------

_AUTO_LABELS = {
    "code": "الكود",
    "name": "الاسم",
    "name_ar": "الاسم",
    "label": "البند",
    "label_ar": "البند",
    "date": "التاريخ",
    "month": "الشهر",
    "period": "الفترة",
    "period_start": "من",
    "period_end": "إلى",
    "status": "الحالة",
    "kind": "النوع",
    "count": "العدد",
    "total": "الإجمالي",
    "amount": "المبلغ",
    "quantity": "الكمية",
    "value": "القيمة",
    "debit": "مدين",
    "credit": "دائن",
    "balance": "الرصيد",
    "net": "الصافي",
    "note": "ملاحظة",
    "notes": "ملاحظات",
}


def _auto_label(key):
    return _AUTO_LABELS.get(key) or str(key).replace("_", " ")


def auto_document(title, payload):
    """تقرير بأي شكل: قواميس مفردة كبند/قيمة، وقوائم السجلات كجداول."""
    if not isinstance(payload, dict):
        return Document(title=title, sections=[_kv(_pairs(("القيمة", payload)))])
    sections = []
    scalars = []
    for key, value in payload.items():
        if key in ("company", "branch_id") or value is None:
            continue
        if isinstance(value, (list, tuple)) and value and isinstance(value[0], dict):
            columns = [Column(column_key, _auto_label(column_key), AUTO) for column_key in value[0].keys()]
            sections.append(Section(title=_auto_label(key), columns=columns, rows=list(value)))
        elif isinstance(value, dict):
            rows = [
                {"label": _auto_label(sub_key), "value": sub_value, "kind": AUTO}
                for sub_key, sub_value in value.items()
                if not isinstance(sub_value, (dict, list))
            ]
            if rows:
                sections.append(
                    Section(
                        title=_auto_label(key),
                        columns=[_text("label", "البند"), Column("value", "القيمة", AUTO)],
                        rows=rows,
                    )
                )
        elif isinstance(value, (str, int, float, bool)) or hasattr(value, "isoformat"):
            scalars.append({"label": _auto_label(key), "value": value, "kind": AUTO})
    if scalars:
        sections.insert(
            0, Section(title="ملخص", columns=[_text("label", "البند"), Column("value", "القيمة", AUTO)], rows=scalars)
        )
    return Document(title=title, sections=sections)


# ---------------------------------------------------------------------------
# السجل: مفتاح التقرير ← (عنوانه، دالة البناء)
# ---------------------------------------------------------------------------


def _patient_statement(payload):
    summary = _kv(
        _pairs(
            ("المريض", payload.get("patient_name")),
            ("من", payload.get("date_from")),
            ("إلى", payload.get("date_to")),
            ("رصيد افتتاحي", payload.get("opening_balance")),
            ("إجمالي الفواتير (حصة المريض)", payload.get("total_charged")),
            ("إجمالي التحصيلات", payload.get("total_paid")),
            ("رصيد ختامي", payload.get("closing_balance")),
            ("حصة التأمين (للعلم)", payload.get("insurance_share_total")),
        )
    )
    table = Section(
        title="حركة الحساب",
        columns=[
            _date("date", "التاريخ"),
            _text("kind_ar", "المستند"),
            _text("reference", "الرقم"),
            _text("description", "البيان"),
            _money("debit", "مدين"),
            _money("credit", "دائن"),
            _money("balance", "الرصيد"),
            _money("insurance_share", "حصة التأمين"),
        ],
        rows=list(payload.get("rows") or []),
        totals={"debit": payload.get("total_charged"), "credit": payload.get("total_paid")},
    )
    return Document(title="كشف حساب مريض", sections=[summary, table])


def _project_profitability(payload):
    totals = payload.get("totals") or {}
    summary = _kv(
        _pairs(
            ("عدد المشاريع", payload.get("count")),
            ("قيمة العقود", totals.get("contract_value")),
            ("الإيراد المعتمد", totals.get("revenue")),
            ("إجمالي التكاليف", totals.get("total_cost")),
            ("مجمل الربح", totals.get("gross_profit")),
            ("هامش الربح %", payload.get("total_margin_pct")),
            ("مشاريع خاسرة", payload.get("loss_projects")),
            ("مشاريع تجاوزت الميزانية", payload.get("over_budget_projects")),
        )
    )
    table = Section(
        title="ربحية المشاريع",
        columns=[
            _text("project_name", "المشروع"),
            _text("client_name", "العميل"),
            _money("contract_value", "قيمة العقد"),
            _money("revenue", "الإيراد"),
            _money("total_cost", "التكاليف"),
            _money("gross_profit", "مجمل الربح"),
            _number("margin_pct", "الهامش %"),
            _money("outstanding", "غير محصّل"),
            _money("estimate_at_completion", "التكلفة عند الإتمام"),
        ],
        rows=list(payload.get("rows") or []),
        totals={
            "contract_value": totals.get("contract_value"),
            "revenue": totals.get("revenue"),
            "total_cost": totals.get("total_cost"),
            "gross_profit": totals.get("gross_profit"),
            "outstanding": totals.get("outstanding"),
        },
    )
    return Document(title="ربحية المشاريع", sections=[summary, table])


def _subcontractor_statement(payload):
    summary = _kv(
        _pairs(
            ("مقاول الباطن", payload.get("subcontractor_name")),
            ("من", payload.get("date_from")),
            ("إلى", payload.get("date_to")),
            ("رصيد افتتاحي", payload.get("opening_balance")),
            ("إجمالي الشهادات المعتمدة", payload.get("total_certified")),
            ("إجمالي المدفوع", payload.get("total_paid")),
            ("رصيد ختامي", payload.get("closing_balance")),
        )
    )
    movement = Section(
        title="حركة الحساب",
        columns=[
            _date("date", "التاريخ"),
            _text("kind_ar", "المستند"),
            _text("contract", "العقد"),
            _text("reference", "الرقم"),
            _text("description", "البيان"),
            _money("debit", "مدين"),
            _money("credit", "دائن"),
            _money("balance", "الرصيد"),
        ],
        rows=list(payload.get("rows") or []),
        totals={"debit": payload.get("total_paid"), "credit": payload.get("total_certified")},
    )
    contracts = Section(
        title="العقود والمحجوز",
        columns=[
            _text("number", "رقم العقد"),
            _text("title", "العنوان"),
            _text("project", "المشروع"),
            _money("amount", "قيمة العقد"),
            _money("certified", "المعتمد"),
            _money("paid", "المدفوع"),
            _money("balance", "الرصيد"),
            _money("retention_withheld", "محجوز محتجَز"),
            _money("retention_released", "محجوز مصروف"),
            _money("retention_remaining", "محجوز متبقٍ"),
        ],
        rows=list(payload.get("contracts") or []),
    )
    reconciliation = payload.get("reconciliation") or {}
    check = _kv(
        _pairs(
            ("رصيد المستندات", reconciliation.get("documents_balance")),
            ("رصيد الدفتر (2000)", reconciliation.get("ledger_balance")),
            ("الفرق", reconciliation.get("difference")),
        )
    )
    return Document(
        title="كشف حساب مقاول باطن",
        sections=[summary, movement, contracts, check],
    )


def _service_contract_profitability(payload):
    totals = payload.get("totals") or {}
    unallocated = payload.get("unallocated") or {}
    summary = _kv(
        _pairs(
            ("من", payload.get("date_from")),
            ("إلى", payload.get("date_to")),
            ("عدد العقود", payload.get("count")),
            ("الإيراد المفوتر", totals.get("revenue")),
            ("المرتجعات", totals.get("returns")),
            ("تكلفة الخامات", totals.get("materials_cost")),
            ("تكلفة العمالة", totals.get("labor_cost")),
            ("إجمالي التكلفة", totals.get("total_cost")),
            ("الربح", totals.get("profit")),
            ("هامش الربح %", payload.get("total_margin_pct")),
            ("عقود خاسرة", payload.get("loss_contracts")),
            ("غير موزّع (خامات + عمالة)", unallocated.get("total_cost")),
        )
    )
    table = Section(
        title="ربحية العقود",
        columns=[
            _text("title", "العقد"),
            _text("customer", "العميل"),
            _int("orders", "أوامر"),
            _int("unbilled_orders", "أوامر غير مفوترة"),
            _money("revenue", "الإيراد"),
            _money("materials_cost", "خامات"),
            _money("labor_cost", "عمالة"),
            _money("total_cost", "إجمالي التكلفة"),
            _money("profit", "الربح"),
            _money("margin_pct", "الهامش %"),
        ],
        rows=list(payload.get("rows") or []),
        totals={
            "revenue": totals.get("revenue"),
            "materials_cost": totals.get("materials_cost"),
            "labor_cost": totals.get("labor_cost"),
            "total_cost": totals.get("total_cost"),
            "profit": totals.get("profit"),
        },
    )
    return Document(title="ربحية العقود الخدمية", sections=[summary, table])


def _owner_profitability(payload):
    totals = payload.get("totals") or {}
    summary = _kv(
        _pairs(
            ("من", payload.get("date_from")),
            ("إلى", payload.get("date_to")),
            ("عدد أصحاب العربيات", payload.get("count")),
            ("إيراد النقل", totals.get("client_revenue")),
            ("مستحق الأصحاب", totals.get("owner_entitlement")),
            ("ربح الشركة", totals.get("company_profit")),
            ("هامش الربح %", payload.get("total_margin_pct")),
            ("صافي المدفوع", totals.get("net_paid")),
            ("بوالص غير مسوّاة", totals.get("unsettled_waybills")),
            ("قيمة غير مسوّاة (اسمية)", totals.get("unsettled_nominal")),
        )
    )
    table = Section(
        title="ربحية أصحاب العربيات",
        columns=[
            _text("owner_name", "صاحب العربية"),
            _int("waybills", "بوالص"),
            _money("client_revenue", "إيراد النقل"),
            _money("owner_entitlement", "مستحق الصاحب"),
            _money("company_profit", "ربح الشركة"),
            _money("margin_pct", "الهامش %"),
            _money("withholding", "محتجَز"),
            _money("custody", "عهد"),
            _money("claims", "مطالبات"),
            _money("advances", "دفعات مقدمة"),
            _money("net_paid", "صافي مدفوع"),
            _int("unsettled_waybills", "غير مسوّى"),
        ],
        rows=list(payload.get("rows") or []),
        totals={
            "client_revenue": totals.get("client_revenue"),
            "owner_entitlement": totals.get("owner_entitlement"),
            "company_profit": totals.get("company_profit"),
            "withholding": totals.get("withholding"),
            "custody": totals.get("custody"),
            "claims": totals.get("claims"),
            "advances": totals.get("advances"),
            "net_paid": totals.get("net_paid"),
        },
    )
    return Document(title="ربحية أصحاب العربيات بصافي التسوية", sections=[summary, table])


# ---------------------------------------------------------------------------
# تقارير المرتبات: المكافآت · العلاوات · دورة المرتبات المجمّعة
# ---------------------------------------------------------------------------


def _bonus_report(payload):
    totals = payload.get("totals") or {}
    section = Section(
        title="المكافآت",
        columns=[
            _text("employee_code", "الكود"),
            _text("employee_name", "الموظف"),
            _text("department_name", "القسم"),
            _text("calculation_label", "النوع"),
            _money("basic", "الأساس"),
            _money("amount", "المبلغ"),
            _text("run_title", "الدورة"),
            _text("run_status_label", "الحالة"),
        ],
        rows=list(payload.get("rows") or []),
        totals={
            "employee_name": f"الإجمالي ({totals.get('employee_count', 0)} موظف)",
            "amount": totals.get("amount"),
        },
    )
    document = Document(title="تقرير المكافآت", sections=[section])
    if payload.get("basis_note"):
        document.notes.append(payload["basis_note"])
    return document


def _separate_sheet(payload):
    """كشف الإضافي/الجمع — نفس أعمدة الشاشة والطباعة."""
    totals = payload.get("totals") or {}
    input_label = payload.get("input_label") or "المدخل"
    section = Section(
        title=payload.get("kind_label") or "كشف",
        columns=[
            _text("serial", "م"),
            _text("employee_name", "اسم الموظف"),
            _money("basic_salary", "الأساسي"),
            _text("input_value", input_label),
            _money("amount", "المستحق"),
        ],
        rows=list(payload.get("rows") or []),
        totals={
            "employee_name": f"الإجمالي ({totals.get('count', 0)} موظف)",
            "amount": totals.get("amount"),
        },
    )
    return Document(title=payload.get("kind_label") or "كشف", sections=[section])


def _salary_increase_report(payload):
    totals = payload.get("totals") or {}
    section = Section(
        title="العلاوات",
        columns=[
            _text("employee_code", "الكود"),
            _text("employee_name", "الموظف"),
            _text("department_name", "القسم"),
            _text("contract_type_label", "نوع العقد"),
            _money("previous_salary", "الراتب قبل"),
            _money("increase", "الزيادة"),
            _money("new_salary", "الراتب بعد"),
            _date("effective_date", "تاريخ السريان"),
            _text("decision_title", "القرار"),
        ],
        rows=list(payload.get("rows") or []),
        totals={
            "employee_name": f"الإجمالي ({totals.get('employee_count', 0)} موظف)",
            "previous_salary": totals.get("previous"),
            "increase": totals.get("increase"),
            "new_salary": totals.get("new"),
        },
    )
    document = Document(title="تقرير العلاوات", sections=[section])
    if payload.get("basis_note"):
        document.notes.append(payload["basis_note"])
    return document


def _payroll_cycle_report(payload):
    cycle = payload.get("cycle") or {}
    totals = payload.get("totals") or {}
    header = Section(
        title="رأس الدورة",
        columns=[_text("label", "البند"), _text("value", "القيمة")],
        rows=[
            {"label": "الفترة", "value": f"{cycle.get('period_start', '')} ← {cycle.get('period_end', '')}"},
            {"label": "تاريخ الصرف", "value": cycle.get("payment_date", "")},
            {"label": "الحالة", "value": cycle.get("status_label", "")},
            {"label": "الفرع", "value": payload.get("branch_name") or "كل الفروع"},
        ],
    )
    summary = Section(
        title="الإجماليات",
        columns=[_text("label", "البند"), _money("value", "المبلغ")],
        rows=[
            {"label": "إجمالي الاستحقاقات", "value": totals.get("earnings")},
            {"label": "الاستقطاعات (منها التأمينات والضريبة)", "value": totals.get("deductions")},
            {"label": "منها: تأمينات الموظف", "value": totals.get("insurance_employee")},
            {"label": "منها: ضريبة كسب العمل", "value": totals.get("tax")},
            {"label": "حصة صاحب العمل (خارج الاستقطاعات)", "value": totals.get("employer_share")},
            {"label": "صافي المستحق", "value": totals.get("net_pay")},
            {"label": "عدد الموظفين", "value": str(totals.get("employee_count", 0))},
        ],
    )
    items = Section(
        title="تفصيل بالبنود",
        columns=[
            _text("kind_label", "النوع"),
            _text("name", "البند"),
            _money("amount", "المبلغ"),
        ],
        rows=list(payload.get("items") or []),
    )
    people = Section(
        title="الموظفون",
        columns=[
            _text("employee_code", "الكود"),
            _text("employee_name", "الموظف"),
            _money("earnings", "الاستحقاقات"),
            _money("deductions", "الاستقطاعات"),
            _money("net_pay", "الصافي"),
        ],
        rows=list(payload.get("rows") or []),
        totals={
            "employee_name": f"الإجمالي ({totals.get('employee_count', 0)} موظف)",
            "earnings": totals.get("earnings"),
            "deductions": totals.get("deductions"),
            "net_pay": totals.get("net_pay"),
        },
    )
    document = Document(title="تقرير دورة مرتبات مجمّع", sections=[header, summary, items, people])
    if cycle.get("period_start") and cycle.get("period_end"):
        document.period = f"{cycle['period_start']} ← {cycle['period_end']}"
    for note in payload.get("notes") or []:
        document.notes.append(note)
    return document


# ---------------------------------------------------------------------------
# كشوف التوقيعات (٢٨ ديسمبر ٢٠٢٦): مكافآت · علاوات
# ---------------------------------------------------------------------------


def _bonus_signature_sheet(payload):
    mode = payload.get("mode") or "fixed"
    columns = [_text("employee_name", "اسم الموظف")]
    if mode != "fixed":
        columns.append(_money("basic", "الأساسي"))
    if mode == "days":
        columns.append(_number("days", "عدد الأيام"))
    columns.append(_money("amount", "المستحق"))
    columns.append(_text("signature", "التوقيع"))
    totals = payload.get("totals") or {}
    total_row = {"employee_name": "الإجمالي", "amount": totals.get("amount")}
    run = payload.get("run") or {}
    document = Document(
        title=f"كشف توقيعات مكافآت — {run.get('title', '')}".strip(),
        sections=[
            Section(
                columns=columns,
                rows=list(payload.get("rows") or []),
                totals=total_row,
            )
        ],
    )
    for note in payload.get("notes") or []:
        document.notes.append(note)
    return document


def _salary_increase_signature_sheet(payload):
    totals = payload.get("totals") or {}
    decision = payload.get("decision") or {}
    section = Section(
        columns=[
            _text("employee_name", "اسم الموظف"),
            _money("previous_salary", "الأساس قبل"),
            _money("increase", "الزيادة"),
            _money("new_salary", "الأساس بعد"),
            _date("effective_date", "تاريخ السريان"),
            _text("signature", "التوقيع"),
        ],
        rows=list(payload.get("rows") or []),
        totals={
            "employee_name": "الإجمالي",
            "previous_salary": totals.get("previous"),
            "increase": totals.get("increase"),
            "new_salary": totals.get("new"),
        },
    )
    document = Document(
        title=f"كشف توقيعات علاوات — {decision.get('title', '')}".strip(),
        sections=[section],
    )
    for note in payload.get("notes") or []:
        document.notes.append(note)
    return document


def _doctor_revenue(payload):
    """تقرير إيراد الأطباء: صف لكل طبيب + ملخص الإجماليات."""
    totals = payload.get("totals") or {}
    table = Section(
        title="إيراد الأطباء",
        columns=[
            _text("doctor_code", "الكود"),
            _text("doctor_name", "الطبيب"),
            _text("specialty", "التخصص"),
            _int("visits", "عدد الزيارات"),
            _int("invoices", "عدد الفواتير"),
            _money("examination_total", "إجمالي الكشف"),
            _money("revenue", "الإيراد"),
            _percent("share_pct", "نسبة الحصة %"),
            _money("share_amount", "حصة الطبيب"),
        ],
        rows=list(payload.get("rows") or []),
        totals={
            "visits": totals.get("visits"),
            "invoices": totals.get("invoices"),
            "examination_total": totals.get("examination_total"),
            "revenue": totals.get("revenue"),
            "share_amount": totals.get("share_amount"),
        },
    )
    summary = _kv(
        _pairs(
            ("من", payload.get("date_from")),
            ("إلى", payload.get("date_to")),
            ("الفرع", payload.get("branch_name") or "كل الفروع"),
            ("عدد الأطباء", totals.get("doctor_count")),
            ("إجمالي الزيارات", totals.get("visits")),
            ("إجمالي الكشف", totals.get("examination_total")),
            ("إجمالي الإيراد", totals.get("revenue")),
            ("إجمالي الحصص", totals.get("share_amount")),
        )
    )
    return Document(title="تقرير إيراد الأطباء", sections=[table, summary])


REPORT_SPECS = {
    "owners-aging": ("أعمار أصحاب العربيات", None),
    "dashboard-summary": ("لوحة المعلومات — ملخص إداري", _dashboard_summary),
    "income-statement": ("قائمة الدخل", _income_statement),
    "balance-sheet": ("الميزانية العمومية", _balance_sheet),
    "equity-statement": ("قائمة التغيرات في حقوق الملكية", _equity_statement),
    "ar-aging": ("أعمار الذمم المدينة", _ar_aging),
    "ap-aging": ("أعمار الذمم الدائنة", _ap_aging),
    "unified-aging": ("أعمار موحدة (عملاء وموردون) — تسوية 1100/2000", _unified_aging),
    "custody-petty-cash-aging": ("أعمار العهد والنثريات — تسوية 1160/1020", _custody_petty_cash_aging),
    "period-depreciation": ("إهلاك الفترة ومطابقة 1400/1410", _period_depreciation),
    "activity-profitability": ("ربحية النشاط الموحدة", _activity_profitability),
    "as-of-snapshot": ("لقطة بتاريخ", _as_of_snapshot),
    "sales-analysis": ("تحليل المبيعات", _sales_analysis),
    "sales-by-product": ("المبيعات حسب الصنف", _sales_by_product),
    "sales-by-customer": ("المبيعات حسب العميل", _sales_by_customer),
    "sales-by-period": ("المبيعات حسب الفترة", _sales_by_period),
    "sales-by-invoice": ("ربحية الفواتير", _sales_by_invoice),
    "reorder-suggestions": ("كمية الطلب المقترحة", _reorder_suggestions),
    "stock": ("تقرير المخزون", _stock),
    "dead-stock": ("المخزون الراكد", _dead_stock),
    "inventory-turnover": ("دوران المخزون", _inventory_turnover),
    "trial-balance": ("ميزان المراجعة", _trial_balance),
    "cash-flow": ("قائمة التدفقات النقدية", _cash_flow),
    "ratios": ("النسب المالية", _ratios),
    "working-capital": ("رأس المال العامل", _working_capital),
    "period-comparison": ("مقارنة فترة بفترة", _period_comparison),
    "payroll-tax": ("تقرير ضريبة كسب العمل", _payroll_tax),
    "bonus-report": ("تقرير المكافآت", _bonus_report),
    "separate-sheet": ("كشف الإضافي والجمع", _separate_sheet),
    "salary-increase-report": ("تقرير العلاوات", _salary_increase_report),
    "payroll-cycle-report": ("تقرير دورة مرتبات مجمّع", _payroll_cycle_report),
    "bonus-signature-sheet": ("كشف توقيعات المكافآت", _bonus_signature_sheet),
    "salary-increase-signature-sheet": ("كشف توقيعات العلاوات", _salary_increase_signature_sheet),
    "social-insurance": ("تقرير التأمينات الاجتماعية", _social_insurance),
    "doctor-revenue": ("تقرير إيراد الأطباء", _doctor_revenue),
    "sales-tax": ("تقرير ضريبة المبيعات", _sales_tax),
    "general-ledger": ("دفتر الأستاذ العام", _general_ledger),
    "partner-statement": ("كشف حساب شريك", _partner_statement),
    "partners-movements": ("حركات العملاء والموردين", _partners_movements),
    "patient-statement": ("كشف حساب مريض", _patient_statement),
    "project-profitability": ("ربحية المشاريع", _project_profitability),
    "owner-profitability": ("ربحية أصحاب العربيات بصافي التسوية", _owner_profitability),
    "service-contract-profitability": ("ربحية العقود الخدمية", _service_contract_profitability),
    "subcontractor-statement": ("كشف حساب مقاول باطن", _subcontractor_statement),
    "analytical-expenses": ("المصروفات التحليلية", _analytical_expenses),
    "purchase-by-supplier": ("المشتريات حسب المورّد", _purchase_by_supplier),
    "purchase-by-product": ("المشتريات حسب الصنف", _purchase_by_product),
    "purchase-price-variance": ("تغير أسعار الشراء", _purchase_price_variance),
    "purchase-on-time-delivery": ("الالتزام بمواعيد التوريد", _purchase_on_time_delivery),
    "top-suppliers": ("أكبر الموردين", _top_suppliers),
    # تقارير الموديولات — الشكل التلقائي لأنها ليست تقارير مالية موحّدة.
    "budget-report": ("تقرير الموازنة مقابل الفعلي", None),
    "asset-register": ("سجل الأصول الثابتة", None),
    "z-report": ("تقرير إغلاق الوردية (Z)", _z_report),
    "restaurant-activity": ("تقرير نشاط المطعم (إيراد)", _restaurant_activity),
    "logistics-reports": ("تقارير النقل", None),
    "logistics-unbilled": ("إيراد النقل غير المفوتر", None),
    "service-reports": ("تقارير الخدمات", None),
    "wht-report": ("تقرير ضريبة الخصم والإضافة", None),
    "vat-return": ("الإقرار الضريبي", None),
}


def report_title(key):
    """العنوان العربي للتقرير — والافتراضي هو المفتاح نفسه."""
    spec = REPORT_SPECS.get(key)
    return spec[0] if spec else str(key)


def build_document(key, payload):
    """بناء `Document` للتقرير من نتيجة الخدمة (نفس بيانات الشاشة)."""
    title, builder = REPORT_SPECS.get(key, (str(key), None))
    if builder is None:
        return auto_document(title, payload)
    return builder(payload)


__all__ = [
    "AUTO",
    "BOOL",
    "DATE",
    "INT",
    "MONEY",
    "NUMBER",
    "PERCENT",
    "TEXT",
    "REPORT_SPECS",
    "auto_document",
    "build_document",
    "report_title",
    "value_of",
]
