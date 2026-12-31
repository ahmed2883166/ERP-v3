"""خدمات جاهزية الربط: حمولات رسمية، صندوق صادر، زكاة، وبصمات.

حد الشبكة واضح: بناء الحمولة والمعاينة والتصدير يعمل دائمًا، أما
الإرسال الفعلي فيتطلب تفعيل الربط + بيانات اعتماد/شهادة من الجهة،
والمحوّل يرفع خطأ صريحًا عند غيابها بدل ادعاء نجاح وهمي.
"""

import base64
import csv
import hashlib
import io
import json
from collections import defaultdict
from datetime import datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from xml.sax.saxutils import escape

from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone

from core.country_features import assert_feature_available, einvoice_authority_for_country
from core.clock import today as clock_today, local_date
from core.services import assert_not_self_approval

from . import crypto
from .clients import EtaClient, SubmissionRejected, TransportError, ZatcaClient

from .models import (
    AttendanceSettings,
    DeviceToken,
    EInvoiceRecord,
    EInvoiceSubmission,
    IntegrationSettings,
    RawPunch,
    ZakatReturn,
)

CENT = Decimal("0.01")


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP)


def _decimal_str(value) -> str:
    """Decimal كنص مضبوط الخانات — لا float في حمولة الضريبة."""
    return str(_money(value))


def _quantity_str(value) -> str:
    return format(Decimal(value or 0).normalize(), "f")


def get_settings(company) -> IntegrationSettings:
    obj, _ = IntegrationSettings.objects.get_or_create(company=company)
    return obj


def get_attendance_settings(company) -> AttendanceSettings:
    obj, _ = AttendanceSettings.objects.get_or_create(company=company)
    # القيم الافتراضية نصية ("09:00") — عند الإنشاء تبقى str في الذاكرة
    # حتى إعادة القراءة، وdatetime.combine يرفضها؛ وحّدها time دائمًا.
    for field in ("shift_start", "shift_end"):
        value = getattr(obj, field)
        if isinstance(value, str):
            setattr(obj, field, time.fromisoformat(value))
    return obj


# ---------------------------------------------------------------------------
# الفاتورة الإلكترونية: بناء الحمولة الرسمية
# ---------------------------------------------------------------------------


def _invoice_snapshot(invoice):
    company = invoice.company
    customer = invoice.customer
    lines = list(invoice.lines.select_related("product").all())
    lines.sort(key=lambda line: getattr(line, "pk", 0) or 0)
    return company, customer, lines


def _line_discount_shares(invoice, lines):
    """حصص كل سطر من خصم مستوى المستند — بنفس توزيع الفاتورة نفسه.

    الترويسة تُحسب من `compute_doc_totals` (توزيع بأكبر البواقي ثم ضريبة
    كل سطر على صافيه بعد حصته). بناء السطور من إجمالي السطر قبل الحصة
    كان يجعل ضريبة السطر أكبر من حصة الترويسة، فتختلف الترويسة عن مجموع
    السطور وتُرفض الوثيقة. الاستيراد من نفس الدالة يضمن توزيعًا واحدًا
    لا نسختين تتباعدان.
    """
    from retail.services import _allocate_discount

    totals = [line.line_total or Decimal("0") for line in lines]
    subtotal = sum(totals, Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
    # الخصم بعملة البنود نفسها: الأجنبي بخصمه الأجنبي (discount_total_fc)
    # كما يفعل compute_invoice_totals. أخذ خصم العملة الأساسية على بنود
    # بعملة أجنبية يعطي حصصًا أكبر من البند (مبالغ سالبة في مستند ضريبي).
    # compute_invoice_totals يمرّر discount_total_fc دائمًا (بعملة البنود)،
    # فنأخذ نفس الرقم: للعملة الأساسية يتساوى مع discount_total.
    discount_fc = getattr(invoice, "discount_total_fc", None)
    if discount_fc is None:
        discount_fc = getattr(invoice, "discount_total", 0)
    discount_total = Decimal(str(discount_fc or "0")).quantize(CENT, rounding=ROUND_HALF_UP)
    if not totals or discount_total <= 0:
        return [Decimal("0")] * len(lines)
    # نفس حارس compute_doc_totals: خصم أكبر من الإجمالي خطأ بيانات، لا
    # يُترجم إلى حصص سالبة تُرسل للهيئة.
    if discount_total > subtotal:
        raise ValueError("خصم المستند أكبر من إجمالي البنود — راجع الفاتورة قبل الإرسال.")
    return _allocate_discount(totals, subtotal, discount_total)


def ensure_record(invoice, authority=None) -> EInvoiceRecord:
    """سجل البيانات الرسمية للفاتورة — يُنشأ عند الطلب فقط، لا عند الترحيل."""
    settings_obj = get_settings(invoice.company)
    # الجهة الافتراضية من جدول بنود البلد الواحد: ZATCA للسعودية، ETA لمصر.
    authority = authority or (
        settings_obj.authority
        if settings_obj.authority != IntegrationSettings.Authority.NONE
        else IntegrationSettings.Authority(einvoice_authority_for_country(invoice.company.country))
    )
    record, _ = EInvoiceRecord.objects.get_or_create(
        sales_invoice=invoice,
        defaults={"company": invoice.company, "authority": authority},
    )
    record.authority = authority
    record.seller_tax_number = settings_obj.tax_registration_number or invoice.company.tax_number or ""
    record.buyer_tax_number = (invoice.customer.tax_number if invoice.customer_id else "") or ""
    record.qr_payload = build_qr_payload(invoice, record)
    if authority == IntegrationSettings.Authority.ZATCA and record.icv is None:
        # ICV يُخصص مرة واحدة لكل فاتورة داخل معاملة تقفل صف الإعدادات،
        # فتأخذ كل فاتورة رقمًا متسلسلًا بلا فجوات ولا تكرار.
        with transaction.atomic():
            record.icv = _next_icv(invoice.company)
            record.save(update_fields=["icv"])
    record.save()
    return record


def build_qr_payload(invoice, record=None) -> str:
    """حمولة QR بصيغة TLV (وسوم ZATCA 1-5) مشفرة base64."""
    company = invoice.company
    issued = datetime.combine(invoice.invoice_date, time.min).isoformat() + "Z"
    fields = [
        (1, company.name or ""),
        (2, (record.seller_tax_number if record else company.tax_number) or ""),
        (3, issued),
        (4, f"{_money(invoice.total):.2f}"),
        (5, f"{_money(invoice.tax_total):.2f}"),
    ]
    raw = b""
    for tag, value in fields:
        data = str(value).encode("utf-8")
        raw += bytes([tag, len(data)]) + data
    return base64.b64encode(raw).decode()


def _document_totals(invoice):
    """مجاميع المستند **بعملته**: الأجنبي بمجاميعه الأجنبية، وإلا بالأساسية.

    الحمولات الرسمية كانت تخلط: البنود بعملة الفاتورة والترويسة بالإجماليات
    الأساسية، فتخرج حمولة بعملتين وإجماليات لا تطابق بنودها (فاتورة 100
    دولار بسعر 50 تظهر بندًا 100 وإجمالي 5,700).
    """
    foreign = bool(invoice.currency_id and invoice.currency_id != invoice.company.currency_id)
    if foreign and invoice.total_fc is not None:
        return {
            "subtotal": invoice.subtotal_fc or Decimal("0"),
            "discount": invoice.discount_total_fc or Decimal("0"),
            "tax": invoice.tax_total_fc or Decimal("0"),
            "total": invoice.total_fc or Decimal("0"),
            "foreign": True,
        }
    return {
        "subtotal": invoice.subtotal,
        "discount": invoice.discount_total,
        "tax": invoice.tax_total,
        "total": invoice.total,
        "foreign": False,
    }


def build_eta_payload(invoice, record) -> dict:
    """وثيقة ETA JSON (فاتورة مبيعات) بالحقول الرسمية الأساسية."""
    company, customer, lines = _invoice_snapshot(invoice)
    totals = _document_totals(invoice)
    rate = invoice.exchange_rate or Decimal("1")
    invoice_lines = []
    shares = _line_discount_shares(invoice, lines)
    for line, share in zip(lines, shares):
        gross = _money(line.line_total)
        # صافي السطر بعد حصته من خصم المستند: نفس أساس ضريبة الترويسة،
        # فمجموع ضريبة السطور = ضريبة الترويسة (قاعدة ETA 26) بالبناء.
        net = _money(gross - share)
        tax = _money(net * Decimal(line.tax_rate or 0) / Decimal(100))
        invoice_lines.append(
            {
                "description": line.description or line.product.name,
                "itemType": "GS1",
                "itemCode": line.product.sku or str(line.product_id),
                "unitType": "EA",
                "quantity": _quantity_str(line.quantity),
                "internalCode": line.product.sku or "",
                "salesTotal": _decimal_str(gross),
                "total": _decimal_str(net + tax),
                "valueDifference": 0,
                "totalTaxableFees": 0,
                "netTotal": _decimal_str(net),
                # salesTotal صافٍ من خصم البند أصلًا، فالمعروض على السطر
                # هو حصة خصم المستند وحدها — جمع خصم البند هنا يخصمه مرتين.
                "itemsDiscount": _decimal_str(share),
                "unitValue": {
                    "currencySold": (invoice.currency.code if invoice.currency_id else company.currency.code),
                    # amountEGP بالعملة الأساسية دائمًا، والسعر المعلن بعملة
                    # الفاتورة: كان يضع سعر العملة الأجنبية في خانة الجنيه.
                    "amountEGP": _decimal_str(_money(line.unit_price) * rate),
                },
                "discount": {"rate": 0, "amount": _decimal_str(share)},
                "taxableItems": [
                    {
                        "taxType": "T1",
                        "amount": _decimal_str(tax),
                        "subType": "V009",
                        "rate": _quantity_str(line.tax_rate or 0),
                    }
                ],
            }
        )
    return {
        "issuer": {
            "address": {
                "country": "EG",
                "governate": "",
                "regionCity": "",
                "street": company.address or "",
                "buildingNumber": "",
            },
            "type": "B",
            "id": record.seller_tax_number,
            "name": company.name,
        },
        "receiver": {
            "address": {
                "country": "EG",
                "governate": "",
                "regionCity": "",
                "street": (customer.address if customer else "") or "",
                "buildingNumber": "",
            },
            "type": "B" if record.buyer_tax_number else "P",
            "id": record.buyer_tax_number,
            "name": customer.name if customer else "عميل نقدي",
        },
        "documentType": "I",
        "documentTypeVersion": "1.0",
        "dateTimeIssued": datetime.combine(invoice.invoice_date, time.min).isoformat() + "Z",
        "taxpayerActivityCode": "",
        "internalID": invoice.number,
        "purchaseOrderReference": "",
        "purchaseOrderDescription": "",
        "salesOrderReference": "",
        "salesOrderDescription": "",
        "proformaInvoiceNumber": "",
        "payment": {
            "bankName": "",
            "bankAddress": "",
            "bankAccountNo": "",
            "bankAccountIBAN": "",
            "swiftCode": "",
            "terms": "",
        },
        "delivery": {
            "approach": "",
            "packaging": "",
            "dateValidity": "",
            "exportPort": "",
            "countryOfOrigin": "",
            "grossWeight": 0,
            "netWeight": 0,
            "terms": "",
        },
        "invoiceLines": invoice_lines,
        "totalDiscountAmount": _decimal_str(totals["discount"]),
        "totalSalesAmount": _decimal_str(totals["subtotal"]),
        "netAmount": _decimal_str(totals["subtotal"] - totals["discount"]),
        "taxTotals": [{"taxType": "T1", "amount": _decimal_str(totals["tax"])}],
        "totalAmount": _decimal_str(totals["total"]),
        "extraDiscountAmount": 0,
        "totalItemsDiscountAmount": _decimal_str(totals["discount"]),
    }


# بصمة «الفاتورة السابقة» لأول فاتورة في السلسلة: base64 لـSHA-256 للحرف
# "0" — نص صريح في قواعد ZATCA (BR-KSA-27، XML Implementation Standard v1.2
# ص ٥٥–٥٦): «the equivalent for base64 encoded SHA256 of "0" (zero)».
ZATCA_FIRST_PIH = "NWZlY2ViNjZmZmM4NmYzOGQ5NTI3ODZjNmQ2OTZjNzljMmRiYzIzOWRkNGU5MWI0NjcyOWQ3M2EyN2ZiNTdlOQ=="


def _zatca_subtype(record) -> str:
    """نوع المستند في ``name``: 01 فاتورة ضريبية (B2B)، 02 فاتورة مبسطة (B2C).

    XML Implementation Standard v1.2، 11.2.1: «01 for tax invoice، 02 for
    simplified tax invoice»، وباقي الخانات أعلام المعاملة (صفر = لا شيء).
    المبسطة هي التي لا تحمل رقمًا ضريبيًا للمشتري.
    """
    return "02" if not (record.buyer_tax_number or "").strip() else "01"


def _next_icv(company) -> int:
    """العدّاد التسلسلي (ICV، KSA-16) للشركة — أرقام فقط وبلا فجوات.

    القفل على صف الإعدادات يجعل سجلين متزامنين يأخذان رقمين مختلفين،
    والقيد الفريد (company, icv) يمنع التكرار حتى لو تجاوز أحدهم القفل.
    """
    IntegrationSettings.objects.select_for_update().get_or_create(company=company)
    last = EInvoiceRecord.objects.filter(company=company, icv__isnull=False).aggregate(Max("icv"))["icv__max"]
    return (last or 0) + 1


def _previous_invoice_hash(company, icv: int) -> str:
    """بصمة الفاتورة السابقة (PIH، KSA-13): بصمة السجل الذي قبله في السلسلة."""
    if icv <= 1:
        return ZATCA_FIRST_PIH
    previous = EInvoiceRecord.objects.filter(company=company, icv=icv - 1).exclude(invoice_hash="").first()
    return previous.invoice_hash if previous else ZATCA_FIRST_PIH


def _zatca_address(entity, settings_obj, *, seller: bool) -> str:
    """عنوان الطرف كـPostalAddress: رقم المبنى أربعة أرقام شرط ZATCA (BR-KSA-37)."""
    building = (getattr(settings_obj, "seller_building_number", "") or "") if seller else ""
    street = (getattr(settings_obj, "seller_street", "") or "") if seller else ""
    district = (getattr(settings_obj, "seller_district", "") or "") if seller else ""
    city = (getattr(settings_obj, "seller_city", "") or "") if seller else ""
    postal = (getattr(settings_obj, "seller_postal_code", "") or "") if seller else ""
    if not seller:
        # عنوان المشتري النصي الحر: سطر واحد، والباقي فارغ كما تسمح قواعد
        # الفاتورة الضريبية عند غياب حقول عنوان منفصلة على العميل.
        street = (getattr(entity, "address", "") or "")[:255]
    return (
        "<cac:PostalAddress>"
        f"<cbc:StreetName>{escape(street)}</cbc:StreetName>"
        f"<cbc:BuildingNumber>{escape(building)}</cbc:BuildingNumber>"
        f"<cbc:CitySubdivisionName>{escape(district)}</cbc:CitySubdivisionName>"
        f"<cbc:CityName>{escape(city)}</cbc:CityName>"
        f"<cbc:PostalZone>{escape(postal)}</cbc:PostalZone>"
        "<cac:Country><cbc:IdentificationCode>SA</cbc:IdentificationCode></cac:Country>"
        "</cac:PostalAddress>"
    )


def build_zatca_payload(invoice, record) -> str:
    """فاتورة ZATCA بصيغة UBL 2.1 حسب XML Implementation Standard v1.2.

    المراجع: حقول KSA الإلزامية (UUID، ICV، PIH، QR، الختم) في الفصل ١٢،
    ونوع المستند في ١١.٢.١، و«ضريبة العملة المحاسبية SAR» في BR-KSA-EN16931-02،
    و«رقم المبنى أربعة أرقام» في BR-KSA-37.
    """
    company, customer, lines = _invoice_snapshot(invoice)
    # عنوان المنشأة من إعدادات الربط إن وُجدت؛ بلا إعدادات يبقى العنوان
    # فارغًا (المعاينة تعمل قبل التهيئة) ولا يُنشأ صف إعدادات من مسار قراءة.
    settings_obj = getattr(company, "integration_settings", None)
    currency = invoice.currency.code if invoice.currency_id else company.currency.code
    totals = _document_totals(invoice)
    subtype = _zatca_subtype(record)
    icv = getattr(record, "icv", None) or 1
    pih = _previous_invoice_hash(company, icv)
    rate = invoice.exchange_rate or Decimal("1")
    document_rate = lines[0].tax_rate if lines else 0

    line_xml = []
    for idx, line in enumerate(lines, start=1):
        net = _money(line.line_total)
        # ZATCA: ضريبة المستند تُقرَّب على مستوى المستند (§10) لا كمجموع
        # سطور مقرّبة، فمبلغ السطر يبقى مبلغه كما هو بلا توزيع خصم المستند
        # (الخصم يظهر في AllowanceTotalAmount على مستوى المستند).
        tax = _money(net * Decimal(line.tax_rate or 0) / Decimal(100))
        line_xml.append(
            f"""<cac:InvoiceLine><cbc:ID>{idx}</cbc:ID>
<cbc:InvoicedQuantity unitCode="PCE">{line.quantity}</cbc:InvoicedQuantity>
<cbc:LineExtensionAmount currencyID="{currency}">{net:.2f}</cbc:LineExtensionAmount>
<cac:TaxTotal><cbc:TaxAmount currencyID="{currency}">{tax:.2f}</cbc:TaxAmount>
<cbc:RoundingAmount currencyID="{currency}">{net + tax:.2f}</cbc:RoundingAmount>
<cac:TaxSubtotal><cbc:TaxableAmount currencyID="{currency}">{net:.2f}</cbc:TaxableAmount>
<cbc:TaxAmount currencyID="{currency}">{tax:.2f}</cbc:TaxAmount>
<cac:TaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>{line.tax_rate or 0}</cbc:Percent>
<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:TaxCategory></cac:TaxSubtotal></cac:TaxTotal>
<cac:Item><cbc:Name>{escape(line.description or line.product.name)}</cbc:Name>
<cac:ClassifiedTaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>{line.tax_rate or 0}</cbc:Percent>
<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:ClassifiedTaxCategory></cac:Item>
<cac:Price><cbc:PriceAmount currencyID="{currency}">{_money(line.unit_price):.2f}</cbc:PriceAmount>
<cbc:BaseQuantity unitCode="PCE">1</cbc:BaseQuantity></cac:Price>
</cac:InvoiceLine>"""
        )

    # ضريبة بعملة المحاسبة SAR إلزامية حين تختلف عملة المستند (BR-KSA-EN16931-02).
    tax_in_sar = _money(totals["tax"] * rate) if currency != "SAR" else _money(totals["tax"])
    sar_total = (
        f'<cac:TaxTotal><cbc:TaxAmount currencyID="SAR">{tax_in_sar:.2f}</cbc:TaxAmount></cac:TaxTotal>'
        if currency != "SAR"
        else ""
    )
    buyer_name = escape(customer.name if customer else "عميل نقدي")
    buyer_id = escape(record.buyer_tax_number or "")
    qr_reference = ""  # يُضاف بعد التوقيع: QR المبسطة يحتوي التوقيع نفسه

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
 xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
<cbc:ProfileID>reporting:1.0</cbc:ProfileID>
<cbc:ID>{escape(invoice.number)}</cbc:ID>
<cbc:UUID>{record.uuid}</cbc:UUID>
<cbc:IssueDate>{invoice.invoice_date.isoformat()}</cbc:IssueDate>
<cbc:IssueTime>00:00:00</cbc:IssueTime>
<cbc:InvoiceTypeCode name="{subtype}00000">388</cbc:InvoiceTypeCode>
<cbc:DocumentCurrencyCode>{currency}</cbc:DocumentCurrencyCode>
<cbc:TaxCurrencyCode>SAR</cbc:TaxCurrencyCode>
<cac:AdditionalDocumentReference><cbc:ID>ICV</cbc:ID><cbc:UUID>{icv}</cbc:UUID></cac:AdditionalDocumentReference>
<cac:AdditionalDocumentReference><cbc:ID>PIH</cbc:ID>
<cac:Attachment><cbc:EmbeddedDocumentBinaryObject mimeCode="text/plain">{pih}</cbc:EmbeddedDocumentBinaryObject></cac:Attachment></cac:AdditionalDocumentReference>
{qr_reference}<cac:AccountingSupplierParty><cac:Party>
<cac:PartyIdentification><cbc:ID schemeID="CRN">{escape(record.seller_tax_number)}</cbc:ID></cac:PartyIdentification>
{_zatca_address(company, settings_obj, seller=True)}
<cac:PartyTaxScheme><cbc:CompanyID>{escape(record.seller_tax_number)}</cbc:CompanyID>
<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:PartyTaxScheme>
<cac:PartyLegalEntity><cbc:RegistrationName>{escape(company.name)}</cbc:RegistrationName></cac:PartyLegalEntity>
</cac:Party></cac:AccountingSupplierParty>
<cac:AccountingCustomerParty><cac:Party>
<cac:PartyTaxScheme><cbc:CompanyID>{buyer_id}</cbc:CompanyID>
<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:PartyTaxScheme>
<cac:PartyLegalEntity><cbc:RegistrationName>{buyer_name}</cbc:RegistrationName></cac:PartyLegalEntity>
</cac:Party></cac:AccountingCustomerParty>
{sar_total}<cac:TaxTotal><cbc:TaxAmount currencyID="{currency}">{_money(totals["tax"]):.2f}</cbc:TaxAmount>
<cac:TaxSubtotal><cbc:TaxableAmount currencyID="{currency}">{_money(totals["subtotal"] - totals["discount"]):.2f}</cbc:TaxableAmount>
<cbc:TaxAmount currencyID="{currency}">{_money(totals["tax"]):.2f}</cbc:TaxAmount>
<cac:TaxCategory><cbc:ID>S</cbc:ID><cbc:Percent>{_quantity_str(document_rate)}</cbc:Percent>
<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:TaxCategory></cac:TaxSubtotal></cac:TaxTotal>
<cac:LegalMonetaryTotal>
<cbc:LineExtensionAmount currencyID="{currency}">{_money(totals["subtotal"]):.2f}</cbc:LineExtensionAmount>
<cbc:TaxExclusiveAmount currencyID="{currency}">{_money(totals["subtotal"] - totals["discount"]):.2f}</cbc:TaxExclusiveAmount>
<cbc:TaxInclusiveAmount currencyID="{currency}">{_money(totals["total"]):.2f}</cbc:TaxInclusiveAmount>
<cbc:AllowanceTotalAmount currencyID="{currency}">{_money(totals["discount"]):.2f}</cbc:AllowanceTotalAmount>
<cbc:PayableAmount currencyID="{currency}">{_money(totals["total"]):.2f}</cbc:PayableAmount>
</cac:LegalMonetaryTotal>
{"".join(line_xml)}
</Invoice>"""


class IntegrationUnavailable(Exception):
    """الربط غير مهيأ للإرسال الفعلي — خطأ صريح لا نجاح وهمي."""


class EtaAdapter:
    """إرسال ETA الفعلي: ختم إلكتروني بالمفتاح الخاص ثم OAuth2 ثم الإرسال."""

    authority = IntegrationSettings.Authority.ETA

    def build_payload(self, invoice, record):
        return json.dumps(build_eta_payload(invoice, record), ensure_ascii=False)

    def submit(self, settings_obj, payload, record=None):
        if not settings_obj.private_key or not settings_obj.certificate:
            raise IntegrationUnavailable(
                "إرسال ETA الفعلي يحتاج الشهادة والمفتاح الخاص للختم الإلكتروني من مصلحة الضرائب."
            )
        document = json.loads(payload)
        seal = crypto.eta_seal(document, settings_obj.private_key)
        return EtaClient(settings_obj).submit_document(document, seal)


class ZatcaAdapter:
    """إرسال ZATCA الفعلي: ختم UBL بالمفتاح الخاص ثم إخلاء/إبلاغ بالـCSID."""

    authority = IntegrationSettings.Authority.ZATCA

    def build_payload(self, invoice, record):
        return build_zatca_payload(invoice, record)

    def submit(self, settings_obj, payload, record=None):
        if not settings_obj.private_key or not settings_obj.certificate:
            raise IntegrationUnavailable(
                "إرسال ZATCA الفعلي يحتاج شهادة الربط (CSID) والمفتاح الخاص من هيئة الزكاة والضريبة والجمارك."
            )
        signed_xml, invoice_hash = _sign_zatca_document(settings_obj, payload, record)
        # فاتورة B2B (مشتري برقم ضريبي) تُخلَّى، وفاتورة B2C تُبلَّغ.
        clearance = bool(getattr(record, "buyer_tax_number", ""))
        return ZatcaClient(settings_obj).submit_signed_invoice(
            signed_xml,
            invoice_hash=invoice_hash,
            invoice_uuid=getattr(record, "uuid", ""),
            secret=settings_obj.client_secret,
            clearance=clearance,
        )


def _sign_zatca_document(settings_obj, payload: str, record):
    """توقيع مستند ZATCA ووسمه، ثم إدراج QR للمبسّطة — مسار واحد للإرسال والفحص.

    الفحص والإرسال يجب أن يمرّا بنفس التوقيع تمامًا، وإلا اختُبر مستند
    غير المستند الذي يُرسل. يعيد (الـXML الموقّع، بصمة الفاتورة).
    """
    signed = crypto.sign_zatca_invoice(payload, settings_obj.private_key, settings_obj.certificate)
    signed_xml = crypto.stamp_zatca_invoice(payload, settings_obj.private_key, settings_obj.certificate, signed=signed)
    invoice_hash = signed["invoice_digest"]
    if record is None:
        return signed_xml, invoice_hash
    if not getattr(record, "buyer_tax_number", ""):
        # المبسّطة: مرجع QR داخل المستند (KSA-14). يُبنى بعد التوقيع لأن
        # وسم التوقيع (7) جزء من محتواه، ويُدرج بعد البصمة لأن BR-KSA-26
        # يستبعد مرجع QR من الحساب.
        qr = crypto.build_zatca_qr_phase2(
            seller_name=record.company.name or "",
            vat_number=record.seller_tax_number or "",
            issued_at=timezone.localtime(),
            total_with_vat=_money(record.sales_invoice.total),
            vat_total=_money(record.sales_invoice.tax_total),
            invoice_hash_b64=invoice_hash,
            signature_b64=signed["signature_b64"],
            public_key_b64=crypto.public_key_b64(settings_obj.private_key),
        )
        signed_xml = crypto.insert_qr_reference(signed_xml, qr)
        record.qr_payload = qr
    record.invoice_hash = invoice_hash
    record.save(update_fields=["qr_payload", "invoice_hash", "updated_at"])
    return signed_xml, invoice_hash


ADAPTERS = {EtaAdapter.authority: EtaAdapter(), ZatcaAdapter.authority: ZatcaAdapter()}


def _transient_record(invoice, authority=None) -> EInvoiceRecord:
    """سجل في الذاكرة لمعاينة فاتورة لم يُنشأ لها سجل بعد — بلا حفظ.

    المعاينة تُستدعى بصلاحية قراءة (`tax:view`)، فلا يجوز أن تنشئ سجلًا
    رسميًا ولا تكتب حمولة/هاش.
    """
    settings_obj = get_settings(invoice.company)
    authority = authority or (
        settings_obj.authority
        if settings_obj.authority != IntegrationSettings.Authority.NONE
        else IntegrationSettings.Authority(einvoice_authority_for_country(invoice.company.country))
    )
    record = EInvoiceRecord(
        sales_invoice=invoice,
        company=invoice.company,
        authority=authority,
    )
    record.seller_tax_number = settings_obj.tax_registration_number or invoice.company.tax_number or ""
    record.buyer_tax_number = (invoice.customer.tax_number if invoice.customer_id else "") or ""
    record.qr_payload = build_qr_payload(invoice, record)
    return record


def build_payload(invoice, record) -> str:
    """حمولة الجهة الرسمية للسجل — نقطة اختيار المحوّل الوحيدة."""
    adapter = ADAPTERS.get(record.authority)
    if adapter is None:
        raise ValueError(f"جهة الفاتورة الإلكترونية غير معروفة: {record.authority!r} — استخدم eta أو zatca.")
    return adapter.build_payload(invoice, record)


def payload_preview(invoice, authority=None):
    """معاينة/تصدير الحمولة — تعمل دائمًا حتى والربط معطّل، وبلا أي كتابة.

    قبل الإصلاح كانت المعاينة تنشئ السجل وتكتب الجهة المطلوبة على سجل
    قائم: معاينة بجهة أخرى على سجل «مقبول» كانت تعيد توجيه سجل رسمي
    وتغيّر QR وهاش الحمولة مع بقاء الحالة والمرجع، وبجهة غير معروفة
    ترمي KeyError (500). الآن:
    - سجل قائم: تُبنى الحمولة منه كما هو، وجهة مخالفة تُرفض (400).
    - بلا سجل: سجل غير محفوظ في الذاكرة فقط.
    """
    record = EInvoiceRecord.objects.filter(sales_invoice=invoice).first()
    if record is not None:
        if authority and authority != record.authority:
            raise ValueError(
                "جهة السجل الرسمي لا تُغيَّر من المعاينة — السجل مسجَّل على جهة أخرى؛ الإرسال يتبع جهة الربط المضبوطة."
            )
        return record, build_payload(invoice, record)
    record = _transient_record(invoice, authority=authority)
    return record, build_payload(invoice, record)


ACTIVE_SUBMISSION_STATUSES = (
    EInvoiceSubmission.Status.QUEUED,
    EInvoiceSubmission.Status.SENDING,
    EInvoiceSubmission.Status.ACCEPTED,
)


def _assert_invoice_submittable(invoice):
    """الإرسال الإلكتروني للمعتمدة/المرحّلة فقط — لا مسودة ولا مرفوضة
    ولا معكوسة ولا بانتظار الاعتماد."""
    from retail.models import SalesInvoice

    if invoice.status not in (SalesInvoice.Status.APPROVED, SalesInvoice.Status.POSTED):
        raise ValueError(
            "لا تُرسل إلكترونيًا إلا فاتورة معتمدة أو مرحّلة — "
            f"حالة الفاتورة {invoice.number} الحالية: {invoice.get_status_display()}."
        )


@transaction.atomic
def queue_submission(invoice):
    """إضافة الفاتورة لصندوق الصادر — فقط عند التفعيل + بيانات الاعتماد.

    قفل صف الفاتورة أولًا: طلبا إرسال متزامنان لنفس الفاتورة يتسلسلان،
    والثاني يرى الطلب النشط الذي أنشأه الأول فيُرفض — ويؤكّد ذلك قيد
    فريد جزئي في قاعدة البيانات على الطلب النشط لكل سجل فاتورة.
    """
    from retail.models import SalesInvoice

    invoice = (
        SalesInvoice.objects.select_for_update(of=("self",)).select_related("company", "customer").get(pk=invoice.pk)
    )
    _assert_invoice_submittable(invoice)
    settings_obj = get_settings(invoice.company)
    if not settings_obj.enabled:
        raise IntegrationUnavailable(
            "الربط غير مفعّل — فعّله من إعدادات الربط أولًا. الفاتورة نفسها سليمة ولا تحتاج الربط."
        )
    if not settings_obj.has_credentials:
        raise IntegrationUnavailable("بيانات اعتماد الربط غير مكتملة — أدخل معرّف العميل والسر/الشهادة أولًا.")
    record = ensure_record(invoice, authority=settings_obj.authority)
    payload = build_payload(invoice, record)
    record.payload_hash = hashlib.sha256(payload.encode()).hexdigest()
    record.save(update_fields=["payload_hash", "updated_at"])
    record = EInvoiceRecord.objects.select_for_update().get(pk=record.pk)
    if record.submissions.filter(status__in=ACTIVE_SUBMISSION_STATUSES).exists():
        raise ValueError(f"يوجد طلب إرسال نشط بالفعل للفاتورة {invoice.number} — لا يُنشأ طلب مكرر.")
    try:
        # نقطة حفظ داخلية: كسر القيد الفريد لا يسمّم المعاملة الخارجية.
        with transaction.atomic():
            submission = EInvoiceSubmission.objects.create(record=record, request_payload=payload)
    except IntegrityError as exc:
        raise ValueError(f"يوجد طلب إرسال نشط بالفعل للفاتورة {invoice.number} — لا يُنشأ طلب مكرر.") from exc
    record.status = EInvoiceRecord.Status.PENDING
    record.save(update_fields=["status", "updated_at"])
    return submission


@transaction.atomic
def process_submission(submission):
    """محاولة إرسال واحدة؛ الفشل يُسجَّل مع موعد إعادة محاولة."""
    # قفل الطلب وإعادة فحص حالة الفاتورة: فاتورة عُكست بعد إدراجها
    # في الصادر لا تُرسل، ومعالجتان متزامنتان لا ترسلان مرتين.
    submission = (
        EInvoiceSubmission.objects.select_for_update(of=("self",))
        .select_related("record", "record__company", "record__sales_invoice")
        .get(pk=submission.pk)
    )
    if submission.status not in (EInvoiceSubmission.Status.QUEUED, EInvoiceSubmission.Status.FAILED):
        raise ValueError("طلب الإرسال ليس في الانتظار ولا فاشلًا قابلًا لإعادة المحاولة.")
    _assert_invoice_submittable(submission.record.sales_invoice)
    if submission.record.submissions.filter(status__in=ACTIVE_SUBMISSION_STATUSES).exclude(pk=submission.pk).exists():
        raise ValueError("يوجد طلب إرسال نشط آخر لنفس الفاتورة — لا يُعالج هذا الطلب.")
    settings_obj = get_settings(submission.record.company)
    submission.attempts += 1
    submission.status = EInvoiceSubmission.Status.SENDING
    submission.save(update_fields=["attempts", "status", "updated_at"])
    try:
        if not settings_obj.ready_to_submit:
            raise IntegrationUnavailable("الربط غير مفعّل أو بيانات الاعتماد ناقصة.")
        adapter = ADAPTERS[submission.record.authority]
        response = adapter.submit(settings_obj, submission.request_payload, submission.record)
    except SubmissionRejected as exc:
        # رفض من الجهة نفسها: إعادة الإرسال كما هو لا تُغيّر النتيجة.
        submission.status = EInvoiceSubmission.Status.REJECTED
        submission.error = str(exc)
        submission.next_retry_at = None
        submission.save(update_fields=["status", "error", "next_retry_at", "updated_at"])
        submission.record.status = EInvoiceRecord.Status.REJECTED
        submission.record.last_error = str(exc)
        submission.record.save(update_fields=["status", "last_error", "updated_at"])
        return submission
    except TransportError as exc:
        # فشل شبكة/خدمة. نتيجة غير مؤكدة (مهلة/5xx/رد مشوّه بعد الإرسال)
        # لا تُعاد تلقائيًا: الجهة قد تكون سجّلت الفاتورة، فالإعادة تكررها.
        # تبقى فاشلة بلا موعد إعادة حتى يراجع المستخدم بوابة الجهة.
        uncertain = getattr(exc, "outcome_uncertain", False)
        submission.status = EInvoiceSubmission.Status.FAILED
        if uncertain:
            submission.error = (
                "النتيجة غير مؤكدة: أُرسل الطلب ولم يصل رد موثوق من الجهة. "
                "راجع بوابة الجهة قبل إعادة الإرسال — الإعادة قد تكرر الفاتورة."
            )
        else:
            submission.error = str(exc)
        submission.next_retry_at = (
            timezone.now() + timedelta(minutes=min(60, 5 * submission.attempts))
            if exc.retryable and not uncertain
            else None
        )
        submission.save(update_fields=["status", "error", "next_retry_at", "updated_at"])
        submission.record.last_error = submission.error
        submission.record.save(update_fields=["last_error", "updated_at"])
        return submission
    except IntegrationUnavailable as exc:
        submission.status = EInvoiceSubmission.Status.FAILED
        submission.error = str(exc)
        submission.next_retry_at = timezone.now() + timedelta(minutes=min(60, 5 * submission.attempts))
        submission.save(update_fields=["status", "error", "next_retry_at", "updated_at"])
        submission.record.last_error = str(exc)
        submission.record.save(update_fields=["last_error", "updated_at"])
        return submission
    response = response or {}
    submission.status = EInvoiceSubmission.Status.ACCEPTED
    submission.response_payload = response
    submission.error = ""
    # مرجع الإرسال يُحفظ في عمود مستقل: هو مفتاح متابعة الحالة لاحقًا.
    submission.authority_submission_id = str(response.get("submission_id") or "")[:128]
    submission.authority_status = str(response.get("authority_status") or "")[:32]
    submission.status_checked_at = timezone.now()
    submission.save(
        update_fields=[
            "status",
            "response_payload",
            "error",
            "authority_submission_id",
            "authority_status",
            "status_checked_at",
            "updated_at",
        ]
    )
    record = submission.record
    record.status = EInvoiceRecord.Status.ACCEPTED
    record.submitted_at = timezone.now()
    record.authority_reference = str(response.get("reference", ""))
    record.authority_status = submission.authority_status
    record.save(update_fields=["status", "submitted_at", "authority_reference", "authority_status", "updated_at"])
    return submission


# ---------------------------------------------------------------------------
# متابعة الحالة بعد الإرسال
# ---------------------------------------------------------------------------

# حالات مستند ETA النهائية (Get Submission / Get Document Details):
# https://sdk.invoicing.eta.gov.eg/einvoicingapi/09-get-submission/
ETA_FINAL_DOCUMENT_STATUSES = frozenset({"valid", "invalid", "rejected", "cancelled"})
ETA_STATUS_LABELS = {
    "submitted": "قُبض للفحص — الفحص جارٍ",
    "valid": "صالح ضريبيًا",
    "invalid": "غير صالح — فشل الفحص",
    "rejected": "رفضه المستلم",
    "cancelled": "ملغى",
}


def _eta_document_entry(body: dict, *, internal_id: str, reference: str) -> dict:
    """سطر المستند الخاص بنا داخل رد Get Submission.

    الرد قد يحمل عدة مستندات (إرسال دفعة)؛ نطابق أولًا بالمعرّف الداخلي
    الذي أرسلناه (رقم الفاتورة)، ثم بمرجع الجهة، ثم نأخذ الأول.
    """
    documents = [item for item in _as_sequence(body.get("documentSummary")) if isinstance(item, dict)]
    for item in documents:
        if internal_id and str(item.get("internalId") or "") == internal_id:
            return item
    for item in documents:
        if reference and str(item.get("uuid") or "") == reference:
            return item
    return documents[0] if documents else {}


def _as_sequence(value) -> list:
    return value if isinstance(value, list) else []


def _collect_messages(payload, *, limit: int = 5) -> list[str]:
    """كل رسائل الخطأ النصية داخل رد الجهة — بأي عمق كانت.

    شكل رد الفحص يختلف بين المستندات والإصدارات، والمستخدم يحتاج السبب
    لا الشكل: نجمع الرسائل ونوحّدها ونحدّها بعدد معقول.
    """
    messages: list[str] = []
    stack = [payload]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            message = current.get("message") or current.get("error")
            if isinstance(message, str) and message.strip():
                text = message.strip()
                if text not in messages:
                    messages.append(text)
            stack.extend(value for value in current.values() if isinstance(value, (dict, list)))
        elif isinstance(current, list):
            stack.extend(item for item in current if isinstance(item, (dict, list)))
        if len(messages) >= limit:
            break
    return messages[:limit]


def _eta_failure_reason(settings_obj, entry: dict, status: str) -> str:
    """سبب الرفض بالعربي من الجهة نفسها — لا نص عام بلا تفصيل."""
    label = ETA_STATUS_LABELS.get(status, status)
    document_uuid = str(entry.get("uuid") or "")
    details: list[str] = []
    if status == "invalid" and document_uuid:
        # تفاصيل الفحص تُقرأ بعد انتهاء المعالجة فقط (حالة نهائية)، وهو
        # ما يسمح به التوثيق صراحةً: واجهات المستند للاسترجاع بعد الفحص
        # لا لمتابعة الإرسال. https://sdk.invoicing.eta.gov.eg/integrationpractices/
        try:
            details = _collect_messages(EtaClient(settings_obj).get_document_details(document_uuid))
        except (TransportError, ValueError):
            details = []
    if details:
        return f"{label}: " + " | ".join(details)
    return f"{label} — راجع بوابة مصلحة الضرائب لتفاصيل الفحص."


@transaction.atomic
def refresh_submission_status(submission):
    """متابعة حالة مستند بعد الإرسال — ETA عبر Get Submission.

    «مقبولة» بعد الإرسال تعني أن ETA قبضت المستند للفحص، لا أنه صالح
    ضريبيًا. هذه الدالة تقرأ الحالة النهائية وتحدّث السجل، ولا تفترض
    نجاحًا لم يُقرأ من الجهة.
    """
    submission = (
        EInvoiceSubmission.objects.select_for_update(of=("self",))
        .select_related("record", "record__company", "record__sales_invoice")
        .get(pk=submission.pk)
    )
    record = submission.record
    settings_obj = get_settings(record.company)
    if record.authority == IntegrationSettings.Authority.ZATCA:
        # ZATCA تعيد الحالة النهائية (CLEARED/REPORTED أو أخطاء) في رد
        # الإخلاء/الإبلاغ نفسه، ولا تنشر واجهة استعلام لاحقة للمستند.
        raise ValueError(
            "ZATCA ترجع الحالة النهائية في رد الإرسال نفسه — لا استعلام لاحق. "
            f"الحالة المسجلة: {submission.authority_status or 'غير معروفة'}."
        )
    if not submission.authority_submission_id:
        raise ValueError("لا يوجد معرّف إرسال (submissionId) لهذا الطلب — أعد الإرسال لتحصل على معرّف تتابعه.")
    body = EtaClient(settings_obj).get_submission(submission.authority_submission_id)
    entry = _eta_document_entry(
        body,
        internal_id=str(record.sales_invoice.number or ""),
        reference=str(record.authority_reference or ""),
    )
    status = str(entry.get("status") or "").strip().lower()
    overall = str(body.get("overallStatus") or "").strip().lower()
    submission.status_checked_at = timezone.now()
    submission.authority_status = (status or overall)[:32]
    record.authority_status = submission.authority_status
    if status == "valid":
        submission.status = EInvoiceSubmission.Status.ACCEPTED
        submission.error = ""
        record.status = EInvoiceRecord.Status.ACCEPTED
        record.last_error = ""
    elif status in ETA_FINAL_DOCUMENT_STATUSES:
        reason = _eta_failure_reason(settings_obj, entry, status)
        submission.status = EInvoiceSubmission.Status.REJECTED
        submission.error = reason
        record.status = EInvoiceRecord.Status.REJECTED
        record.last_error = reason
    # غير النهائية (submitted / in progress / رد بلا حالة): تُترك الحالة
    # كما هي — «الفحص جارٍ» ليس نتيجة، وتغييرها ادعاء لم تقله الجهة.
    submission.save(update_fields=["status", "authority_status", "error", "status_checked_at", "updated_at"])
    record.save(update_fields=["status", "authority_status", "last_error", "updated_at"])
    return submission


# ---------------------------------------------------------------------------
# فحص الامتثال عند ZATCA (قبل شهادة الإنتاج)
# ---------------------------------------------------------------------------


def _compliance_sample_invoice(company):
    """عيّنة الفحص: فاتورة معتمدة/مرحّلة، ويُفضَّل ما عليه رقم ضريبي للمشتري.

    فحص الامتثال يرسل مستندًا حقيقيًا إلى ZATCA في بيئة الاختبار، فالفاتورة
    المعتمدة القائمة أصدق من مستند مصنوع للعرض.
    """
    from retail.models import SalesInvoice

    statuses = (SalesInvoice.Status.APPROVED, SalesInvoice.Status.POSTED)
    queryset = SalesInvoice.objects.filter(company=company, status__in=statuses).order_by("-id")
    with_buyer_tax = queryset.exclude(customer__tax_number="").first()
    return with_buyer_tax or queryset.first()


def run_compliance_check(company, invoice=None):
    """فحص امتثال ZATCA بعيّنة من فواتير الشركة — خطوة إلزامية قبل الإنتاج.

    الواجهة: POST /compliance/invoices بشهادة الامتثال.
    https://sandbox.zatca.gov.sa/IntegrationSandbox/preInvoice-api
    """
    settings_obj = get_settings(company)
    if settings_obj.authority != IntegrationSettings.Authority.ZATCA:
        raise ValueError("فحص الامتثال خاص بالربط السعودي (ZATCA).")
    if settings_obj.environment == IntegrationSettings.Environment.PRODUCTION:
        raise ValueError("فحص الامتثال يُجرى في بيئة الاختبار فقط — لا تُرسل عيّنات من بيئة الإنتاج.")
    if not (settings_obj.certificate and settings_obj.client_secret and settings_obj.private_key):
        raise IntegrationUnavailable(
            "فحص الامتثال يحتاج شهادة الامتثال (CSID) وسرّها والمفتاح الخاص — سجّل الشهادة أولًا."
        )
    if invoice is None:
        invoice = _compliance_sample_invoice(company)
    if invoice is None:
        raise ValueError("لا توجد فاتورة معتمدة أو مرحّلة تصلح عيّنة — أنشئ فاتورة تجريبية أولًا.")
    record = ensure_record(invoice, authority=IntegrationSettings.Authority.ZATCA)
    payload = build_zatca_payload(invoice, record)
    signed_xml, invoice_hash = _sign_zatca_document(settings_obj, payload, record)
    result = ZatcaClient(settings_obj).compliance_check(
        signed_xml,
        invoice_hash=invoice_hash,
        invoice_uuid=record.uuid,
    )
    if result["passed"]:
        status_value = (
            IntegrationSettings.ComplianceCheckStatus.WARNINGS
            if result["warnings"]
            else IntegrationSettings.ComplianceCheckStatus.PASSED
        )
    else:
        status_value = IntegrationSettings.ComplianceCheckStatus.FAILED
    settings_obj.compliance_check_status = status_value
    settings_obj.compliance_checked_at = timezone.now()
    # الرسائل فقط: لا شهادة ولا سر ولا مستند كامل في التفصيل المخزَّن.
    settings_obj.compliance_check_detail = {
        "status": result["status"],
        "errors": result["errors"][:20],
        "warnings": result["warnings"][:20],
        "invoice": invoice.number,
    }
    settings_obj.save(
        update_fields=[
            "compliance_check_status",
            "compliance_checked_at",
            "compliance_check_detail",
            "updated_at",
        ]
    )
    return settings_obj, result


# ---------------------------------------------------------------------------
# الزكاة السعودية
# ---------------------------------------------------------------------------

# المادة 15/1: نسبة الزكاة اثنان ونصف في المئة للسنة الهجرية.
# المادة 15/2: إذا اختلف العام الزكوي عن السنة الهجرية:
#   النسبة = (2.5 ÷ أيام السنة الهجرية) × أيام السنة المالية.
ZAKAT_RATE_PERCENT = Decimal("2.5")
HIJRI_YEAR_DAYS = Decimal("354")
# النسبة المخزَّنة للعرض فقط، بست خانات عشرية ليراها المحاسب ويتحقق منها.
ZAKAT_RATE_PLACES = Decimal("0.000001")


class ZakatMappingMissing(ValueError):
    """خريطة الحسابات الزكوية غير مضبوطة أو غير مؤكَّدة لهذه الشركة.

    المكوّنات الصفرية بصمت أسوأ من رسالة: شركة بدليل حسابات مخصص كانت
    تحصل على وعاء صفر بلا أي تحذير (راجع reports/services.py:3221 — نفس
    المبدأ: لا تصنيف بالكود لأن الترقيم يختلف من شركة لأخرى).
    """

    def __init__(self, missing_roles):
        self.missing_roles = list(missing_roles)
        names = "، ".join(self.missing_roles) if self.missing_roles else "كل الأدوار"
        super().__init__(
            "خريطة الحسابات الزكوية غير مضبوطة لهذه الشركة — لا يوجد حساب مربوط بـ: "
            f"{names}. اضبط الخريطة من شاشة الزكاة (أو أكّدها لو الشركة لا تملك هذه البنود) ثم أعد المحاولة."
        )


def zakat_period_days(period_start, period_end) -> int:
    """أيام الفترة شاملة الطرفين: 1 يناير ← 31 ديسمبر = 365 يومًا."""
    return (period_end - period_start).days + 1


def zakat_rate_for_days(days) -> Decimal:
    """النسبة المعروضة (المادة 15/2) — للعرض فقط، لا يدخل تقريبها في المبلغ."""
    return (ZAKAT_RATE_PERCENT * Decimal(days) / HIJRI_YEAR_DAYS).quantize(ZAKAT_RATE_PLACES, rounding=ROUND_HALF_UP)


def zakat_amount_for_base(base, days) -> Decimal:
    """الزكاة من الكسر مباشرة: الوعاء × 2.5 × أيام ÷ (354 × 100).

    تقريب واحد في الآخر: ضرب الوعاء في نسبة معروضة مقرَّبة إلى ست خانات
    كان يُنتج فرقًا يعترض عليه العميل على وعاء كبير.
    """
    amount = Decimal(base) * ZAKAT_RATE_PERCENT * Decimal(days) / (HIJRI_YEAR_DAYS * Decimal("100"))
    return _money(amount)


def zakat_roles_by_account(company) -> dict:
    """خريطة {account_id: role} للشركة."""
    from .models import ZakatAccountRole

    return dict(ZakatAccountRole.objects.filter(company=company).values_list("account_id", "role"))


def zakat_mapping_confirmed(company) -> bool:
    from .models import ZakatCompanySettings

    settings_row = ZakatCompanySettings.objects.filter(company=company).first()
    return bool(settings_row and settings_row.mapping_confirmed_at)


def confirm_zakat_mapping(company, user=None):
    """تأكيد الخريطة (ولو بلا حسابات مربوطة) — مخرج شركة لا تملك بنودًا محسومة."""
    from django.utils import timezone as _tz

    from .models import ZakatCompanySettings

    settings_row, _created = ZakatCompanySettings.objects.get_or_create(company=company)
    settings_row.mapping_confirmed_at = _tz.now()
    settings_row.mapping_confirmed_by = user
    settings_row.save(update_fields=["mapping_confirmed_at", "mapping_confirmed_by"])
    return settings_row


# الأدوار التي تُسمّى في رسالة النقص حين لا تكون الخريطة مضبوطة.
ZAKAT_ROLE_LABELS = {
    "fixed_asset": "أصول ثابتة تُحسم",
    "deducted_investment": "استثمارات تُحسم",
    "long_term_liability": "التزامات غير متداولة",
    "provision": "مخصصات",
}


def _default_chart_codes():
    from accounting.services import DEFAULT_CHART

    return {code for code, _name, _kind in DEFAULT_CHART}


def seed_zakat_roles(company) -> int:
    """بذر أدوار الزكاة لشركة على **دليل بلدها الافتراضي وحده**.

    البذر لا يخمّن: يشترط أن تكون أكواد دليل الشركة مطابقة تمامًا لأكواد
    دليل البلد الذي بُذرت به (`chart_for_seed`) — فشركة سعودية تُبذر بدليل
    الحزمة السعودية لا بدليل مصر/الافتراضي — وأن يطابق اسم الحساب ونوعه ما
    في الدليل. أي اختلاف
    (دليل مخصص أو كود أُعيد استخدامه لطبيعة أخرى) يوقف البذر كله، فتبقى
    الشركة «غير مضبوطة» وتأخذ رسالة صريحة بدل خريطة مغلوطة تعدّي بصمت.
    """
    from accounting.models import ChartOfAccount
    from countries.services import chart_for_seed

    from .models import ZakatAccountRole

    from .models import ZakatCompanySettings

    expected = {code: (name, kind) for code, name, kind in chart_for_seed(company.country)}
    accounts = list(ChartOfAccount.objects.filter(company=company))
    if not accounts:
        return 0

    def _mark_checked():
        """تسجيل أن الخريطة فُحصت ولم تُبذر — فلا تُعاد المحاولة كل طلب."""
        ZakatCompanySettings.objects.get_or_create(company=company)

    if {account.code for account in accounts} != set(expected):
        _mark_checked()
        return 0
    for account in accounts:
        name, kind = expected[account.code]
        if account.name_ar != name or account.kind != kind:
            _mark_checked()
            return 0
    if ZakatAccountRole.objects.filter(company=company).exists():
        return 0
    # 1400/1410 فقط: صافي الأصول الثابتة (المادة 49).
    # 2300 (محجوز ضمان مقاولي الباطن) و2320 (تأمين أصحاب العربيات) **لا
    # يُربطان**: التزامان تشغيليان متداولان، والمادة 29/2 لا تسمح بإضافتهما.
    role_by_code = {
        "1400": ZakatAccountRole.Role.FIXED_ASSET,
        "1410": ZakatAccountRole.Role.FIXED_ASSET,
    }
    by_code = {account.code: account for account in accounts}
    created = ZakatAccountRole.objects.bulk_create(
        [
            ZakatAccountRole(company=company, account=by_code[code], role=role)
            for code, role in role_by_code.items()
            if code in by_code
        ],
        ignore_conflicts=True,
    )
    confirm_zakat_mapping(company)
    return len(created)


def compute_zakat(obj: ZakatReturn) -> ZakatReturn:
    """يحسب الوعاء والمستحق من المكوّنات المخزَّنة.

    النسبة تُثبَّت لحظة الإنشاء (`rate_days`) ولا تُقرأ من التواريخ بعدها:
    تعديل تاريخي الفترة على إقرار قائم لا يغيّر مبلغه. المكوّنات تبقى
    حيّة: تعديل أي مكوّن يعيد حساب الوعاء والمبلغ بنفس الأيام المثبَّتة.
    """
    if not obj.rate_days:
        obj.rate_days = zakat_period_days(obj.period_start, obj.period_end)
    obj.rate = zakat_rate_for_days(obj.rate_days)

    equity = Decimal(obj.equity)
    long_term_liabilities = Decimal(obj.long_term_liabilities)
    provisions = Decimal(obj.provisions)
    fixed_assets = Decimal(obj.fixed_assets)
    long_term_investments = Decimal(obj.long_term_investments)
    adjustments = Decimal(obj.adjustments)
    book_profit = Decimal(obj.book_profit)

    # المادة 23/3: المعدّل = الدفتري + الفرق بين المعدّل والدفتري، ويُجمع
    # من سطور التعديل نفسها لا من رقم مكتوب بلا تفسير.
    adjustment_lines = obj.adjustment_lines.all() if obj.pk else []
    adjusted_profit = book_profit + sum((Decimal(line.amount) for line in adjustment_lines), Decimal("0"))
    obj.adjusted_profit = _money(adjusted_profit)

    raw_base = equity + long_term_liabilities + provisions - fixed_assets - long_term_investments + adjustments
    obj.raw_base = _money(raw_base)

    # المادة 27: الحد الأدنى للوعاء. يُنتقل إليه فقط إذا نقص الوعاء عن
    # صافي الربح المعدّل، ويكون الأقل بين:
    #   (الأصول غير المحسومة + الفرق بين المعدّل والدفتري) أو (الربح المعدّل).
    base = raw_base
    obj.minimum_applied = False
    if adjusted_profit > 0 and base < adjusted_profit:
        non_deducted_assets = Decimal(obj.total_assets) - (fixed_assets + long_term_investments)
        candidate = non_deducted_assets + (adjusted_profit - book_profit)
        base = min(candidate, adjusted_profit)
        obj.minimum_applied = True

    obj.base = _money(max(base, Decimal("0")))
    obj.amount = zakat_amount_for_base(obj.base, obj.rate_days)
    return obj


def zakat_book_profit(company, period_start, period_end) -> Decimal:
    """صافي ربح الفترة الدفتري: إيرادات − مصروفات، بلا قيود الإقفال.

    قيد الإقفال يصفّر الإيرادات والمصروفات، فاحتسابه كان يُرجع صفرًا لكل
    سنة مقفلة.
    """
    from accounting.models import ChartOfAccount
    from accounting.services import effective_journal_lines
    from django.db.models import Sum

    rows = (
        effective_journal_lines(company)
        .filter(entry__entry_date__gte=period_start, entry__entry_date__lte=period_end)
        .exclude(entry__source_type="closing")
        .filter(account__kind__in=[ChartOfAccount.Kind.REVENUE, ChartOfAccount.Kind.EXPENSE])
        .values("account__kind")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    )
    profit = Decimal("0")
    for row in rows:
        debit = Decimal(row["debit"] or 0)
        credit = Decimal(row["credit"] or 0)
        if row["account__kind"] == ChartOfAccount.Kind.REVENUE:
            profit += credit - debit
        else:
            profit -= debit - credit
    return _money(profit)


def zakat_components_from_books(company, as_of, period_start=None):
    """مكوّنات الوعاء من الدفاتر حتى تاريخ — نقطة بداية قابلة للتعديل.

    التصنيف من خريطة الحسابات الزكوية للشركة (`ZakatAccountRole`)، لا من
    أكواد مثبتة: دليل حسابات مختلف كان يُرجع مكوّنات صفرية بصمت.
    """
    from accounting.models import ChartOfAccount
    from accounting.services import effective_journal_lines
    from django.db.models import Sum

    from .models import ZakatCompanySettings

    # أول استخدام لبذر تلقائي: شركة على الدليل الافتراضي تُبذر لها الأدوار
    # وتُؤكَّد خريطتها بلا خطوة يدوية؛ شركة بدليل مخصص تُسجَّل «مفدوحة»
    # وتأخذ رسالة صريحة بدل مكوّنات صفرية.
    if not ZakatCompanySettings.objects.filter(company=company).exists():
        seed_zakat_roles(company)

    roles = zakat_roles_by_account(company)
    if not zakat_mapping_confirmed(company):
        missing = [label for role, label in ZAKAT_ROLE_LABELS.items() if role not in set(roles.values())]
        raise ZakatMappingMissing(missing)

    rows = (
        effective_journal_lines(company)
        .filter(entry__entry_date__lte=as_of)
        .values("account_id", "account__kind")
        .annotate(debit=Sum("debit"), credit=Sum("credit"))
    )
    equity = provisions = fixed = lt_inv = lt_liab = total_assets = Decimal("0")
    current_assets = current_liabilities = Decimal("0")
    # ربح السنة غير المقفلة: إيرادات − مصروفات حتى التاريخ. لا يجلس في
    # حقوق الملكية إلا بعد الإقفال، فكان الوعاء الزكوي يتجاهل ربح السنة
    # الجارية كلها. في سنة مقفلة تصفَّر الإيرادات والمصروفات بقيد الإقفال
    # فيبقى الناتج صفرًا ولا يُحتسب الربح مرتين.
    unclosed_profit = Decimal("0")
    for row in rows:
        debit = Decimal(row["debit"] or 0)
        credit = Decimal(row["credit"] or 0)
        kind = row["account__kind"]
        role = roles.get(row["account_id"])
        if kind == ChartOfAccount.Kind.REVENUE:
            unclosed_profit += credit - debit
        elif kind == ChartOfAccount.Kind.EXPENSE:
            unclosed_profit -= debit - credit
        if kind == ChartOfAccount.Kind.ASSET:
            total_assets += debit - credit
            if role not in ("fixed_asset", "deducted_investment"):
                current_assets += debit - credit
        if kind == ChartOfAccount.Kind.LIABILITY and role not in ("long_term_liability", "provision"):
            current_liabilities += credit - debit
        if kind == ChartOfAccount.Kind.EQUITY:
            equity += credit - debit
        if role == "fixed_asset":
            fixed += debit - credit
        elif role == "deducted_investment":
            lt_inv += debit - credit
        elif role == "provision":
            provisions += credit - debit
        elif role == "long_term_liability":
            lt_liab += credit - debit

    if period_start is None:
        from core.models import FiscalYear

        fiscal_year = (
            FiscalYear.objects.filter(company=company, start_date__lte=as_of, end_date__gte=as_of)
            .order_by("-start_date")
            .first()
        )
        period_start = fiscal_year.start_date if fiscal_year is not None else None
    book_profit = zakat_book_profit(company, period_start, as_of) if period_start else unclosed_profit

    return {
        "equity": _money(equity + unclosed_profit),
        # المادة 29/2/ب: تُعرض ولا تُضاف (انظر تعليق الحقل في النموذج).
        "current_liability_excess": _money(max(current_liabilities - current_assets, Decimal("0"))),
        "unclosed_profit": _money(unclosed_profit),
        "long_term_liabilities": _money(lt_liab),
        "provisions": _money(provisions),
        "fixed_assets": _money(fixed),
        "long_term_investments": _money(lt_inv),
        "total_assets": _money(total_assets),
        "book_profit": _money(book_profit),
    }


@transaction.atomic
def approve_zakat(obj: ZakatReturn, user=None):
    # BUG-039: قفل صف الإقرار وإعادة قراءته — اعتمادان متزامنان
    # لا ينشئان قيدي استحقاق.
    obj = ZakatReturn.objects.select_for_update().select_related("company").get(pk=obj.pk)
    # بند الزكاة من جدول بنود البلد الواحد (core/country_features):
    # السعودية والخليج فقط. CountryFeatureError وراثة ValueError فيصل 400.
    assert_feature_available(obj.company.country, "zakat")
    if obj.status != ZakatReturn.Status.DRAFT:
        raise ValueError("الإقرار ليس مسودة.")
    # الإقرار يُقدَّم بعد انتهاء الفترة: اعتماد فترة جارية/مستقبلية كان
    # يرحّل استحقاقًا بتاريخ مستقبلي ويسمح بسداد زكاة لم تستحق بعد.
    if obj.period_end >= clock_today():
        raise ValueError(f"لا يُعتمد إقرار عن فترة لم تنته بعد (تنتهي في {obj.period_end}).")
    # إقرار معتمد/مسدد آخر بنفس الفترة (أو متداخل معها) يعني استحقاقًا
    # مزدوجًا على 2220: اعتمادان لفترة واحدة يضاعف الالتزام الذي لم يُدفع
    # بعد. الفترة تُعتمد مرة واحدة؛ صحّح الإقرار القائم أو ألغِه أولًا.
    overlap = (
        ZakatReturn.objects.filter(
            company=obj.company,
            status__in=(ZakatReturn.Status.APPROVED, ZakatReturn.Status.PAID),
            period_start__lte=obj.period_end,
            period_end__gte=obj.period_start,
        )
        .exclude(pk=obj.pk)
        .order_by("period_start")
        .first()
    )
    if overlap is not None:
        raise ValueError(
            f"يوجد إقرار زكاة معتمد/مسدد لفترة متداخلة "
            f"({overlap.period_start} — {overlap.period_end}) — الفترة الواحدة تُعتمد مرة واحدة."
        )
    assert_not_self_approval(obj.company_id, obj.created_by_id, user)
    # الاعتماد يعتمد **المخزَّن**: النسبة والمبلغ ثُبِّتا عند الإنشاء،
    # وإعادة الحساب هنا كانت تُعيد تسعير إقرار قائم لو تغيّر مكوّن أو
    # تاريخ. الاستثناء الوحيد إقرار قديم بلا أيام مثبَّتة (قبل الهجرة).
    if not obj.rate_days:
        compute_zakat(obj)
    # وعاء صفري أو سالب: الإقرار يُعتمد **بمبلغ صفر** بلا قيد استحقاق
    # (المادة 27/3: لا وعاء يُحاسب عليه)، ولا يُسدَّد. الرفض كان يترك
    # الإقرار مسودة للأبد، فلا توجد في السجل حالة «مستحق صفر» أصلًا.
    if obj.amount > 0:
        from accounting.services import get_or_create_account, post_journal, zakat_payable_account

        obj.journal_entry = post_journal(
            company=obj.company,
            entry_date=obj.period_end,
            description=f"استحقاق زكاة عن الفترة {obj.period_start} إلى {obj.period_end}",
            lines=[
                {"account": get_or_create_account(obj.company, "6220"), "debit": obj.amount, "credit": Decimal("0")},
                {"account": zakat_payable_account(obj.company), "debit": Decimal("0"), "credit": obj.amount},
            ],
            source_type="zakat_return",
            source_id=str(obj.pk),
            created_by=user,
        )
    obj.status = ZakatReturn.Status.APPROVED
    obj.save()
    return obj


def zakat_paid_total(obj: ZakatReturn) -> Decimal:
    """إجمالي ما سُدّد من الإقرار — حركات سداده الفعّالة على الخزينة.

    حالة القيد POSTED وحدها: سداد عُكس قيده لم يبقَ مسدَّدًا (EFFECTIVE_
    STATUSES تضم REVERSED لأنها لمجاميع الأستاذ، لا لحالة السداد).
    """
    from accounting.models import JournalEntry
    from treasury.models import TreasuryTransaction

    total = Decimal("0")
    for txn in TreasuryTransaction.objects.filter(
        company=obj.company,
        journal_entry__source_type="zakat_payment",
        journal_entry__source_id=str(obj.pk),
        journal_entry__status=JournalEntry.Status.POSTED,
    ):
        total += txn.amount if txn.kind == TreasuryTransaction.Kind.PAYMENT else -txn.amount
    return _money(total)


@transaction.atomic
def cancel_zakat_payment(obj, treasury_transaction, *, reason, user=None):
    """إلغاء دفعة سداد زكاة: عكس حركتها وقيدها وإرجاع المتبقي على الإقرار.

    مسار التصحيح الوحيد لدفعة سداد أُدخلت بالخطأ أو بمبلغ خاطئ: حركة
    الخزينة لا تُعكس من شاشة الخزينة (حركة مستند)، وعكس قيدها من اليومية
    يفصل الدفتر عن الإقرار. هنا يُعكس الاثنان معًا، ثم تُشتق حالة الإقرار
    ومسدَّده من الدفعات الحيّة.
    """
    from accounting.models import JournalEntry
    from audit.services import log_action
    from treasury.models import TreasuryTransaction
    from treasury.services import reverse_treasury_transaction

    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("إلغاء الدفعة يحتاج سببًا مكتوبًا يُسجَّل في سجل التدقيق.")
    obj = ZakatReturn.objects.select_for_update().get(pk=obj.pk)
    txn = TreasuryTransaction.objects.select_related("journal_entry").get(pk=treasury_transaction.pk)
    if txn.company_id != obj.company_id:
        raise ValueError("حركة الخزينة لا تتبع نفس الشركة.")
    entry = txn.journal_entry
    if entry is None or entry.source_type != "zakat_payment" or str(entry.source_id) != str(obj.pk):
        raise ValueError("هذه الحركة ليست دفعة سداد على هذا الإقرار.")
    if entry.status != JournalEntry.Status.POSTED:
        raise ValueError("هذه الدفعة ملغاة بالفعل.")
    reverse_treasury_transaction(txn, created_by=user, from_document=True)
    paid = zakat_paid_total(obj)
    obj.payment_entry = zakat_latest_payment_entry(obj)
    obj.status = ZakatReturn.Status.PAID if paid >= obj.amount else ZakatReturn.Status.APPROVED
    obj.save(update_fields=["payment_entry", "status"])
    log_action(
        user=user,
        company=obj.company,
        action="reverse",
        resource_type="zakat_return",
        object_id=obj.pk,
        label=str(obj.period_end),
        details={
            "event": "zakat_payment_cancelled",
            "treasury_transaction": txn.pk,
            "amount": str(txn.amount),
            "reason": reason,
            "paid_total": str(paid),
            "status": obj.status,
        },
    )
    return obj


def zakat_latest_payment_entry(obj: ZakatReturn):
    """قيد آخر دفعة سداد **حيّة** على الإقرار، أو None.

    ليس كل قيد موسوم `zakat_payment` دفعةً: قيد العكس يرث وسم الأصل ورقمه
    (`reverse_journal` ينسخ المصدر)، فاشتراط وجود حركة خزينة هو ما يفصل
    قيد الدفعة عن قيد عكسها. والأحدث هو المرجع لأن `payment_entry` حقل
    واحد يحمل آخر دفعة، والحالة نفسها تُشتق من المجموع لا من هذا الحقل.
    """
    from accounting.models import JournalEntry

    return (
        JournalEntry.objects.filter(
            company=obj.company,
            source_type="zakat_payment",
            source_id=str(obj.pk),
            status=JournalEntry.Status.POSTED,
            treasury_transaction__isnull=False,
        )
        .order_by("-pk")
        .first()
    )


@transaction.atomic
def pay_zakat(
    obj: ZakatReturn,
    treasury_account,
    user=None,
    confirm_negative_treasury=None,
    payment_date=None,
    amount=None,
):
    """سداد الزكاة من حساب خزينة/بنك — يمرّ على post_treasury_transaction.

    القيد والرصيد لم يكونا يمرّان على الخزينة: كان قيدًا يدويًا وخصمًا
    مباشرًا للرصيد، فيتخطى رفض الحساب الموقوف، وتأكيد الصرف أكبر من
    الرصيد، وبوابة الاعتماد المالي، وتحديث الرصيد تحت قفل الحساب.
    الحسابات كما هي: مدين 2220 (زكاة مستحقة) / دائن حساب الخزينة، ووسم
    القيد يبقى zakat_payment. مبلغ الزكاة ونسبته لا يمسّهما هذا المسار.
    """
    # BUG-039: قفل صف الإقرار — سدادان متزامنان لا يخصمان الخزينة مرتين.
    obj = ZakatReturn.objects.select_for_update().select_related("company").get(pk=obj.pk)
    if obj.status != ZakatReturn.Status.APPROVED:
        raise ValueError("اعتمد الإقرار قبل السداد.")
    if obj.amount <= 0:
        raise ValueError("الإقرار معتمد بمبلغ صفر — لا يوجد مستحق للسداد.")
    if treasury_account.company_id != obj.company_id:
        raise ValueError("حساب الخزينة لا يتبع نفس الشركة.")
    # السداد بتاريخه الفعلي (لا تاريخ اليوم دائمًا): سداد زكاة أقيم في
    # 31/12 وسُدّد في 5/1 يخص يناير لا ديسمبر.
    from core.clock import today as clock_today

    if payment_date in (None, ""):
        payment_date = clock_today()
    elif isinstance(payment_date, str):
        import datetime as _dt

        payment_date = _dt.date.fromisoformat(payment_date)
    if payment_date > clock_today():
        raise ValueError(f"تاريخ السداد ({payment_date}) مستقبلي — لا يُسدَّد مبلغ لم يُدفع بعد.")
    # الزكاة تستحق بانتهاء الفترة: سداد مؤرَّخ قبل نهايتها يجعل 2220
    # مدينًا قبل وجود الالتزام (رصيد سالب في حساب التزام) ويخرج نقدية عن
    # زكاة لم تُحتسب بعد.
    if payment_date < obj.period_end:
        raise ValueError(
            f"تاريخ السداد ({payment_date}) قبل نهاية فترة الإقرار ({obj.period_end}) — "
            "الزكاة تستحق بانتهاء الفترة، لا قبلها."
        )
    outstanding = _money(obj.amount - zakat_paid_total(obj))
    if outstanding <= 0:
        raise ValueError("الإقرار مسدد بالكامل.")
    # السداد الجزئي: يُسدَّد بعض المستحق ويبقى الباقي على الإقرار حتى يُكمَّل.
    pay_amount = _money(amount) if amount not in (None, "") else outstanding
    if pay_amount <= 0:
        raise ValueError("مبلغ السداد يجب أن يكون أكبر من صفر.")
    if pay_amount > outstanding:
        raise ValueError(f"مبلغ السداد {pay_amount} أكبر من المتبقي على الإقرار ({outstanding}).")
    if obj.amount > 0:
        from accounting.services import zakat_payable_account
        from treasury.models import TreasuryTransaction
        from treasury.services import post_treasury_transaction

        txn = post_treasury_transaction(
            company=obj.company,
            treasury_account=treasury_account,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=pay_amount,
            transaction_date=payment_date,
            description=f"سداد زكاة عن الفترة {obj.period_start} إلى {obj.period_end}",
            counterpart_account=zakat_payable_account(obj.company),
            created_by=user,
            confirm_negative_treasury=confirm_negative_treasury,
            branch=treasury_account.branch,
            journal_source_type="zakat_payment",
            journal_source_id=str(obj.pk),
        )
        obj.payment_entry = txn.journal_entry
    # PAID عند اكتمال السداد فقط؛ الجزئي يبقى APPROVED بباقيه ليُكمَّل.
    if _money(zakat_paid_total(obj)) >= _money(obj.amount):
        obj.status = ZakatReturn.Status.PAID
    obj.save()
    return obj


# ---------------------------------------------------------------------------
# بصمة الحضور: استيراد، معاينة، مطابقة، تجميع دخول/خروج
# ---------------------------------------------------------------------------

# تسامح دقائق بين ساعة الجهاز وساعة الخادم قبل رفض البصمة كتاريخ مستقبلي.
PUNCH_FUTURE_TOLERANCE_MINUTES = 5

_TYPE_ALIASES = {
    "in": RawPunch.PunchType.IN,
    "checkin": RawPunch.PunchType.IN,
    "دخول": RawPunch.PunchType.IN,
    "حضور": RawPunch.PunchType.IN,
    "out": RawPunch.PunchType.OUT,
    "checkout": RawPunch.PunchType.OUT,
    "خروج": RawPunch.PunchType.OUT,
    "انصراف": RawPunch.PunchType.OUT,
}


def parse_punch_rows(*, rows=None, csv_text="", xlsx_base64=""):
    """تحويل مدخلات الاستيراد (صفوف/CSV/Excel) لقائمة صفوف موحدة."""
    if rows:
        return [dict(r) for r in rows]
    if csv_text:
        reader = csv.DictReader(io.StringIO(csv_text))
        return [dict(r) for r in reader]
    if xlsx_base64:
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(base64.b64decode(xlsx_base64)), read_only=True, data_only=True)
        ws = wb.active
        values = list(ws.iter_rows(values_only=True))
        if not values:
            return []
        headers = [str(h).strip() if h is not None else "" for h in values[0]]
        return [dict(zip(headers, row)) for row in values[1:] if any(v is not None for v in row)]
    return []


def _row_value(row, *names):
    lowered = {str(k).strip().lower(): v for k, v in row.items()}
    for name in names:
        if name.lower() in lowered and lowered[name.lower()] not in (None, ""):
            return lowered[name.lower()]
    return None


def _parse_punch_row(company, row, index, branch=None):
    from hr.models import Employee

    device_code = _row_value(row, "device_code", "code", "employee_code", "كود الجهاز", "الكود")
    raw_time = _row_value(row, "punched_at", "timestamp", "datetime", "time", "الوقت", "التاريخ والوقت")
    raw_type = _row_value(row, "punch_type", "type", "النوع") or ""
    errors = []
    if device_code in (None, ""):
        errors.append("كود الجهاز مفقود")
    punched_at = None
    if isinstance(raw_time, datetime):
        punched_at = raw_time
    elif raw_time:
        try:
            punched_at = datetime.fromisoformat(str(raw_time).replace("Z", "+00:00"))
        except ValueError:
            errors.append(f"وقت غير صالح: {raw_time}")
    else:
        errors.append("الوقت مفقود")
    if punched_at is not None and timezone.is_naive(punched_at):
        punched_at = timezone.make_aware(punched_at)
    if punched_at is not None and punched_at > timezone.now() + timedelta(minutes=PUNCH_FUTURE_TOLERANCE_MINUTES):
        # بصمة بتاريخ مستقبلي (ساعة جهاز مضبوطة غلط) كانت تُنشئ حضورًا
        # بتاريخ مستقبلي يدخل التقارير والمرتبات.
        errors.append(f"وقت البصمة مستقبلي: {punched_at:%Y-%m-%d %H:%M}")
    punch_type = _TYPE_ALIASES.get(str(raw_type).strip().lower(), RawPunch.PunchType.UNKNOWN)
    employee = None
    if device_code not in (None, ""):
        # المطابقة داخل نطاق الفرع: كود الجهاز قد يتكرر بين فرعين،
        # ومحاسب فرع لا يجمّع حضور موظفي فرع آخر بكود أرسله في ملفه.
        candidates = Employee.objects.filter(company=company, device_code=str(device_code).strip())
        if branch is not None:
            candidates = candidates.filter(branch=branch)
        employee = candidates.first()
    return {
        "row": index,
        "device_code": str(device_code).strip() if device_code not in (None, "") else "",
        "punched_at": punched_at,
        "punch_type": punch_type,
        "employee": employee,
        "errors": errors,
    }


def preview_punches(company, raw_rows, branch=None):
    """معاينة البصمات: مطابقة الكود بالموظف داخل نطاق الفرع (branch)."""
    parsed = [_parse_punch_row(company, row, i + 1, branch=branch) for i, row in enumerate(raw_rows)]
    return {
        "total": len(parsed),
        "valid": sum(1 for p in parsed if not p["errors"]),
        "matched": sum(1 for p in parsed if p["employee"] is not None),
        "unmatched_codes": sorted({p["device_code"] for p in parsed if p["device_code"] and p["employee"] is None}),
        "errors": [{"row": p["row"], "errors": p["errors"]} for p in parsed if p["errors"]],
        "rows": [
            {
                "row": p["row"],
                "device_code": p["device_code"],
                "punched_at": p["punched_at"].isoformat() if p["punched_at"] else None,
                "punch_type": p["punch_type"],
                "employee_id": p["employee"].id if p["employee"] else None,
                "employee_name": p["employee"].full_name_ar if p["employee"] else None,
                "errors": p["errors"],
            }
            for p in parsed
        ],
        "_parsed": parsed,
    }


@transaction.atomic
def commit_punches(company, raw_rows, source=RawPunch.Source.IMPORT, user=None, branch=None):
    """حفظ البصمات الصالحة (غير المطابقة أيضًا) ثم تجميع الحضور.

    branch: نطاق الفرع — المطابقة والتجميع داخل الفرع وحده، والبصمة
    تُحفظ بفرع موظفها (أو بفرع الاستيراد إن لم تُطابَق)، فلا يمسّ
    تجميعُ فرعٍ حضورَ فرع آخر.
    """
    preview = preview_punches(company, raw_rows, branch=branch)
    created = duplicates = 0
    for p in preview["_parsed"]:
        if p["errors"]:
            continue
        # مفتاح التكرار كما هو في قيد قاعدة البيانات `uq_raw_punch_once`
        # (شركة، كود، وقت، نوع) — بلا فرع. نفس الكود/الوقت في فرعين يُحسب
        # بصمة واحدة فيُحجب بصمة الفرع الثاني؛ إصلاحه يحتاج هجرة على القيد
        # نفسه، فمتروك لقرار منفصل بدل كسر القيد.
        punch_branch = p["employee"].branch if p["employee"] is not None else branch
        _, was_created = RawPunch.objects.get_or_create(
            company=company,
            device_code=p["device_code"],
            punched_at=p["punched_at"],
            punch_type=p["punch_type"],
            defaults={"employee": p["employee"], "source": source, "branch": punch_branch},
        )
        created += int(was_created)
        duplicates += int(not was_created)
    pairing = pair_punches(company, user=user, branch=branch)
    result = {k: v for k, v in preview.items() if k != "_parsed"}
    result.update({"created": created, "duplicates": duplicates, "pairing": pairing})
    return result


def unmatched_punch_codes(queryset):
    return sorted(set(queryset.filter(employee__isnull=True).values_list("device_code", flat=True)))


@transaction.atomic
def pair_punches(company, user=None, branch=None):
    """تجميع بصمات كل موظف/يوم في سجل حضور مع تأخير وانصراف مبكر.

    branch: نطاق الفرع — التجميع يقرأ بصمات الفرع وحده ويكتب سجلات
    حضور موظفيه، فلا يُعاد حساب حضور فرع آخر عند استيراد فرع.
    """
    from hr.models import AttendanceRecord

    settings_obj = get_attendance_settings(company)
    scoped = RawPunch.objects.filter(company=company)
    if branch is not None:
        scoped = scoped.filter(branch=branch)
    punches = scoped.filter(employee__company=company)
    if branch is not None:
        punches = punches.filter(employee__branch=branch)
    punches = punches.select_related("employee").order_by("punched_at")
    groups = defaultdict(list)
    for punch in punches:
        groups[(punch.employee_id, timezone.localtime(punch.punched_at).date())].append(punch)
    updated = 0
    details = []
    for (employee_id, work_date), day_punches in sorted(groups.items()):
        ins = [p for p in day_punches if p.punch_type == RawPunch.PunchType.IN]
        outs = [p for p in day_punches if p.punch_type == RawPunch.PunchType.OUT]
        first_in = ins[0] if ins else day_punches[0]
        last_out = outs[-1] if outs else (day_punches[-1] if len(day_punches) > 1 else None)
        worked = Decimal("0")
        if last_out is not None and last_out.punched_at > first_in.punched_at:
            worked = Decimal(str((last_out.punched_at - first_in.punched_at).total_seconds() / 3600)).quantize(
                CENT, rounding=ROUND_HALF_UP
            )
        shift_start = timezone.make_aware(datetime.combine(work_date, settings_obj.shift_start))
        late = max(
            0,
            int((first_in.punched_at - shift_start).total_seconds() // 60) - settings_obj.grace_minutes,
        )
        early = 0
        if last_out is not None:
            shift_end = timezone.make_aware(datetime.combine(work_date, settings_obj.shift_end))
            early = max(
                0,
                int((shift_end - last_out.punched_at).total_seconds() // 60) - settings_obj.early_grace_minutes,
            )
        notes = "بصمة: " + f"دخول {timezone.localtime(first_in.punched_at):%H:%M}"
        if last_out is not None:
            notes += f" — خروج {timezone.localtime(last_out.punched_at):%H:%M}"
        if early:
            notes += f" — انصراف مبكر {early} دقيقة"
        record, _ = AttendanceRecord.objects.get_or_create(
            employee_id=employee_id, work_date=work_date, defaults={"status": AttendanceRecord.Status.PRESENT}
        )
        # قفل الصف حتى الحفظ: تعديل يدوي متزامن إما يُقرأ وسمه هنا، أو
        # ينتظر حتى ينتهي التجميع ثم يكتب بعده (اليد تغلب).
        record = AttendanceRecord.objects.select_for_update().get(pk=record.pk)
        # التصحيح اليدوي المحفوظ أولًا: سجل كتبه إنسان أو عدّله (من شاشة
        # الحضور أو الإدارة) لا يعيد التجميع كتابته مهما كانت حالته. كان
        # الوسم يُستنتج من نص الملاحظات فقط، فسجل أنشأته البصمة ثم صحّحه
        # إنسان (ملاحظاته تبقى «بصمة: …») كان يُطمس، وكذلك سجل مستورد
        # بلا مستخدم (بصمة جهاز) عُدّل يدويًا.
        if record.manual_override:
            continue
        # لا نطمس إجازة/عطلة يدوية؛ البصمة تحدّث الحضور فقط.
        if record.status in (AttendanceRecord.Status.LEAVE, AttendanceRecord.Status.HOLIDAY):
            continue
        # وسجل قديم (قبل وسم التصحيح اليدوي): السجل الذي كتبه إنسان وبلا
        # أثر بصمة سابق لا يُعاد إلى «حاضر» باستيراد لاحق. سجلات البصمة
        # تُوسم في ملاحظاتها بـ«بصمة:»، فأي سجل يدوي بلا وسمها يبقى.
        if record.entered_by_id is not None and not (record.notes or "").startswith("بصمة:"):
            continue
        record.status = AttendanceRecord.Status.PRESENT
        record.worked_hours = worked
        record.late_minutes = late
        record.notes = notes[:300]
        if user is not None:
            record.entered_by = user
        record.save()
        updated += 1
        details.append(
            {
                "employee_id": employee_id,
                "work_date": work_date.isoformat(),
                "worked_hours": str(worked),
                "late_minutes": late,
                "early_minutes": early,
            }
        )
    return {"attendance_days": updated, "details": details, "unmatched_codes": unmatched_punch_codes(scoped)}


# ---------------------------------------------------------------------------
# استقبال البصمات من أي جهاز: توكن لكل شركة
# ---------------------------------------------------------------------------


def hash_device_token(raw_token: str) -> str:
    """بصمة التوكن — التوكن نفسه لا يُخزَّن ولا يُسجَّل في أي مكان."""
    return hashlib.sha256((raw_token or "").encode("utf-8")).hexdigest()


def issue_device_token(company, *, label: str, branch=None, serial_number: str = ""):
    """إنشاء توكن جهاز: يعيد الكائن والنص الصريح مرة واحدة فقط."""
    import secrets

    raw = secrets.token_urlsafe(32)
    device = DeviceToken.objects.create(
        company=company,
        label=(label or "جهاز بصمة").strip()[:100],
        branch=branch,
        serial_number=(serial_number or "").strip()[:64],
        token_hash=hash_device_token(raw),
        prefix=raw[:8],
    )
    return device, raw


def resolve_device_token(raw_token: str):
    """التوكن ← جهاز مفعّل، أو None. لا يُقبل توكن ملغى أو مجهول."""
    if not raw_token:
        return None
    return (
        DeviceToken.objects.select_related("company", "branch")
        .filter(token_hash=hash_device_token(raw_token), active=True)
        .first()
    )


MAX_DEVICE_ROWS = 1000


def ingest_device_punches(device, rows, *, source=None):
    """حفظ بصمات جهاز: الشركة من التوكن وحده، والفرع نطاق اختياري للتوكن."""
    from .models import RawPunch as _RawPunch

    rows = list(rows or [])[:MAX_DEVICE_ROWS]
    result = commit_punches(device.company, rows, source=source or _RawPunch.Source.DEVICE, branch=device.branch)
    device.last_used_at = timezone.now()
    device.save(update_fields=["last_used_at"])
    return result


def match_raw_punch(punch, employee, user=None):
    """ربط بصمة غير مطابقة بموظف، ثم إعادة تجميع حضوره في يوم البصمة."""
    from hr.models import AttendanceRecord

    if employee.company_id != punch.company_id:
        raise ValueError("الموظف تابع لشركة أخرى — لا يمكن ربطه ببصمة هذه الشركة.")
    # البصمة تخص فرعًا: ربطها بموظف فرع آخر كان ينقل حضور موظف من فرع إلى
    # فرع آخر بكود غير مطابق — أي تجميع حضور فرع عند غيره.
    if punch.branch_id is not None and employee.branch_id != punch.branch_id:
        raise ValueError("الموظف تابع لفرع آخر غير فرع البصمة — راجع فرع البصمة أو اربطها بموظف الفرع نفسه.")
    punch.employee = employee
    punch.branch = employee.branch
    punch.save(update_fields=["employee", "branch"])
    pair_punches(punch.company, user=user, branch=employee.branch)
    return AttendanceRecord.objects.filter(employee=employee, work_date=local_date(punch.punched_at)).first()


def parse_iclock_attlog(text: str):
    """أسطر ZKTeco ATTLOG: PIN \t وقت \t حالة \t تحقق \t كود عمل.

    الحالة 0 دخول و1 خروج، وأي قيمة أخرى تُترك «غير محدد» بدل تخمينها.
    """
    rows = []
    for line in (text or "").splitlines():
        parts = [part.strip() for part in line.split("\t")]
        if len(parts) < 2 or not parts[0]:
            continue
        status = parts[2] if len(parts) > 2 else ""
        rows.append(
            {
                "device_code": parts[0],
                "punched_at": parts[1],
                "punch_type": {"0": "in", "1": "out"}.get(status, "unknown"),
            }
        )
    return rows
