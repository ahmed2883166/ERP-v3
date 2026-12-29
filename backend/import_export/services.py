"""استيراد وتصدير Excel — خدمات.

المبدأ (على طريقة أودو): ملف Excel قد يحوي أعمدة أكثر مما يحتاجه المستخدم
(مثلًا 10 أعمدة وهو يحتاج 5) — فيطابق كل حقل في النظام بعمود من الملف أو
يتجاهله، والأعمدة غير المطابَقة تُتجاهل تمامًا ولا تؤثر في شيء.

القواعد:
- الاستيراد بيانات رئيسية (منتجات، عملاء، موردون، موظفون) وفواتير بيع
  وشراء مسودة: كل صف بند، وصفوف «مرجع الفاتورة» الواحد فاتورة واحدة.
  المستورد مسودة دائمًا — لا ترحيل ولا قيد ولا حركة مخزون من الاستيراد.
- كل صف يُتحقق منه وحده: الصف الصالح يُستورَد، والصف الفاسد يُتخطَّى
  ويُدرَج في تقرير الأخطاء برقمه وسببه — ولا يفشل الملف كله بسبب صف واحد.
- لا يُستورَد صف ناقص أو مخالف أبدًا؛ الإنشاء فقط للصفوف النظيفة.
- نطاق الفرع: التصدير يقرأ نطاق الفرع المطلوب، واستيراد الموظفين
  ينشئ في فرع الطلب لا في الفرع الرئيسي دائمًا (انظر branch أدناه).
"""

import io
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import transaction
from django.db.models import Q
from openpyxl import Workbook, load_workbook

from hr.models import Department, Employee, JobPosition
from partners.models import Customer, Supplier
from retail.models import Category, Product
from core.validation import line_tax_rate_error

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB
MAX_ROWS = 5000
# حد قيمة عشرية في أي عمود: أكبر من أعمدة المال في النظام (15 رقمًا
# منها رقمان عشريان). القيمة 1e20 مثلًا تجاوزت عمود numeric فيرتفع
# DataError من قاعدة البيانات بعد أن حُفظت صفوف سابقة — هنا تُرفض
# الصف قبل أي كتابة، برسالة عربية مفهومة.
MAX_ABS_DECIMAL = Decimal(10) ** 12

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

# ---------------------------------------------------------------------------
# تعريف الكيانات والحقول
# kind: str | decimal | date
# permission: (موديول، إجراء) الذي يملك بيانات الكيان — تصديره يتطلبه
#   ولا يكفي import_export:view (راتب الموظف ليس بيانات استيراد).
# import_permissions: صلاحيات إضافية يلزم توفرها للاستيراد — الاستيراد
#   ينشئ سجلات يملكها موديول آخر (موظف، صنف، عميل بقيد افتتاحي)، فلا
#   تكفي import_export:create وحدها لأي كيان.
# ---------------------------------------------------------------------------
ENTITY_DEFS = {
    "products": {
        "label_ar": "المنتجات",
        "permission": ("retail", "view"),
        # الاستيراد ينشئ أصنافًا وتصنيفات — بيانات التجزئة نفسها.
        "import_permissions": (("retail", "create"),),
        "fields": [
            {"key": "name", "label_ar": "اسم المنتج", "required": True, "kind": "str"},
            {"key": "sku", "label_ar": "كود الصنف", "required": True, "kind": "str"},
            {"key": "category", "label_ar": "التصنيف", "required": False, "kind": "str"},
            {"key": "unit", "label_ar": "الوحدة", "required": False, "kind": "str"},
            {"key": "purchase_price", "label_ar": "سعر الشراء", "required": False, "kind": "decimal"},
            {"key": "sale_price", "label_ar": "سعر البيع", "required": False, "kind": "decimal"},
            {"key": "tax_rate", "label_ar": "نسبة الضريبة %", "required": False, "kind": "decimal"},
            {"key": "barcode", "label_ar": "الباركود", "required": False, "kind": "str"},
            {"key": "reorder_level", "label_ar": "حد إعادة الطلب", "required": False, "kind": "decimal"},
        ],
    },
    "customers": {
        "label_ar": "العملاء",
        "permission": ("partners", "view"),
        # الرصيد الافتتاحي يرحّل قيدًا (1100 مقابل 3100) عبر خدمة الشركاء،
        # فاستيراد العميل ينشئ قيدًا محاسبيًا لا سجل شريك فقط.
        "import_permissions": (("partners", "create"), ("accounting", "create")),
        "fields": [
            {"key": "name", "label_ar": "اسم العميل", "required": True, "kind": "str"},
            {"key": "phone", "label_ar": "الهاتف", "required": False, "kind": "str"},
            {"key": "email", "label_ar": "البريد الإلكتروني", "required": False, "kind": "str"},
            {"key": "tax_number", "label_ar": "الرقم الضريبي", "required": False, "kind": "str"},
            {"key": "credit_limit", "label_ar": "حد الائتمان", "required": False, "kind": "decimal"},
            {"key": "opening_balance", "label_ar": "الرصيد الافتتاحي (مدين)", "required": False, "kind": "decimal"},
        ],
    },
    "suppliers": {
        "label_ar": "الموردون",
        "permission": ("partners", "view"),
        # كالعميل: قيد الرصيد الافتتاحي (3100 مقابل 2000).
        "import_permissions": (("partners", "create"), ("accounting", "create")),
        "fields": [
            {"key": "name", "label_ar": "اسم المورد", "required": True, "kind": "str"},
            {"key": "phone", "label_ar": "الهاتف", "required": False, "kind": "str"},
            {"key": "email", "label_ar": "البريد الإلكتروني", "required": False, "kind": "str"},
            {"key": "tax_number", "label_ar": "الرقم الضريبي", "required": False, "kind": "str"},
            {"key": "opening_balance", "label_ar": "الرصيد الافتتاحي (دائن)", "required": False, "kind": "decimal"},
        ],
    },
    # قيود يومية: كل صف سطر قيد، وصفوف المرجع الواحد قيد واحد. تُستورد
    # **مسودة** دائمًا (لا ترحيل ولا قيد) فيراجعها المحاسب ويرحّلها بنفسه —
    # نفس قاعدة بقية المستوردات: الملف لا يحرّك دفترًا.
    "journal_entries": {
        "label_ar": "قيود اليومية",
        "permission": ("accounting", "view"),
        "import_permissions": (("accounting", "create"),),
        "fields": [
            {"key": "entry_ref", "label_ar": "مرجع القيد", "required": True, "kind": "str"},
            {"key": "entry_date", "label_ar": "تاريخ القيد", "required": True, "kind": "date"},
            {"key": "description", "label_ar": "البيان", "required": False, "kind": "str"},
            {"key": "account_code", "label_ar": "كود الحساب", "required": True, "kind": "str"},
            {"key": "debit", "label_ar": "مدين", "required": False, "kind": "decimal"},
            {"key": "credit", "label_ar": "دائن", "required": False, "kind": "decimal"},
        ],
    },
    "employees": {
        "label_ar": "الموظفون",
        "permission": ("hr", "view"),
        # الاستيراد ينشئ سجلات موظفين (ومنها الراتب) — صلاحية الموارد البشرية.
        "import_permissions": (("hr", "create"),),
        "fields": [
            {"key": "code", "label_ar": "كود الموظف", "required": True, "kind": "str"},
            {"key": "full_name_ar", "label_ar": "اسم الموظف", "required": True, "kind": "str"},
            {"key": "department", "label_ar": "الإدارة", "required": False, "kind": "str"},
            {"key": "position", "label_ar": "المسمى الوظيفي", "required": False, "kind": "str"},
            {"key": "phone", "label_ar": "الهاتف", "required": False, "kind": "str"},
            {"key": "email", "label_ar": "البريد الإلكتروني", "required": False, "kind": "str"},
            {"key": "hire_date", "label_ar": "تاريخ التعيين", "required": True, "kind": "date"},
            {"key": "basic_salary", "label_ar": "الراتب الأساسي", "required": False, "kind": "decimal"},
        ],
    },
    # فواتير: كل صف بند واحد، وصفوف المرجع الواحد تُجمَع فاتورة مسودة
    # واحدة (رقمها عند الترحيل كأي مسودة). العميل/المورّد والصنف يجب أن
    # يكونوا موجودين مسبقًا — الاستيراد لا ينشئ بيانات رئيسية ضمنًا.
    "sales_invoices": {
        "label_ar": "فواتير المبيعات",
        "permission": ("retail", "view"),
        "import_permissions": (("retail", "create"),),
        "fields": [
            {"key": "invoice_ref", "label_ar": "مرجع الفاتورة", "required": True, "kind": "str"},
            {"key": "customer_name", "label_ar": "اسم العميل", "required": True, "kind": "str"},
            {"key": "invoice_date", "label_ar": "تاريخ الفاتورة", "required": True, "kind": "date"},
            {"key": "warehouse", "label_ar": "المخزن (كود أو اسم)", "required": False, "kind": "str"},
            {"key": "payment_method", "label_ar": "طريقة الدفع", "required": False, "kind": "str"},
            {"key": "product_sku", "label_ar": "كود الصنف", "required": True, "kind": "str"},
            {"key": "quantity", "label_ar": "الكمية", "required": True, "kind": "decimal"},
            {"key": "unit_price", "label_ar": "سعر الوحدة", "required": True, "kind": "decimal"},
            {"key": "discount_amount", "label_ar": "خصم البند", "required": False, "kind": "decimal"},
            {"key": "tax_rate", "label_ar": "نسبة الضريبة %", "required": False, "kind": "decimal"},
            {"key": "notes", "label_ar": "ملاحظات", "required": False, "kind": "str"},
        ],
    },
    "purchase_invoices": {
        "label_ar": "فواتير المشتريات",
        "permission": ("purchasing", "view"),
        "import_permissions": (("purchasing", "create"),),
        "fields": [
            {"key": "invoice_ref", "label_ar": "مرجع الفاتورة", "required": True, "kind": "str"},
            {"key": "supplier_name", "label_ar": "اسم المورد", "required": True, "kind": "str"},
            {"key": "invoice_date", "label_ar": "تاريخ الفاتورة", "required": True, "kind": "date"},
            {"key": "warehouse", "label_ar": "المخزن (كود أو اسم)", "required": False, "kind": "str"},
            {"key": "product_sku", "label_ar": "كود الصنف", "required": True, "kind": "str"},
            {"key": "quantity", "label_ar": "الكمية", "required": True, "kind": "decimal"},
            {"key": "unit_cost", "label_ar": "تكلفة الوحدة", "required": True, "kind": "decimal"},
            {"key": "tax_rate", "label_ar": "نسبة الضريبة %", "required": False, "kind": "decimal"},
            {"key": "notes", "label_ar": "ملاحظات", "required": False, "kind": "str"},
        ],
    },
}

INVOICE_ENTITIES = ("sales_invoices", "purchase_invoices")


def entity_def(entity_key):
    """تعريف كيان أو ValidationError إن كان المفتاح غير معروف."""
    try:
        return ENTITY_DEFS[entity_key]
    except KeyError as exc:
        raise ValidationError(f"الكيان «{entity_key}» غير معروف.") from exc


def entity_permission(entity_key):
    """صلاحية (موديول، إجراء) التي تملك بيانات الكيان — للتصدير والقراءة.

    كل كيان يعلن صلاحيته في تعريفه؛ كيان جديد بلا صلاحية يُرفض صراحةً
    بدل أن يُصدَّر بصلاحية الاستيراد وحدها.
    """
    defn = entity_def(entity_key)
    try:
        return defn["permission"]
    except KeyError as exc:  # pragma: no cover - حماية لكيان جديد ناقص التعريف
        raise ValidationError(f"الكيان «{entity_key}» بلا صلاحية معرَّفة.") from exc


def entity_import_permissions(entity_key):
    """صلاحيات إضافية لازمة لاستيراد الكيان (غير import_export:create)."""
    return entity_def(entity_key).get("import_permissions", ())


def entities_list():
    """قائمة الكيانات مع حقولها — للواجهة (شاشة المطابقة)."""
    return [{"key": key, "label_ar": defn["label_ar"], "fields": defn["fields"]} for key, defn in ENTITY_DEFS.items()]


# ---------------------------------------------------------------------------
# قراءة ملف Excel
# ---------------------------------------------------------------------------
def _cell_text(value):
    """نص خلية للعرض: تواريخ وأرقام بصيغة مقروءة."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


# سقف الحجم **بعد** فك الضغط: ملف xlsx ملف zip، و10MB مضغوطة بعناية
# تنتفخ لمئات الميجابايت في الذاكرة عند load_workbook (zip bomb).
MAX_UNCOMPRESSED_SIZE = 100 * 1024 * 1024


def _assert_zip_not_a_bomb(uploaded_file):
    """يرفض ملف xlsx مجموع أحجام أعضائه بعد الفك أكبر من الحد."""
    import zipfile

    try:
        uploaded_file.seek(0)
        with zipfile.ZipFile(uploaded_file) as archive:
            total = sum(info.file_size for info in archive.infolist())
    except (zipfile.BadZipFile, OSError):
        # ملف تالف: يُترك لـload_workbook ليشرح السبب برسالته.
        return
    finally:
        uploaded_file.seek(0)
    if total > MAX_UNCOMPRESSED_SIZE:
        raise ValidationError("محتوى الملف بعد فك الضغط أكبر من الحد المسموح.")


def read_workbook(uploaded_file):
    """يقرأ أول ورقة في ملف .xlsx.

    يعيد (columns, rows): columns قائمة {index, header} من صف العناوين،
    وrows قائمة {row_no, values} — row_no رقم الصف في ملف Excel نفسه
    (العناوين صف 1، فأول صف بيانات رقمه 2). الصفوف الفارغة تمامًا تُتخطَّى.
    """
    name = getattr(uploaded_file, "name", "") or ""
    if not name.lower().endswith(".xlsx"):
        raise ValidationError("الملف يجب أن يكون بصيغة Excel (.xlsx).")
    if getattr(uploaded_file, "size", 0) > MAX_FILE_SIZE:
        raise ValidationError("حجم الملف يتجاوز الحد المسموح (10MB).")
    _assert_zip_not_a_bomb(uploaded_file)
    try:
        wb = load_workbook(uploaded_file, read_only=True, data_only=True)
    except Exception as exc:
        raise ValidationError("تعذّرت قراءة الملف — تأكد أنه ملف Excel صالح.") from exc
    ws = wb.active
    rows_iter = ws.iter_rows(values_only=True)
    try:
        header_row = next(rows_iter)
    except StopIteration as exc:
        raise ValidationError("الملف فارغ — لا توجد صفوف.") from exc
    columns = [{"index": i, "header": _cell_text(v) or f"عمود {i + 1}"} for i, v in enumerate(header_row)]
    rows = []
    for excel_row_no, values in enumerate(rows_iter, start=2):
        values = list(values)
        if all(v is None or (isinstance(v, str) and not v.strip()) for v in values):
            continue
        rows.append({"row_no": excel_row_no, "values": values})
        if len(rows) > MAX_ROWS:
            raise ValidationError(f"عدد الصفوف يتجاوز الحد المسموح ({MAX_ROWS} صف).")
    if not columns:
        raise ValidationError("الملف بلا أعمدة — صف العناوين فارغ.")
    if not rows:
        raise ValidationError("الملف بلا صفوف بيانات — يوجد صف العناوين فقط.")
    return columns, rows


def _validate_mapping(entity_key, mapping):
    """مطابقة {حقل: رقم عمود} — كل حقل مطلوب بلا عمود = خطأ واضح قبل أي عمل."""
    defn = entity_def(entity_key)
    if not isinstance(mapping, dict):
        raise ValidationError("المطابقة غير صالحة.")
    missing = [f["label_ar"] for f in defn["fields"] if f["required"] and mapping.get(f["key"]) is None]
    if missing:
        raise ValidationError("الحقول المطلوبة التالية بلا عمود مطابَق: " + "، ".join(missing) + ".")
    known = {f["key"] for f in defn["fields"]}
    clean = {}
    for field_key, col in mapping.items():
        if field_key not in known or col is None:
            continue
        if not isinstance(col, int) or col < 0:
            raise ValidationError(f"المطابقة غير صالحة للحقل «{field_key}».")
        clean[field_key] = col
    return clean


# ---------------------------------------------------------------------------
# تحويل القيم والتحقق من الصفوف
# ---------------------------------------------------------------------------
def _parse_str(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "نعم" if value else "لا"
    if isinstance(value, (datetime, date)):
        return value.isoformat() if isinstance(value, date) else value.strftime("%Y-%m-%d")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _parse_decimal(value, label):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise ValidationError(f"قيمة غير صالحة في «{label}» — أرقام فقط.")
    if isinstance(value, (int, float)):
        parsed = Decimal(str(value))
    else:
        text = str(value).strip().translate(_ARABIC_DIGITS)
        text = text.replace(",", "").replace("٫", ".").replace("٬", "")
        try:
            parsed = Decimal(text)
        except InvalidOperation as exc:
            raise ValidationError(f"قيمة غير صالحة في «{label}» — أرقام فقط.") from exc
    # NaN / Infinity من خلية Excel لا معنى لها في عمود مالي، والمبالغ
    # الأكبر من الحد تُرفض هنا بدل أن تنفجر في قاعدة البيانات.
    if not parsed.is_finite() or abs(parsed) >= MAX_ABS_DECIMAL:
        raise ValidationError(f"قيمة «{label}» خارج الحد المسموح — يجب أن تقل عن 1,000,000,000,000.")
    return parsed


def _parse_date(value, label):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip() if value is not None else ""
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValidationError(f"تاريخ غير صالح في «{label}» — استخدم YYYY-MM-DD.")


def _import_destination(entity_key, company, branch):
    if entity_key not in ("employees",) + INVOICE_ENTITIES:
        return branch
    if branch is None:
        branch = company.branches.filter(is_main=True).first()
    if branch is None or branch.company_id != company.pk:
        label = "الموظفين" if entity_key == "employees" else "الفواتير"
        raise ValidationError(f"اختر فرعًا صالحًا لاستيراد {label}.")
    return branch


def _resolve_department(company, name, errors, row_no, branch):
    if not name:
        return None
    dept = Department.objects.filter(company=company, name_ar=name)
    if branch is not None:
        # إدارة فرع آخر لا تُسند لموظف في هذا الفرع (والإدارة بلا فرع
        # تبقى مشتركة كما تظهر في كل الفروع).
        dept = dept.filter(Q(branch=branch) | Q(branch__isnull=True))
    dept = dept.first()
    if dept is None:
        errors.append({"row": row_no, "field": "department", "message": f"الإدارة «{name}» غير موجودة — أضفها أولًا."})
    return dept


def _resolve_position(company, name, errors, row_no, branch):
    if not name:
        return None
    pos = (
        JobPosition.objects.filter(company=company, name_ar=name)
        .filter(Q(department__branch=branch) | Q(department__branch__isnull=True))
        .first()
    )
    if pos is None:
        errors.append(
            {"row": row_no, "field": "position", "message": f"المسمى الوظيفي «{name}» غير موجود — أضفه أولًا."}
        )
    return pos


_PAYMENT_METHODS = {
    "cash": "CASH",
    "نقدي": "CASH",
    "bank": "BANK",
    "بنك": "BANK",
    "credit": "CREDIT",
    "آجل": "CREDIT",
    "اجل": "CREDIT",
}


def _validate_invoice_row(entity_key, company, branch, parsed, row_no, groups):
    """تحقق بند فاتورة وحلّ روابطه؛ يعيد قائمة أخطاء الصف (فارغة = نظيف).

    `groups` ذاكرة المراجع داخل الملف: رأس الفاتورة (شريك/تاريخ/مخزن/
    طريقة دفع) يجب أن يتطابق في كل بنود المرجع، والصنف لا يتكرر في
    الفاتورة الواحدة (قيد فرادة بند البيع، وبند الشراء المكرر يُجمَع
    يدويًا في صف واحد بدل بندين بنفس الصنف).
    """
    errors = []
    is_sales = entity_key == "sales_invoices"
    partner_model = Customer if is_sales else Supplier
    partner_label = "العميل" if is_sales else "المورد"
    partner_name = (parsed.get("customer_name") if is_sales else parsed.get("supplier_name") or "").strip()
    partners = list(partner_model.objects.filter(company=company, name__iexact=partner_name)[:2])
    if not partners:
        errors.append(
            {"row": row_no, "field": "partner", "message": f"{partner_label} «{partner_name}» غير موجود — أضفه أولًا."}
        )
    elif len(partners) > 1:
        errors.append(
            {
                "row": row_no,
                "field": "partner",
                "message": f"يوجد أكثر من {partner_label} باسم «{partner_name}» — وحّد الاسم أولًا.",
            }
        )
    else:
        parsed["partner_obj"] = partners[0]

    sku = (parsed.get("product_sku") or "").strip()
    product = Product.objects.filter(company=company, sku=sku).first()
    if product is None:
        errors.append(
            {"row": row_no, "field": "product_sku", "message": f"كود الصنف «{sku}» غير موجود — أضف الصنف أولًا."}
        )
    elif not product.is_active:
        errors.append({"row": row_no, "field": "product_sku", "message": f"الصنف «{sku}» موقوف — فعّله أو استبدله."})
    else:
        parsed["product_obj"] = product

    warehouse_name = (parsed.get("warehouse") or "").strip()
    if warehouse_name:
        from warehouses.models import Warehouse

        warehouse = (
            Warehouse.objects.filter(company=company, branch=branch, is_active=True)
            .filter(Q(code__iexact=warehouse_name) | Q(name__iexact=warehouse_name))
            .first()
        )
        if warehouse is None:
            errors.append(
                {
                    "row": row_no,
                    "field": "warehouse",
                    "message": f"المخزن «{warehouse_name}» غير موجود في فرع الاستيراد.",
                }
            )
        else:
            parsed["warehouse_obj"] = warehouse

    quantity = parsed.get("quantity")
    if quantity is None or quantity <= 0:
        errors.append({"row": row_no, "field": "quantity", "message": "الكمية يجب أن تكون أكبر من صفر."})
    price_key = "unit_price" if is_sales else "unit_cost"
    price = parsed.get(price_key)
    if price is None or price < 0:
        errors.append({"row": row_no, "field": price_key, "message": "السعر لا يكون سالبًا."})
    tax_error = line_tax_rate_error(parsed.get("tax_rate"))
    if tax_error:
        errors.append({"row": row_no, "field": "tax_rate", "message": tax_error})
    if is_sales:
        discount = parsed.get("discount_amount") or Decimal("0")
        if discount < 0:
            errors.append({"row": row_no, "field": "discount_amount", "message": "خصم البند لا يكون سالبًا."})
        elif quantity is not None and price is not None and discount > quantity * price:
            errors.append({"row": row_no, "field": "discount_amount", "message": "خصم البند أكبر من قيمة البند."})
        raw_method = (parsed.get("payment_method") or "").strip()
        method = _PAYMENT_METHODS.get(raw_method.casefold(), "CREDIT" if not raw_method else None)
        if method is None:
            errors.append({"row": row_no, "field": "payment_method", "message": "طريقة الدفع: نقدي أو بنك أو آجل."})
        else:
            parsed["payment_method_code"] = method
    if errors:
        return errors

    ref = (parsed.get("invoice_ref") or "").strip()
    header = (
        parsed["partner_obj"].pk,
        parsed.get("invoice_date"),
        getattr(parsed.get("warehouse_obj"), "pk", None),
        parsed.get("payment_method_code"),
    )
    group = groups.setdefault(ref, {"header": header, "skus": set()})
    if group["header"] != header:
        errors.append(
            {
                "row": row_no,
                "field": "invoice_ref",
                "message": f"مرجع الفاتورة «{ref}» له رأس مختلف في صف سابق (شريك/تاريخ/مخزن/دفع) — وحّد الرأس أو غيّر المرجع.",
            }
        )
    if sku in group["skus"]:
        errors.append(
            {
                "row": row_no,
                "field": "product_sku",
                "message": f"الصنف «{sku}» مكرر في فاتورة المرجع «{ref}» — اجمع كميته في صف واحد.",
            }
        )
    group["skus"].add(sku)
    return errors


def _validate_rows(entity_key, company, mapping, rows, *, branch):
    """يتحقق من كل صف حسب المطابقة.

    يعيد (clean_rows, errors): clean_rows قائمة {row_no, values} جاهزة
    للإنشاء، وerrors قائمة {row, field, message} لكل صف مرفوض مع سببه.
    الأعمدة غير المطابَقة لا تُقرأ أصلًا — فملف من 10 أعمدة بمطابقة 5
    يُعامَل كأنه 5 أعمدة فقط.
    """
    defn = entity_def(entity_key)
    fields = {f["key"]: f for f in defn["fields"]}
    clean_mapping = _validate_mapping(entity_key, mapping)
    clean_rows, errors = [], []
    seen_unique = set()
    seen_partners = set()
    invoice_groups = {}
    unique_key = {"products": "sku", "employees": "code"}.get(entity_key)

    for row in rows:
        row_no, values = row["row_no"], row["values"]
        parsed = {}
        row_errors = []
        for field_key, col in clean_mapping.items():
            field = fields[field_key]
            raw = values[col] if col < len(values) else None
            try:
                if field["kind"] == "decimal":
                    parsed[field_key] = _parse_decimal(raw, field["label_ar"])
                elif field["kind"] == "date":
                    parsed[field_key] = _parse_date(raw, field["label_ar"])
                else:
                    parsed[field_key] = _parse_str(raw)
            except ValidationError as exc:
                row_errors.append({"row": row_no, "field": field_key, "message": str(exc.messages[0])})
        if row_errors:
            errors.extend(row_errors)
            continue
        # الحقول المطلوبة الفارغة
        for field_key, field in fields.items():
            if not field["required"] or field_key not in clean_mapping:
                continue
            value = parsed.get(field_key)
            if value is None or value == "":
                row_errors.append({"row": row_no, "field": field_key, "message": f"الحقل «{field['label_ar']}» مطلوب."})
        if row_errors:
            errors.extend(row_errors)
            continue
        # تحقق قيم المنتج قبل الإنشاء: نسبة الضريبة السالبة (أو فوق 100%)
        # كانت تُحفظ كما هي فيورثها كل بند فاتورة فيخصم ضريبة من 2100،
        # والسعر السالب كان يصل لقيد قاعدة البيانات فينفجر الاستيراد بخطأ
        # 500 بدل صف مرفوض برسالته — بند ٢/١٣.
        if entity_key == "products":
            tax_error = line_tax_rate_error(parsed.get("tax_rate"))
            if tax_error:
                row_errors.append({"row": row_no, "field": "tax_rate", "message": tax_error})
            for price_key, price_label in (("purchase_price", "سعر الشراء"), ("sale_price", "سعر البيع")):
                price_value = parsed.get(price_key)
                if price_value is not None and price_value < 0:
                    row_errors.append({"row": row_no, "field": price_key, "message": f"{price_label} لا يكون سالبًا."})
            if row_errors:
                errors.extend(row_errors)
                continue
        # التكرار داخل الملف نفسه
        if unique_key:
            unique_val = parsed.get(unique_key)
            if unique_val in seen_unique:
                errors.append({"row": row_no, "field": unique_key, "message": f"القيمة «{unique_val}» مكررة في الملف."})
                continue
            seen_unique.add(unique_val)
        # التكرار مع الموجود في قاعدة البيانات
        if entity_key == "products":
            if Product.objects.filter(company=company, sku=parsed["sku"]).exists():
                errors.append({"row": row_no, "field": "sku", "message": f"كود الصنف «{parsed['sku']}» موجود مسبقًا."})
                continue
        if entity_key == "employees":
            if Employee.objects.filter(company=company, code=parsed["code"]).exists():
                errors.append(
                    {"row": row_no, "field": "code", "message": f"كود الموظف «{parsed['code']}» موجود مسبقًا."}
                )
                continue
        # تكرار الشركاء: بالاسم أو الرقم الضريبي، في الملف وفي القاعدة.
        # إعادة رفع الملف نفسه كانت تنشئ عميلًا ثانيًا برصيد افتتاحي ثانٍ
        # وقيد 1100 مكرر بلا أي تحذير.
        if entity_key in ("customers", "suppliers"):
            model = Customer if entity_key == "customers" else Supplier
            label = "عميل" if entity_key == "customers" else "مورد"
            name = (parsed.get("name") or "").strip()
            tax_number = (parsed.get("tax_number") or "").strip()
            key = (name.casefold(), tax_number)
            if key in seen_partners:
                errors.append(
                    {
                        "row": row_no,
                        "field": "name",
                        "message": f"{label} مكرر داخل الملف نفسه (نفس الاسم والرقم الضريبي).",
                    }
                )
                continue
            seen_partners.add(key)
            duplicate_filter = Q(name__iexact=name)
            if tax_number:
                duplicate_filter |= Q(tax_number=tax_number)
            duplicate = model.objects.filter(company=company).filter(duplicate_filter).first()
            if duplicate is not None:
                errors.append(
                    {
                        "row": row_no,
                        "field": "name",
                        "message": (
                            f"يوجد {label} بنفس الاسم أو الرقم الضريبي (#{duplicate.pk}: {duplicate.name}) — "
                            "عدّل السجل القائم بدل إنشاء نسخة ثانية."
                        ),
                    }
                )
                continue
        # حلّ الروابط بالاسم
        if entity_key == "employees":
            dept = _resolve_department(company, parsed.get("department"), errors, row_no, branch=branch)
            pos = _resolve_position(company, parsed.get("position"), errors, row_no, branch)
            if any(e["row"] == row_no for e in errors):
                continue
            parsed["department_obj"] = dept
            parsed["position_obj"] = pos
        if entity_key in INVOICE_ENTITIES:
            row_errors = _validate_invoice_row(entity_key, company, branch, parsed, row_no, invoice_groups)
            if row_errors:
                errors.extend(row_errors)
                continue
        clean_rows.append({"row_no": row_no, "values": parsed})
    return clean_rows, errors


# ---------------------------------------------------------------------------
# الإنشاء
# ---------------------------------------------------------------------------
def _create_and_clean(model, **kwargs):
    """إنشاء + `full_clean()` قبل الحفظ: `objects.create` يتجاوز `clean()`

    حارس الراتب السالب في hr/models.py داخل `clean()`، و`Employee.save()`
    لا يناديه، فصف Excel براتب أساسي سالب كان يُحفظ ويغذّي المرتبات —
    وكل مسارات الكتابة في الموديول تمر بـ`ValidatedModelSerializer` الذي
    ينادي `full_clean()`، فالاستيراد وحده كان يفلت.
    """
    obj = model(**kwargs)
    obj.full_clean()
    obj.save()
    return obj


def _create_row(entity_key, company, values, branch=None):
    """ينشئ سجلًا واحدًا من صف نظيف — يُستدعى فقط بعد التحقق."""
    if entity_key == "products":
        category = None
        if values.get("category"):
            category, _ = Category.objects.get_or_create(company=company, name=values["category"])
        return _create_and_clean(
            Product,
            company=company,
            name=values["name"],
            sku=values["sku"],
            category=category,
            unit=values.get("unit") or "قطعة",
            purchase_price=values.get("purchase_price") or Decimal("0"),
            sale_price=values.get("sale_price") or Decimal("0"),
            tax_rate=values.get("tax_rate") or Decimal("0"),
            barcode=values.get("barcode") or None,
            reorder_level=values.get("reorder_level") or Decimal("0"),
        )
    if entity_key == "customers":
        # عبر خدمة الشركاء ليُرحَّل قيد الرصيد الافتتاحي (1100 مقابل
        # 3100) كما في الإنشاء من الواجهة — إنشاء مباشر بلا قيد كان
        # يفصل دفتر العميل عن الأستاذ العام.
        from partners.services import create_customer_with_opening

        return create_customer_with_opening(
            company=company,
            name=values["name"],
            opening_balance=values.get("opening_balance") or Decimal("0"),
            phone=values.get("phone") or "",
            email=values.get("email") or "",
            tax_number=values.get("tax_number") or "",
            credit_limit=values.get("credit_limit") or Decimal("0"),
        )
    if entity_key == "suppliers":
        # كالعميل: قيد الرصيد الافتتاحي (3100 مقابل 2000).
        from partners.services import create_supplier_with_opening

        return create_supplier_with_opening(
            company=company,
            name=values["name"],
            opening_balance=values.get("opening_balance") or Decimal("0"),
            phone=values.get("phone") or "",
            email=values.get("email") or "",
            tax_number=values.get("tax_number") or "",
        )
    if entity_key == "employees":
        employee_values = {
            "company": company,
            # عملة الراتب إلزامية في الموديل و`Employee.save()` يملؤها من
            # الشركة، لكن `full_clean()` يسبق `save()` فيرفضها فارغة.
            "currency": company.currency,
            "code": values["code"],
            "full_name_ar": values["full_name_ar"],
            "phone": values.get("phone") or "",
            "email": values.get("email") or "",
            "hire_date": values["hire_date"],
            "basic_salary": values.get("basic_salary") or Decimal("0"),
            "branch": branch,
        }
        # الإدارة/المسمى اختياريان: تمريرهما None صراحةً يرفضه full_clean.
        if values.get("department_obj") is not None:
            employee_values["department"] = values["department_obj"]
        if values.get("position_obj") is not None:
            employee_values["position"] = values["position_obj"]
        return _create_and_clean(Employee, **employee_values)
    raise ValidationError(f"الكيان «{entity_key}» غير معروف.")


def _create_journal_group(company, branch, group_rows, actor=None):
    """ينشئ قيد يومية **مسودة** من أسطر مرجع واحد — بلا ترحيل.

    القيد المرفوض (غير متوازن، حساب غير موجود، سطر بلا مبلغ، مرجع مستورد
    سابقًا) يتراجع وحده ويُدرَج في تقرير الأخطاء على صفوفه، وبقية الملف
    يكمل. المراجع المستوردة سابقًا تُعرف بمرجعها على القيد نفسه
    (source_type/source_id) فلا يتكرر الاستيراد عند رفع الملف مرتين.
    """
    from accounting.models import ChartOfAccount, JournalEntry
    from accounting.services import post_journal

    first = group_rows[0]["values"]
    ref = (first.get("entry_ref") or "").strip()
    if JournalEntry.objects.filter(
        company=company, source_type="journal_import", source_id=f"{company.pk}:{ref}"
    ).exists():
        raise ValidationError(f"القيد {ref} مستورد بالفعل — لا يُستورد مرتين.")
    lines = []
    total_debit = Decimal("0")
    total_credit = Decimal("0")
    for row in group_rows:
        values = row["values"]
        code = (values.get("account_code") or "").strip()
        account = ChartOfAccount.objects.filter(company=company, code=code).first()
        if account is None:
            raise ValidationError(f"الحساب {code} غير موجود في دليل حسابات الشركة (صف {row['row_no']}).")
        debit = Decimal(str(values.get("debit") or "0"))
        credit = Decimal(str(values.get("credit") or "0"))
        if debit < 0 or credit < 0:
            raise ValidationError(f"صف {row['row_no']}: المبالغ لا تكون سالبة — استخدم الطرف الآخر.")
        if debit == 0 and credit == 0:
            raise ValidationError(f"صف {row['row_no']}: سطر بلا مدين ولا دائن.")
        total_debit += debit
        total_credit += credit
        lines.append({"account": account, "debit": debit, "credit": credit})
    if total_debit != total_credit:
        raise ValidationError(f"القيد {ref} غير متوازن: مدين {total_debit} ≠ دائن {total_credit}.")
    if total_debit == 0:
        raise ValidationError(f"القيد {ref} بلا مبالغ.")
    return post_journal(
        company=company,
        entry_date=first.get("entry_date"),
        description=(first.get("description") or f"قيد مستورد {ref}")[:200],
        lines=lines,
        source_type="journal_import",
        source_id=f"{company.pk}:{ref}",
        created_by=actor,
        branch=branch,
        as_draft=True,
    )


def _create_invoice_group(entity_key, company, branch, group_rows, actor=None):
    """ينشئ فاتورة مسودة واحدة من بنود مرجع واحد — بلا ترحيل ولا قيد."""
    first = group_rows[0]["values"]
    notes = "\n".join(dict.fromkeys(v["values"].get("notes") or "" for v in group_rows if v["values"].get("notes")))
    if entity_key == "sales_invoices":
        from retail.models import SalesInvoice, SalesInvoiceLine
        from retail.services import apply_sales_invoice_adjustments, compute_invoice_totals

        invoice = SalesInvoice(
            company=company,
            branch=branch,
            customer=first["partner_obj"],
            warehouse=first.get("warehouse_obj"),
            invoice_date=first["invoice_date"],
            payment_method=first.get("payment_method_code") or SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.DRAFT,
            notes=notes,
            created_by=actor,
        )
        invoice.full_clean(exclude=["number"])
        invoice.save()
        for row in group_rows:
            values = row["values"]
            product = values["product_obj"]
            SalesInvoiceLine.objects.create(
                invoice=invoice,
                product=product,
                quantity=values["quantity"],
                unit_price=values["unit_price"],
                discount_amount=values.get("discount_amount") or Decimal("0"),
                tax_rate=values["tax_rate"] if values.get("tax_rate") is not None else product.tax_rate,
            )
        apply_sales_invoice_adjustments(invoice)
        compute_invoice_totals(invoice)
        invoice.save()
        return invoice
    from purchasing.models import PurchaseInvoice, PurchaseInvoiceLine
    from purchasing.services import apply_invoice_currency_totals

    invoice = PurchaseInvoice(
        company=company,
        branch=branch,
        supplier=first["partner_obj"],
        warehouse=first.get("warehouse_obj"),
        invoice_date=first["invoice_date"],
        status=PurchaseInvoice.Status.DRAFT,
        notes=notes,
        created_by=actor,
    )
    invoice.full_clean(exclude=["number"])
    invoice.save()
    for row in group_rows:
        values = row["values"]
        product = values["product_obj"]
        PurchaseInvoiceLine.objects.create(
            invoice=invoice,
            product=product,
            quantity=values["quantity"],
            unit_cost=values["unit_cost"],
            tax_rate=values["tax_rate"] if values.get("tax_rate") is not None else product.tax_rate,
        )
    apply_invoice_currency_totals(invoice)
    invoice.save()
    return invoice


def _row_creation_error(row_no, exc):
    """خطأ صف واحد من `ValidationError` رفعه `full_clean()` أو خدمة الإنشاء."""
    message_dict = getattr(exc, "message_dict", None)
    if message_dict:
        field, messages = next(iter(message_dict.items()))
        # قيد فرادة (باركود مكرر) يُرفع تحت NON_FIELD_ERRORS لا تحت حقل،
        # فيُعرض كخطأ صف عام بدل مفتاح داخلي في الواجهة.
        return {
            "row": row_no,
            "field": "row" if field == NON_FIELD_ERRORS else field,
            "message": str(messages[0]),
        }
    message = exc.messages[0] if getattr(exc, "messages", None) else str(exc)
    return {"row": row_no, "field": "row", "message": message}


def run_import(entity_key, company, mapping, rows, branch=None, actor=None, file_name=""):
    """يستورد الصفوف النظيفة ويتخطى الفاسدة.

    يعيد {created, skipped, errors}: created عدد ما أُنشئ، وskipped عدد
    ما رُفض، وerrors قائمة الأخطاء (رقم الصف + الحقل + السبب بالعربية).

    كل الصفوف في معاملة واحدة: خطأ غير متوقع في صف (DataError مثلًا)
    يتراجع عن الملف كله — ملف نصف مستورد أسوأ من ملف لم يُستورد، لأن
    من يراه يفترض أنه اكتمل. الصفوف المرفوضة بالتحقق تُستبعد قبل أي
    كتابة، فلا تشارك في هذه المعاملة.

    `ValidationError` وحده استثناء مقصود: `_validate_rows` لا يعرف كل
    قيود الموديل (فرادة الباركود مثلًا)، فصف يرفضه `full_clean()` أو خدمة
    الإنشاء يُنشأ له savepoint خاص — يتراجع وحده ويُدرَج في تقرير الأخطاء
    برقم صفه، ويكمل الملف. قبل ذلك كان صف واحد فاسد يُرجع الملف كله 400.
    """
    entity_def(entity_key)
    branch = _import_destination(entity_key, company, branch)
    clean_rows, errors = _validate_rows(entity_key, company, mapping, rows, branch=branch)
    created = 0
    created_rows = 0
    created_ids = []
    # الفواتير تُنشأ مجمعة بالمرجع: فشل مجموعة يتراجع بها وحدها وتُسجَّل
    # أخطاؤها على صفوفها، وبقية الفواتير تكمل.
    if entity_key in INVOICE_ENTITIES:
        groups = {}
        for row in clean_rows:
            groups.setdefault((row["values"].get("invoice_ref") or "").strip(), []).append(row)
        units = list(groups.values())
    elif entity_key == "journal_entries":
        # كل مرجع قيد واحد: أسطره تُجمَع قيدًا واحدًا فيتعامل معه الفحص
        # والتوازن كوحدة، وفشله لا يسقط بقية الملف.
        groups = {}
        for row in clean_rows:
            groups.setdefault((row["values"].get("entry_ref") or "").strip(), []).append(row)
        units = list(groups.values())
    else:
        units = [[row] for row in clean_rows]
    with transaction.atomic():
        for unit in units:
            try:
                # savepoint لكل وحدة إنشاء: التي يرفضها full_clean (أو خدمة
                # الإنشاء) تتراجع وحدها وتُسجَّل خطأ، بدل أن تُسقط الملف كله.
                with transaction.atomic():
                    if entity_key in INVOICE_ENTITIES:
                        obj = _create_invoice_group(entity_key, company, branch, unit, actor=actor)
                    elif entity_key == "journal_entries":
                        obj = _create_journal_group(company, branch, unit, actor=actor)
                    else:
                        obj = _create_row(entity_key, company, unit[0]["values"], branch=branch)
            except ValidationError as exc:
                for row in unit:
                    errors.append(_row_creation_error(row["row_no"], exc))
                continue
            created_ids.append(obj.pk)
            created += 1
            created_rows += len(unit)
        if created_ids:
            # سطر تدقيق واحد للدفعة (لا سطر لكل صف): الملف والكيان والعدد
            # وأول عشرة معرّفات — ٥٠٠ سطر لملف واحد يخرّب سجل التدقيق.
            from audit.services import log_action

            log_action(
                user=actor,
                company=company,
                action="import",
                resource_type=f"import_{entity_key}",
                label=f"استيراد {entity_key} من {file_name or 'ملف'}",
                details={
                    "entity": entity_key,
                    "file": file_name,
                    "created": created,
                    "created_ids": created_ids[:10],
                    "created_ids_truncated": len(created_ids) > 10,
                },
            )
    return {
        "created": created,
        "created_rows": created_rows,
        "skipped": len(rows) - created_rows,
        "errors": errors,
    }


def preview_import(entity_key, company, mapping, rows, branch=None):
    """معاينة قبل الاستيراد — تحقق كامل بلا إنشاء أي سجل.

    يعيد {total_rows, valid_rows, invalid_rows, preview, errors}:
    preview أول 10 صفوف صالحة بقيمها المطابَقة، وerrors أول 50 خطأ.
    """
    branch = _import_destination(entity_key, company, branch)
    clean_rows, errors = _validate_rows(entity_key, company, mapping, rows, branch=branch)
    defn = entity_def(entity_key)
    labels = {f["key"]: f["label_ar"] for f in defn["fields"]}
    preview = []
    for row in clean_rows[:10]:
        preview.append(
            {
                "row_no": row["row_no"],
                "values": {labels[k]: _display_value(v) for k, v in row["values"].items() if k in labels},
            }
        )
    return {
        # الفرع الذي ستُنشأ فيه الصفوف (الموظفون خاصة) — يظهر في المعاينة
        # فلا يُفاجأ المستخدم بفرع غير الذي يعمل عليه.
        "branch": branch.name if branch is not None else "",
        "total_rows": len(rows),
        "valid_rows": len(clean_rows),
        # للفواتير: كم فاتورة ستُنشأ من الصفوف الصالحة (تجميع بالمرجع).
        "valid_invoices": (
            len({(r["values"].get("invoice_ref") or "").strip() for r in clean_rows})
            if entity_key in INVOICE_ENTITIES
            else None
        ),
        # للقيود: كم قيدًا سيُنشأ من الصفوف الصالحة (تجميع بالمرجع).
        "valid_entries": (
            len({(r["values"].get("entry_ref") or "").strip() for r in clean_rows})
            if entity_key == "journal_entries"
            else None
        ),
        "invalid_rows": len(rows) - len(clean_rows),
        "preview": preview,
        "errors": errors[:50],
    }


def _display_value(value):
    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return str(value)


# ---------------------------------------------------------------------------
# التصدير والقوالب
# ---------------------------------------------------------------------------
def _mask_partner_money(hide):
    """إخفاء الأرقام المالية للشريك لمستخدم مقيّد بفرع."""

    def value(amount):
        return "" if hide else amount

    return value


def _export_rows(entity_key, company, branch=None, hide_partner_money=False, hide_salary=False):
    """صفوف التصدير: (العناوين، صفوف القيم) — نفس حقول الاستيراد."""
    defn = entity_def(entity_key)
    fields = defn["fields"]
    if entity_key == "employees" and hide_salary:
        # عمود الراتب يخص مشاهدي المرتبات (بند 18/12 LM-003): التصدير يبقى
        # متاحًا بصلاحية العرض، بلا أرقام أجور.
        fields = [f for f in fields if f["key"] != "basic_salary"]
    headers = [f["label_ar"] for f in fields]
    rows = []
    if entity_key == "products":
        qs = Product.objects.filter(company=company).select_related("category")
        for p in qs:
            rows.append(
                [
                    p.name,
                    p.sku,
                    p.category.name if p.category else "",
                    p.unit,
                    p.purchase_price,
                    p.sale_price,
                    p.tax_rate,
                    p.barcode or "",
                    p.reorder_level,
                ]
            )
    elif entity_key == "customers":
        # العميل كيان على مستوى الشركة (بلا فرع)، فصفوفه تُصدَّر كاملة
        # لمستخدم الفرع — لكن **أرقامه المالية** (الرصيد الافتتاحي وحد
        # الائتمان) أرصدة فروع أخرى، فتُصدَّر فارغة لمستخدم مقيّد بفرع
        # وتظهر كاملة لمن يملك كل الفروع. نفس المعالجة للمورّد.
        money = _mask_partner_money(hide_partner_money)
        for c in Customer.objects.filter(company=company):
            rows.append([c.name, c.phone, c.email, c.tax_number, money(c.credit_limit), money(c.opening_balance)])
    elif entity_key == "suppliers":
        money = _mask_partner_money(hide_partner_money)
        for s in Supplier.objects.filter(company=company):
            rows.append([s.name, s.phone, s.email, s.tax_number, money(s.opening_balance)])
    elif entity_key == "employees":
        # فرع الموظف هو نطاق التصدير: مستخدم فرع لا يُنزل رواتب
        # فروع أخرى في ملف Excel.
        qs = Employee.objects.filter(company=company)
        if branch is not None:
            qs = qs.filter(branch=branch)
        qs = qs.select_related("department", "position")
        for e in qs:
            row = [
                e.code,
                e.full_name_ar,
                e.department.name_ar if e.department else "",
                e.position.name_ar if e.position else "",
                e.phone,
                e.email,
                e.hire_date,
            ]
            if not hide_salary:
                row.append(e.basic_salary)
            rows.append(row)
    elif entity_key in INVOICE_ENTITIES:
        # تصدير بنود الفواتير بنفس أعمدة الاستيراد — المرجع هو رقم
        # الفاتورة أو معرّفها للمسودة، فيُعاد استيراد الملف كما هو.
        if entity_key == "sales_invoices":
            from retail.models import SalesInvoice

            qs = SalesInvoice.objects.filter(company=company)
            if branch is not None:
                qs = qs.filter(branch=branch)
            qs = qs.select_related("customer", "warehouse").prefetch_related("lines__product")
            for inv in qs:
                for line in inv.lines.all():
                    rows.append(
                        [
                            inv.number or f"#{inv.pk}",
                            inv.customer.name if inv.customer else "",
                            inv.invoice_date,
                            inv.warehouse.code if inv.warehouse else "",
                            inv.payment_method,
                            line.product.sku,
                            line.quantity,
                            line.unit_price,
                            line.discount_amount,
                            line.tax_rate,
                            inv.notes,
                        ]
                    )
        else:
            from purchasing.models import PurchaseInvoice

            qs = PurchaseInvoice.objects.filter(company=company)
            if branch is not None:
                qs = qs.filter(branch=branch)
            qs = qs.select_related("supplier", "warehouse").prefetch_related("lines__product")
            for inv in qs:
                for line in inv.lines.all():
                    rows.append(
                        [
                            inv.number or f"#{inv.pk}",
                            inv.supplier.name,
                            inv.invoice_date,
                            inv.warehouse.code if inv.warehouse else "",
                            line.product.sku,
                            line.quantity,
                            line.unit_cost,
                            line.tax_rate,
                            inv.notes,
                        ]
                    )
    return headers, rows


def build_workbook(headers, rows):
    """يبني ملف .xlsx في الذاكرة من عناوين وصفوف."""
    from core.excel import neutralise_formula_cells

    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append([_workbook_cell(v) for v in row])
        # تحييد حقن الصيغ: بيانات مستخدم (اسم عميل/مورد/موظف) تبدأ بـ«=»
        # أو «+» أو «-» أو «@» تُكتب نصًا صريحًا لا صيغةً تُنفَّذ.
        neutralise_formula_cells(ws[ws.max_row])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _workbook_cell(value):
    if isinstance(value, Decimal):
        return float(value)
    return value


def export_workbook(entity_key, company, branch=None, hide_partner_money=False, hide_salary=False):
    """ملف Excel ببيانات الكيان الحالية — داخل نطاق الفرع المطلوب."""
    headers, rows = _export_rows(
        entity_key,
        company,
        branch=branch,
        hide_partner_money=hide_partner_money,
        hide_salary=hide_salary,
    )
    return build_workbook(headers, rows)


def template_workbook(entity_key):
    """قالب: صف العناوين — وللفواتير صفا مثال بمرجع واحد يوضحان التجميع."""
    defn = entity_def(entity_key)
    headers = [f["label_ar"] for f in defn["fields"]]
    examples = {
        "sales_invoices": [
            ["فاتورة-1", "اسم العميل كما في البرنامج", "2026-01-01", "", "آجل", "SKU-1", 2, 100, 0, 14, ""],
            ["فاتورة-1", "اسم العميل كما في البرنامج", "2026-01-01", "", "آجل", "SKU-2", 1, 50, 0, 14, ""],
        ],
        "purchase_invoices": [
            ["فاتورة-1", "اسم المورد كما في البرنامج", "2026-01-01", "", "SKU-1", 2, 80, 14, ""],
            ["فاتورة-1", "اسم المورد كما في البرنامج", "2026-01-01", "", "SKU-2", 1, 40, 14, ""],
        ],
    }
    return build_workbook(headers, examples.get(entity_key, []))
