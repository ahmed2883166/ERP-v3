"""محرك تصدير التقارير إلى Excel (xlsx) وCSV — بلا معرفة بتقرير بعينه.

التقرير يُبنى في `export_specs` كـ`Document` من نفس نتيجة الخدمة التي تُعرض
على الشاشة، ويُكتب هنا:
- ترويسة موحّدة: اسم الشركة والفرع، اسم التقرير، الفترة، العملة، ومن أعدّه ومتى.
- الأرقام أرقام فعلية في الخلية (لا نصوص) بتنسيق عملة، والتواريخ تواريخ حقيقية.
- CSV بترميز UTF-8 مع BOM ليفتح عربيًا صحيحًا في Excel، وبلا فواصل آلاف
  حتى يقرأه Excel رقمًا لا نصًا.

قاعدة أمان: أي نص يبدأ بـ = أو + أو - أو @ يُكتب نصًا صريحًا في xlsx
(لا صيغة)، ويُسبق بعلامة اقتباس في CSV — وإلا نُفِّذ محتوى من قاعدة
البيانات كصيغة عند فتح الملف (CSV/Formula injection).
"""

from __future__ import annotations

import csv
import datetime
import io
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# أنواع الأعمدة: تُحدد تنسيق الخلية وطريقة كتابتها في CSV.
TEXT = "text"
MONEY = "money"
NUMBER = "number"
INT = "int"
DATE = "date"
PERCENT = "percent"
BOOL = "bool"
# AUTO: النوع يُستنتج من القيمة نفسها (وللصف أن يعلن نوعه في مفتاح kind).
AUTO = "auto"

MONEY_FORMAT = "#,##0.00"
NUMBER_FORMAT = "#,##0.00"
INT_FORMAT = "#,##0"
PERCENT_FORMAT = '0.00"%"'
# صيغة العرض الموحّدة للتاريخ في كل شاشات البرنامج وملفاته: dd/mm/yyyy
DATE_FORMAT = "dd/mm/yyyy"
DATETIME_FORMAT = "dd/mm/yyyy hh:mm"

MAX_WIDTH = 46
MIN_WIDTH = 10
# أقصى عدد صفوف تُقاس عليها عروض الأعمدة (ملفات كبيرة: العرض من أول صفوف).
WIDTH_SCAN_ROWS = 400

_FORMULA_PREFIXES = ("=", "+", "-", "@")
_HEADER_FILL = PatternFill("solid", fgColor="DDEBF7")
_TITLE_FONT = Font(bold=True, size=12)
_BOLD = Font(bold=True)
_THIN = Side(style="thin", color="B7B7B7")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_TOTAL_BORDER = Border(top=Side(style="medium", color="404040"))
_ROW_BORDER = Border(bottom=Side(style="hair", color="D0D0D0"))
_RIGHT = Alignment(horizontal="right", vertical="center")


@dataclass(frozen=True)
class Column:
    """عمود في جدول تقرير: مفتاح القيمة في الصف + عنوانه العربي + نوعه."""

    key: str
    label: str
    kind: str = TEXT


@dataclass
class Section:
    """قسم في ورقة التقرير: عنوان + جدول + سطر إجمالي اختياري."""

    title: str
    columns: list[Column]
    rows: list[dict] = field(default_factory=list)
    totals: dict | None = None
    totals_label: str = "الإجمالي"
    note: str = ""


@dataclass
class Document:
    """التقرير كاملًا قبل الكتابة: عنوانه وفترته وسطوره وأقسامه."""

    title: str
    period: str = ""
    filters: list[tuple[str, str]] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class Header:
    """ترويسة الملف: مَن أعدّه ومتى ولأي شركة وفرع وبأي عملة."""

    company_name: str
    branch_name: str
    currency: str
    exported_by: str
    exported_at: datetime.datetime
    company_tax_number: str = ""


# ---------------------------------------------------------------------------
# تحويل القيم — لا ترفع استثناء أبدًا: قيمة غير مفهومة تُكتب نصًا كما هي.
# ---------------------------------------------------------------------------


def value_of(row, key):
    """قيمة مفتاح داخل صف — يدعم المسار النقطي (movements.period_profit)."""
    if not key:
        return None
    current = row
    for part in key.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
        if current is None:
            return None
    return current


def to_number(value):
    """رقم من قيمة قد تكون نصًا أو Decimal — None إن لم تكن رقمًا."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).strip().replace(",", "").replace(" ", "")
    if not text:
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def to_date(value):
    """تاريخ من قيمة نصية ISO أو كائن تاريخ — None إن لم تكن تاريخًا."""
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str):
        try:
            return datetime.date.fromisoformat(value.strip()[:10])
        except ValueError:
            return None
    return None


def is_truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "نعم")
    return bool(value)


def _infer_kind(value) -> str:
    if isinstance(value, bool):
        return BOOL
    if isinstance(value, (datetime.date, datetime.datetime)):
        return DATE
    if isinstance(value, (int, float, Decimal)):
        return NUMBER
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return TEXT
        if to_date(text) is not None and len(text) >= 8 and text[:4].isdigit() and text[4] == "-":
            return DATE
        if to_number(text) is not None:
            return NUMBER
    return TEXT


def _needs_text_guard(text: str) -> bool:
    return bool(text) and text[0] in _FORMULA_PREFIXES and to_number(text) is None


def _write_cell(sheet, row_index, column_index, value, kind, row=None):
    """كتابة خلية واحدة بالنوع الصحيح — والقيمة التي لا تُحوَّل تُكتب نصًا."""
    if kind == AUTO:
        kind = (row or {}).get("kind") or _infer_kind(value)
    cell = sheet.cell(row=row_index, column=column_index)
    if value is None or value == "":
        cell.value = None
        return cell
    if kind in (MONEY, NUMBER, INT, PERCENT):
        number = to_number(value)
        if number is None:
            cell.value = str(value)
            cell.alignment = _RIGHT
            return cell
        if kind == INT:
            cell.value = int(number)
            cell.number_format = INT_FORMAT
        else:
            cell.value = number
            cell.number_format = (
                MONEY_FORMAT if kind == MONEY else (NUMBER_FORMAT if kind == NUMBER else PERCENT_FORMAT)
            )
    elif kind == DATE:
        date_value = to_date(value)
        if date_value is None:
            cell.value = str(value)
        else:
            cell.value = date_value
            cell.number_format = DATE_FORMAT
    elif kind == BOOL:
        cell.value = "نعم" if is_truthy(value) else "لا"
    else:
        text = str(value)
        cell.value = text
        if _needs_text_guard(text):
            # النص يبدأ بـ = أو + أو - أو @ — يُثبَّت نصًا صريحًا بلا تنفيذ.
            cell.data_type = "s"
    cell.alignment = _RIGHT
    return cell


def _sheet_title(title: str) -> str:
    """اسم ورقة صالح: بلا رموز المسار والأقواس وبحد 31 حرفًا."""
    cleaned = "".join(ch for ch in (title or "تقرير") if ch not in "\\/*?:[]")
    return cleaned.strip()[:31] or "تقرير"


def _write_header(sheet, document: Document, header: Header) -> int:
    """ترويسة الملف — تُرجع رقم أول صف حر بعدها."""
    sheet.cell(row=1, column=1, value=header.company_name).font = Font(bold=True, size=14)
    pairs: list[tuple[str, str]] = [
        ("الفرع", header.branch_name),
        ("التقرير", document.title),
    ]
    if document.period:
        pairs.append(("الفترة", document.period))
    pairs.append(("العملة", header.currency))
    if header.company_tax_number:
        pairs.append(("الرقم الضريبي", header.company_tax_number))
    pairs.append(("أُعدّ بواسطة", header.exported_by))
    row = 2
    for label, value in pairs:
        sheet.cell(row=row, column=1, value=label).font = _BOLD
        cell = sheet.cell(row=row, column=2, value=value)
        cell.alignment = _RIGHT
        row += 1
    sheet.cell(row=row, column=1, value="تاريخ الإعداد").font = _BOLD
    # Excel يرفض تواريخ بمنطقة زمنية: التاريخ محلي أصلًا فيُكتب بلا tzinfo.
    stamp_value = header.exported_at
    if getattr(stamp_value, "tzinfo", None) is not None:
        stamp_value = stamp_value.replace(tzinfo=None)
    stamp = sheet.cell(row=row, column=2, value=stamp_value)
    stamp.number_format = DATETIME_FORMAT
    stamp.alignment = _RIGHT
    row += 1
    for label, value in document.filters:
        sheet.cell(row=row, column=1, value=label).font = _BOLD
        sheet.cell(row=row, column=2, value=value).alignment = _RIGHT
        row += 1
    return row


def _write_section(sheet, section: Section, row: int) -> tuple[int, int]:
    """كتابة قسم — تُرجع (صف عنوان الجدول، أول صف حر بعده)."""
    columns = section.columns
    width = max(1, len(columns))
    if section.title:
        sheet.cell(row=row, column=1, value=section.title).font = _TITLE_FONT
        sheet.cell(row=row, column=1).alignment = _RIGHT
        if width > 1:
            sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=width)
        row += 1
    header_row = row
    for index, column in enumerate(columns, start=1):
        cell = sheet.cell(row=row, column=index, value=column.label)
        cell.font = _BOLD
        cell.fill = _HEADER_FILL
        cell.border = _BORDER
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    row += 1
    for item in section.rows:
        for index, column in enumerate(columns, start=1):
            cell = _write_cell(sheet, row, index, value_of(item, column.key), column.kind, item)
            # فاصل صف واضح لكل خلية — الجدول يُقرأ صفًا صفًا في Excel أيضًا.
            cell.border = _ROW_BORDER
        row += 1
    if section.totals:
        for index, column in enumerate(columns, start=1):
            value = section.totals.get(column.key)
            if index == 1 and value in (None, ""):
                value = section.totals_label
            cell = _write_cell(sheet, row, index, value, column.kind)
            cell.font = _BOLD
            cell.border = _TOTAL_BORDER
        row += 1
    if section.note:
        sheet.cell(row=row, column=1, value=section.note).font = Font(italic=True, size=9)
        row += 1
    return header_row, row


def _fit_columns(sheet) -> None:
    """عرض الأعمدة بحسب أطول قيمة ظاهرة فيها (بحد أدنى وأقصى)."""
    last_row = min(sheet.max_row, WIDTH_SCAN_ROWS)
    for column_index in range(1, sheet.max_column + 1):
        longest = 0
        for row_index in range(1, last_row + 1):
            value = sheet.cell(row=row_index, column=column_index).value
            if value is None:
                continue
            text = value.strftime("%Y-%m-%d %H:%M") if isinstance(value, datetime.datetime) else str(value)
            longest = max(longest, len(text))
        sheet.column_dimensions[get_column_letter(column_index)].width = min(MAX_WIDTH, max(MIN_WIDTH, longest + 2))


def render_xlsx(document: Document, header: Header) -> bytes:
    """ملف Excel (xlsx) للتقرير — ورقة واحدة بترويسة وأقسام."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = _sheet_title(document.title)
    # التقارير عربية: الورقة من اليمين لليسار، والعمود الأول (العنوان) يمينًا.
    sheet.sheet_view.rightToLeft = True
    row = _write_header(sheet, document, header)
    first_table_header = None
    for section in document.sections:
        if not section.rows and not section.totals:
            continue
        row += 1
        table_header, row = _write_section(sheet, section, row)
        if first_table_header is None:
            first_table_header = table_header
    for note in document.notes:
        row += 1
        sheet.cell(row=row, column=1, value=note).font = Font(italic=True, size=9)
    if first_table_header is not None:
        # تثبيت الترويسة عند التمرير في الجداول الطويلة.
        sheet.freeze_panes = sheet.cell(row=first_table_header + 1, column=1)
    _fit_columns(sheet)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _csv_value(value, kind, row=None) -> str:
    """قيمة خلية CSV: أرقام بلا فواصل آلاف، تواريخ ISO، ونص آمن من الصيغ."""
    if kind == AUTO:
        kind = (row or {}).get("kind") or _infer_kind(value)
    if value is None or value == "":
        return ""
    if kind in (MONEY, NUMBER, PERCENT):
        number = to_number(value)
        return "" if number is None else f"{number:.2f}"
    if kind == INT:
        number = to_number(value)
        return "" if number is None else str(int(number))
    if kind == DATE:
        date_value = to_date(value)
        # نفس صيغة الشاشة: dd/mm/yyyy بدل ISO في ملف CSV.
        return "" if date_value is None else date_value.strftime("%d/%m/%Y")
    if kind == BOOL:
        return "نعم" if is_truthy(value) else "لا"
    text = str(value)
    if _needs_text_guard(text):
        return "'" + text
    return text


def render_csv(document: Document, header: Header) -> bytes:
    """ملف CSV للتقرير — UTF-8 مع BOM، والتواريخ ISO والأرقام بلا فواصل."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow([header.company_name])
    writer.writerow(["الفرع", header.branch_name])
    writer.writerow(["التقرير", document.title])
    if document.period:
        writer.writerow(["الفترة", document.period])
    writer.writerow(["العملة", header.currency])
    if header.company_tax_number:
        writer.writerow(["الرقم الضريبي", header.company_tax_number])
    writer.writerow(["أُعدّ بواسطة", header.exported_by])
    writer.writerow(["تاريخ الإعداد", header.exported_at.strftime("%d/%m/%Y %H:%M")])
    for label, value in document.filters:
        writer.writerow([label, value])
    for section in document.sections:
        if not section.rows and not section.totals:
            continue
        writer.writerow([])
        if section.title:
            writer.writerow([section.title])
        writer.writerow([column.label for column in section.columns])
        for item in section.rows:
            writer.writerow([_csv_value(value_of(item, column.key), column.kind, item) for column in section.columns])
        if section.totals:
            cells = []
            for index, column in enumerate(section.columns, start=1):
                value = section.totals.get(column.key)
                if index == 1 and value in (None, ""):
                    value = section.totals_label
                cells.append(_csv_value(value, column.kind))
            writer.writerow(cells)
        if section.note:
            writer.writerow([section.note])
    for note in document.notes:
        writer.writerow([])
        writer.writerow([note])
    return "\ufeff".encode("utf-8") + buffer.getvalue().encode("utf-8")
