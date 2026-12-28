from django.db import transaction
from rest_framework import serializers

from accounting.models import ChartOfAccount
from accounting.services import period_open_for
from core.clock import today as clock_today
from core.models import Branch
from core.permissions import company_from_request, write_branch_from_request
from core.serializers import CompanyScopedRelatedFieldsMixin
from hr.models import Employee
from treasury.models import TreasuryAccount

from .models import (
    InsuranceOpeningReceivable,
    Appointment,
    ClaimsProvision,
    InsuranceClaim,
    LabOrder,
    MedicalInvoiceAdjustment,
    MedicalInvoiceAdjustmentItem,
    MedicalPackage,
    Patient,
    PatientAdvance,
    PatientAdvanceAllocation,
    PatientPackage,
    PatientPackageConsumption,
    Prescription,
    PrescriptionLine,
    Visit,
    VisitInvoice,
    VisitInvoiceLine,
    VisitPayment,
    MedicalSettings,
)
from .scoping import scope_patients
from .services import (
    assert_adjustment_account,
    assert_branch_in_scope,
    assert_visit_branch_scope,
    assert_doctor_bookable,
    check_doctor_free,
    check_patient_free,
    ensure_visit_accepts_prescription,
)


def _write_branch(serializer):
    """نطاق فرع الكتابة لطلب المسلسل — None تعني كل الفروع أو بلا طلب."""
    request = serializer.context.get("request")
    if request is None:
        return None
    return write_branch_from_request(request)


def _refuse_field(field, exc):
    raise serializers.ValidationError({field: str(exc)}) from exc


class PatientSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # L-028: ملفات قد تكون لنفس المريض (رقم قومي متطابق، أو اسم وهاتف
    # متطابقان) — للعرض ليقرر المستخدم، لا لمنع الحفظ.
    duplicate_candidates = serializers.SerializerMethodField()

    def get_duplicate_candidates(self, obj):
        from django.db.models import Q

        others = Patient.objects.filter(company_id=obj.company_id).exclude(pk=obj.pk)
        conditions = Q()
        if (obj.national_id or "").strip():
            conditions |= Q(national_id=obj.national_id.strip())
        if (obj.phone or "").strip() and (obj.name or "").strip():
            conditions |= Q(phone=obj.phone.strip(), name__iexact=obj.name.strip())
        if not conditions:
            return []
        return [
            {"id": row.pk, "name": row.name, "phone": row.phone, "national_id": row.national_id}
            for row in others.filter(conditions).order_by("pk")[:5]
        ]

    class Meta:
        model = Patient
        fields = [
            "id",
            "company",
            "created_in_branch",
            "name",
            "phone",
            "age",
            "gender",
            "address",
            "date_of_birth",
            "national_id",
            "blood_type",
            "chronic_conditions",
            "allergies",
            "insurance_company",
            "insurance_policy_number",
            "insurance_coverage_pct",
            "emergency_contact_name",
            "emergency_contact_phone",
            "duplicate_candidates",
            "created_at",
        ]
        read_only_fields = ["company", "created_in_branch", "duplicate_candidates", "created_at"]

    def validate_insurance_coverage_pct(self, value):
        if value is None:
            return value
        if value < 0 or value > 100:
            raise serializers.ValidationError("نسبة تغطية التأمين يجب أن تكون بين 0 و 100.")
        return value

    def validate(self, attrs):
        """L-028: تحقق العمر/الميلاد وكشف ازدواج ملف المريض.

        ملفان لنفس المريض يعنيان قرارًا طبيًا على نصف التاريخ (حساسية في
        ملف وأخرى في الثاني)، فالسيريالايزر يعرض الملفات المشتبه بها في
        `duplicate_candidates` ليقرر المستخدم: يفتح الملف القائم أو يكمل
        ملفًا جديدًا (أخوة يتشاركون الهاتف، أو مريض أُعيد تسجيله). لا
        يُمنع الحفظ: منع صلب كان يرفض مرضى حقيقيين بهاتف أسرة مشترك.
        تاريخ الميلاد لا يكون مستقبلًا، والعمر المدخل لا يخالف تاريخه.
        """
        instance = self.instance
        birth = attrs.get("date_of_birth", getattr(instance, "date_of_birth", None))
        age = attrs.get("age", getattr(instance, "age", None))
        if birth is not None and birth > clock_today():
            raise serializers.ValidationError({"date_of_birth": "تاريخ الميلاد لا يكون في المستقبل."})
        if birth is not None and age is not None:
            today = clock_today()
            years = today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))
            if int(age) != years:
                raise serializers.ValidationError(
                    {"age": f"العمر المدخل ({age}) لا يوافق تاريخ الميلاد ({birth}) — العمر المحسوب {years}."}
                )
        return attrs


class AppointmentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    patient_name = serializers.CharField(source="patient.name", read_only=True)
    doctor_name = serializers.CharField(source="doctor.full_name_ar", read_only=True)

    class Meta:
        model = Appointment
        fields = [
            "id",
            "company",
            "patient",
            "patient_name",
            "doctor",
            "doctor_name",
            "department",
            "appointment_date",
            "duration_minutes",
            "status",
            "notes",
            "created_at",
        ]
        read_only_fields = ["company", "status", "created_at"]

    # موعد انتهى (تم/لم يحضر) أو أُلغي مستند تاريخي: لا يُنقل مريضه ولا
    # طبيبه ولا تاريخه — وإلا انتقل موعد منتهٍ إلى مريض آخر أو إلى يوم
    # آخر فصار سجل الزيارة والانتظار كذبًا. الملاحظات وحدها تُعدَّل.
    _LOCKED_WHEN_CLOSED = (
        Appointment.Status.COMPLETED,
        Appointment.Status.CANCELLED,
        Appointment.Status.NO_SHOW,
    )
    _LOCKED_FIELDS = ("patient", "doctor", "department", "appointment_date", "duration_minutes")

    def validate(self, attrs):
        if self.instance is not None and self.instance.status in self._LOCKED_WHEN_CLOSED:
            changed = [
                field
                for field in self._LOCKED_FIELDS
                if field in attrs and attrs[field] != getattr(self.instance, field)
            ]
            if changed:
                raise serializers.ValidationError(
                    "الموعد " + self.instance.get_status_display() + " — لا يُعدَّل مريضه أو طبيبه أو تاريخه بعد إغلاقه."
                )
        doctor = attrs.get("doctor") or getattr(self.instance, "doctor", None)
        start = attrs.get("appointment_date") or getattr(self.instance, "appointment_date", None)
        duration = attrs.get("duration_minutes") or getattr(self.instance, "duration_minutes", 30)
        company = getattr(self.instance, "company", None)
        if company is None and self.context.get("request") is not None:
            company = company_from_request(self.context["request"])
        # الموعد يقع في فرع طبيبه: لا حجز لطبيب فرع آخر ولا لعيادة فرع
        # آخر خارج نطاق المستخدم. ملف المريض نفسه للشركة كلها، والموعد
        # في فرع هو ما يجعل الملف ظاهرًا لهذا الفرع.
        scope = _write_branch(self)
        for record, label, field in (
            (doctor, "الطبيب", "doctor"),
            (attrs.get("department") or getattr(self.instance, "department", None), "العيادة", "department"),
        ):
            try:
                assert_branch_in_scope(record, scope, label)
            except ValueError as exc:
                _refuse_field(field, exc)
        if doctor:
            try:
                assert_doctor_bookable(doctor)
            except ValueError as exc:
                _refuse_field("doctor", exc)
        if doctor and start and company:
            try:
                check_doctor_free(
                    company=company,
                    doctor=doctor,
                    start=start,
                    duration_minutes=duration,
                    exclude_id=self.instance.pk if self.instance else None,
                )
            except ValueError as exc:
                raise serializers.ValidationError(str(exc)) from exc
        # M-079: حجز مزدوج لنفس المريض في نفس الفترة.
        patient = attrs.get("patient") or getattr(self.instance, "patient", None)
        if patient and start and company:
            try:
                check_patient_free(
                    company=company,
                    patient=patient,
                    start=start,
                    duration_minutes=duration,
                    exclude_id=self.instance.pk if self.instance else None,
                )
            except ValueError as exc:
                raise serializers.ValidationError(str(exc)) from exc
        # M-079: لا حجز جديد في يوم ماضٍ (ساعة سابقة من اليوم نفسه مسموحة:
        # تسجيل مريض حاضر متأخرًا واقع). التعديل مسموح لتصحيح موعد قائم.
        if self.instance is None and start is not None and start.date() < clock_today():
            raise serializers.ValidationError({"appointment_date": "لا يُحجز موعد في يوم ماضٍ."})
        return attrs


class VisitSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    patient_name = serializers.CharField(source="patient.name", read_only=True)
    doctor_name = serializers.CharField(source="doctor.full_name_ar", read_only=True)
    has_invoice = serializers.SerializerMethodField()

    class Meta:
        model = Visit
        fields = [
            "id",
            "company",
            "branch",
            "number",
            "patient",
            "patient_name",
            "appointment",
            "doctor",
            "doctor_name",
            "visit_date",
            "diagnosis_code",
            "diagnosis",
            "temperature",
            "pulse",
            "blood_pressure",
            "weight_kg",
            "notes",
            "status",
            "has_invoice",
            "created_at",
        ]
        read_only_fields = ["company", "number", "status", "created_at"]

    def get_has_invoice(self, obj):
        return hasattr(obj, "invoice")

    def validate(self, attrs):
        """الزيارة في فرع داخل نطاق المستخدم، وطبيبها من الفرع نفسه.

        لا زيارة فرع بطبيب فرع آخر، ولا زيارة في فرع خارج نطاق
        المستخدم. ملف المريض للشركة كلها (medical/scoping.py).
        """
        # M-079: طبيب مستقيل/موقوف لا تُنسب له زيارة جديدة.
        doctor = attrs.get("doctor") or getattr(self.instance, "doctor", None)
        if doctor is not None:
            try:
                assert_doctor_bookable(doctor)
            except ValueError as exc:
                _refuse_field("doctor", exc)
        # M-079: الزيارة خدمة وقعت — تاريخها لا يكون في المستقبل.
        visit_date = attrs.get("visit_date", getattr(self.instance, "visit_date", None))
        if visit_date is not None and visit_date > clock_today():
            raise serializers.ValidationError({"visit_date": "تاريخ الزيارة لا يكون في المستقبل — سجّلها يوم حدوثها."})
        # MED-M9: زيارة بتاريخ سنة مقفلة تُقبل ثم يستحيل صرف روشتتها أو
        # فوترتها (القيد في فترة مقفلة) — فتُرفض من أول خطوة برسالة واضحة.
        company = getattr(self.instance, "company", None) or company_from_request(self.context.get("request"))
        if visit_date is not None and company is not None and not period_open_for(company, visit_date):
            raise serializers.ValidationError(
                {"visit_date": "تاريخ الزيارة في فترة محاسبية مقفلة — سجّل الزيارة في فترة مفتوحة."}
            )
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        if branch is None:
            return attrs
        try:
            assert_visit_branch_scope(
                branch=branch,
                doctor=attrs.get("doctor") or getattr(self.instance, "doctor", None),
                scope=_write_branch(self),
            )
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return attrs


class PrescriptionLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)

    class Meta:
        model = PrescriptionLine
        fields = [
            "id",
            "prescription",
            "product",
            "product_name",
            "medicine_name",
            "dosage",
            "duration",
            "quantity",
            "unit_cost",
            "total_cost",
            "unit_sale_price",
            "dispensed",
            "external",
            "batch_layers_missing",
        ]
        extra_kwargs = {
            "prescription": {"required": False},
            "medicine_name": {"required": False},
        }
        read_only_fields = ["unit_cost", "total_cost", "dispensed"]

    def validate(self, attrs):
        product = attrs.get("product", getattr(self.instance, "product", None))
        external = attrs.get("external", getattr(self.instance, "external", False))
        if product is not None and external:
            raise serializers.ValidationError("الدواء الخارجي لا يرتبط بمنتج من المخزون — ألغِ «خارجي» أو احذف المنتج.")
        # L-030: كمية السطر موجبة — سطر بكمية صفر كان يُحفظ ويُفوتر «× 0»
        # بسعر صفر، ويوقف صرف الروشتة كلها لاحقًا برسالة عن سطر واحد.
        quantity = attrs.get("quantity", getattr(self.instance, "quantity", None))
        if quantity is not None and quantity <= 0:
            raise serializers.ValidationError({"quantity": "كمية الدواء يجب أن تكون أكبر من صفر."})
        # السطر يتبع روشتته: لا إضافة سطر لروشتة زيارة فرع آخر.
        prescription = attrs.get("prescription") or getattr(self.instance, "prescription", None)
        if prescription is not None:
            try:
                assert_branch_in_scope(prescription.visit, _write_branch(self), "الروشتة")
            except ValueError as exc:
                _refuse_field("prescription", exc)
        return attrs


class NestedPrescriptionLineSerializer(PrescriptionLineSerializer):
    """سطر داخل روشتة: id قابل للإرسال لتمييز السطر القائم عند التعديل."""

    id = serializers.IntegerField(required=False)

    class Meta(PrescriptionLineSerializer.Meta):
        pass


def _normalize_prescription_line(line):
    line.pop("prescription", None)
    product = line.get("product")
    if product is not None and not line.get("medicine_name"):
        line["medicine_name"] = product.name
    if product is None:
        line["external"] = True
    return line


class PrescriptionSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    lines = NestedPrescriptionLineSerializer(many=True, required=False)
    visit_number = serializers.CharField(source="visit.number", read_only=True)

    # قيد صرف الروشتة (prescription_dispense) بمصدره — يُقرأ من annotation.
    journal_entry = serializers.SerializerMethodField()
    journal_number = serializers.SerializerMethodField()

    class Meta:
        model = Prescription
        fields = [
            "id",
            "company",
            "visit",
            "visit_number",
            "status",
            "journal_entry",
            "journal_number",
            "notes",
            "lines",
            "created_at",
        ]
        read_only_fields = ["company", "status", "created_at"]

    def validate(self, attrs):
        """الروشتة تخص زيارة داخل نطاق فرع المستخدم."""
        visit = attrs.get("visit") or getattr(self.instance, "visit", None)
        try:
            assert_branch_in_scope(visit, _write_branch(self), "الزيارة")
        except ValueError as exc:
            _refuse_field("visit", exc)
        return attrs

    def _locked_visit(self, visit_id):
        visit = Visit.objects.select_for_update().get(pk=visit_id)
        try:
            ensure_visit_accepts_prescription(visit)
        except ValueError as exc:
            raise serializers.ValidationError({"visit": str(exc)}) from exc
        return visit

    @transaction.atomic
    def create(self, validated_data):
        lines = validated_data.pop("lines", [])
        # قفل الزيارة قبل الفحص: إلغاء/فوترة متزامنة لا تسبق الإنشاء.
        self._locked_visit(validated_data["visit"].pk)
        prescription = super().create(validated_data)
        for line in lines:
            line.pop("id", None)
            PrescriptionLine.objects.create(prescription=prescription, **_normalize_prescription_line(line))
        return prescription

    @transaction.atomic
    def update(self, instance, validated_data):
        """تعديل روشتة مسودة بسطورها المتداخلة (PUT/PATCH).

        بلا lines يبقى السطور كما هي (تعديل ملاحظات فقط). ومع lines
        فهي المجموعة الكاملة: سطر بـid قائم يُعدَّل، وبلا id يُضاف،
        وقائم غائب عن القائمة يُحذف. المصروفة مرفوضة، وكذلك زيارة
        ملغاة أو مفوترة (بعد عكس الفاتورة يُسمح).
        """
        lines = validated_data.pop("lines", None)
        visit = self._locked_visit(instance.visit_id)
        locked = Prescription.objects.select_for_update().get(pk=instance.pk)
        if locked.status != Prescription.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل روشتة ليست مسودة.")
        if "visit" in validated_data and validated_data["visit"].pk != visit.pk:
            raise serializers.ValidationError({"visit": "لا يمكن نقل الروشتة إلى زيارة أخرى."})
        validated_data.pop("visit", None)
        for attr, value in validated_data.items():
            setattr(locked, attr, value)
        locked.save()
        if lines is not None:
            existing = {line.pk: line for line in locked.lines.all()}
            seen = set()
            for data in lines:
                line_id = data.pop("id", None)
                data.pop("prescription", None)
                if line_id is None:
                    PrescriptionLine.objects.create(prescription=locked, **_normalize_prescription_line(data))
                    continue
                if line_id in seen:
                    raise serializers.ValidationError({"lines": "سطر مكرر في الروشتة."})
                seen.add(line_id)
                line = existing.get(line_id)
                if line is None:
                    raise serializers.ValidationError({"lines": "سطر لا يخص هذه الروشتة."})
                # الحقول الغائبة عن السطر تبقى كما هي؛ والحاضرة تُحدَّث.
                merged = {
                    "product": line.product,
                    "medicine_name": line.medicine_name,
                    "dosage": line.dosage,
                    "duration": line.duration,
                    "quantity": line.quantity,
                    "unit_sale_price": line.unit_sale_price,
                    "external": line.external,
                }
                merged.update(data)
                if "product" in data and "external" not in data:
                    merged["external"] = data["product"] is None
                if data.get("product") is not None and "medicine_name" not in data:
                    merged["medicine_name"] = data["product"].name
                merged = _normalize_prescription_line(merged)
                if merged["product"] is not None and merged["external"]:
                    raise serializers.ValidationError(
                        {"lines": "الدواء الخارجي لا يرتبط بمنتج من المخزون — ألغِ «خارجي» أو احذف المنتج."}
                    )
                for attr, value in merged.items():
                    setattr(line, attr, value)
                line.save()
            for line_id, line in existing.items():
                if line_id not in seen:
                    line.delete()
        return locked

    def get_journal_entry(self, obj):
        return getattr(obj, "dispense_journal_id", None)

    def get_journal_number(self, obj):
        return getattr(obj, "dispense_journal_number", None)


class LabOrderSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    visit_number = serializers.CharField(source="visit.number", read_only=True)

    class Meta:
        model = LabOrder
        fields = [
            "id",
            "company",
            "visit",
            "visit_number",
            "kind",
            "test_name",
            "price",
            "status",
            "result_text",
            "attachment_ref",
            "created_at",
        ]
        read_only_fields = ["company", "status", "created_at"]

    def validate_price(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError("السعر لا يمكن أن يكون سالبًا.")
        return value

    def validate(self, attrs):
        # طلب الفحص يخص زيارة داخل نطاق فرع المستخدم.
        visit = attrs.get("visit") or getattr(self.instance, "visit", None)
        try:
            assert_branch_in_scope(visit, _write_branch(self), "الزيارة")
        except ValueError as exc:
            _refuse_field("visit", exc)
        instance = self.instance
        if instance is None:
            visit = attrs.get("visit")
            if visit is not None and visit.status == Visit.Status.CANCELLED:
                raise serializers.ValidationError({"visit": "الزيارة ملغاة — لا طلبات فحص جديدة عليها."})
            if visit is not None and hasattr(visit, "invoice") and visit.invoice.status != VisitInvoice.Status.REVERSED:
                raise serializers.ValidationError({"visit": "الزيارة مفوترة بالفعل — لا طلبات فحص جديدة عليها."})
            return attrs
        # الزيارة ثابتة بعد الإنشاء: نقل الطلب لزيارة أخرى ينقل
        # نتيجته وسعره لمريض/فاتورة آخرين.
        visit = attrs.get("visit")
        if visit is not None and visit.pk != instance.visit_id:
            raise serializers.ValidationError({"visit": "لا يمكن نقل طلب الفحص إلى زيارة أخرى."})
        # البيانات المالية (السعر والنوع والاسم كما ستظهر على
        # الفاتورة) تتجمد بعد صدور النتيجة أو الربط بسطر فاتورة،
        # وإلا اختلف الطلب عن المبلغ المفوتر فعلًا.
        # نتيجة جاهزة لا تُفرَّغ من نصها ومرفقها معًا بالتعديل.
        if instance.status == LabOrder.Status.RESULT_READY:
            result_text = attrs.get("result_text", instance.result_text)
            attachment_ref = attrs.get("attachment_ref", instance.attachment_ref)
            if not (result_text or "").strip() and not (attachment_ref or "").strip():
                raise serializers.ValidationError({"result_text": "نتيجة الفحص الجاهزة تحتاج نص نتيجة أو مرجع مرفق."})
        locked = instance.status == LabOrder.Status.RESULT_READY or instance.invoice_lines.exists()
        if locked:
            for field in ("price", "kind", "test_name"):
                if field in attrs and attrs[field] != getattr(instance, field):
                    raise serializers.ValidationError({field: "بيانات طلب الفحص مجمدة بعد صدور النتيجة أو فوترته."})
        # M-078: نتيجة الفحص لا تُعدَّل بعد فوترة الزيارة. كانت قابلة للتعديل
        # بحفظ النموذج مباشرة بعد ترحيل الفاتورة، فتتغير النتيجة التي بُنيت
        # عليها الفاتورة والمطالبة والاعتماد الطبي تحت مستند مالي صادر.
        # التصحيح قبل الفوترة يمرّ من إجراء تسجيل النتيجة المسجَّل في التدقيق.
        visit_invoiced = hasattr(instance.visit, "invoice") and (
            instance.visit.invoice.status != VisitInvoice.Status.REVERSED
        )
        if visit_invoiced:
            for field in ("result_text", "attachment_ref"):
                if field in attrs and (attrs[field] or "").strip() != (getattr(instance, field) or "").strip():
                    raise serializers.ValidationError(
                        {field: "نتيجة الفحص لا تُعدَّل بعد فوترة الزيارة — اعكس الفاتورة وأعد إصدارها."}
                    )
        return attrs


class VisitInvoiceLineSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # بند الروشتة: يُقيَّد بشركة بند الفاتورة عبر روشتته (SEC-03).
    company_lookups = {"prescription_line": "prescription"}

    class Meta:
        model = VisitInvoiceLine
        fields = [
            "id",
            "invoice",
            "kind",
            "description",
            "amount",
            "insurance_coverage_pct",
            "lab_order",
            "prescription_line",
        ]
        read_only_fields = ["invoice"]


class InsuranceOpeningReceivableSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    patient_name = serializers.CharField(source="patient.name", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = InsuranceOpeningReceivable
        fields = [
            "id",
            "company",
            "branch",
            "patient",
            "patient_name",
            "insurance_company",
            "policy_number",
            "amount",
            "collected_amount",
            "remaining_amount",
            "as_of_date",
            "status",
            "status_display",
            "journal_entry",
            "notes",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "status",
            "collected_amount",
            "remaining_amount",
            "journal_entry",
            "created_at",
        ]

    def validate(self, attrs):
        patient = attrs.get("patient", getattr(self.instance, "patient", None))
        request = self.context.get("request")
        if request is not None and patient is not None:
            if not scope_patients(Patient.objects.filter(pk=patient.pk), request).exists():
                raise serializers.ValidationError({"patient": "ملف المريض خارج نطاق فرعك."})
        return attrs


class MedicalInvoiceAdjustmentItemSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    patient_name = serializers.CharField(source="patient.name", read_only=True)
    account_name = serializers.CharField(source="account.name_ar", read_only=True)
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    calc_type_display = serializers.CharField(source="get_calc_type_display", read_only=True)

    class Meta:
        model = MedicalInvoiceAdjustmentItem
        fields = [
            "id",
            "company",
            "patient",
            "patient_name",
            "name",
            "kind",
            "kind_display",
            "calc_type",
            "calc_type_display",
            "value",
            "account",
            "account_name",
            "tax_rate",
            "apply_by_default",
            "is_active",
            "sort_order",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["company", "created_at", "updated_at"]

    def validate(self, attrs):
        patient = attrs.get("patient", getattr(self.instance, "patient", None))
        account = attrs.get("account", getattr(self.instance, "account", None))
        # البند يخص مريضًا ظاهرًا لفرع المستخدم — لا بند على ملف لا يراه.
        request = self.context.get("request")
        if request is not None and patient is not None:
            if not scope_patients(Patient.objects.filter(pk=patient.pk), request).exists():
                raise serializers.ValidationError({"patient": "ملف المريض خارج نطاق فرعك."})
        if patient is not None and account is not None and patient.company_id != account.company_id:
            raise serializers.ValidationError({"account": "الحساب تابع لشركة أخرى."})
        if account is not None and not account.is_active:
            raise serializers.ValidationError({"account": "الحساب غير نشط — اختر حسابًا نشطًا."})
        # MED-M2: الحساب المقابل محصور بنوع البند (إضافة ⇒ إيراد، خصم ⇒
        # إيراد أو مصروف) — الفحص على السيرفر لا في الشاشة وحدها.
        kind = attrs.get("kind", getattr(self.instance, "kind", None))
        name = attrs.get("name", getattr(self.instance, "name", ""))
        try:
            assert_adjustment_account(kind, account, label=name)
        except ValueError as exc:
            raise serializers.ValidationError({"account": str(exc)}) from exc
        for field in ("value", "tax_rate"):
            value = attrs.get(field, getattr(self.instance, field, 0))
            if value is not None and value < 0:
                raise serializers.ValidationError({field: "القيمة لا يمكن أن تكون سالبة."})
        return attrs


class MedicalInvoiceAdjustmentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    account_name = serializers.CharField(source="account.name_ar", read_only=True)
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)

    class Meta:
        model = MedicalInvoiceAdjustment
        fields = [
            "id",
            "invoice",
            "item",
            "name",
            "kind",
            "kind_display",
            "amount",
            "account",
            "account_name",
            "tax_rate",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["invoice", "item", "name", "kind", "account", "tax_rate", "created_at", "updated_at"]

    def validate(self, attrs):
        if self.instance is not None and self.instance.invoice.status != VisitInvoice.Status.DRAFT:
            raise serializers.ValidationError("لا يمكن تعديل بند فاتورة غير مسودة.")
        amount = attrs.get("amount", getattr(self.instance, "amount", None))
        if amount is not None and amount < 0:
            raise serializers.ValidationError({"amount": "مبلغ البند لا يكون سالبًا."})
        return attrs


class VisitInvoiceSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # L-029: وجود المطالبة وحالتها — الواجهة كانت تعرض زر «تقديم مطالبة»
    # حتى بعد تقديمها.
    claim_id = serializers.SerializerMethodField()
    claim_status = serializers.SerializerMethodField()
    claim_number = serializers.SerializerMethodField()

    def get_claim_id(self, obj):
        claim = getattr(obj, "insurance_claim", None)
        return claim.pk if claim is not None else None

    def get_claim_status(self, obj):
        claim = getattr(obj, "insurance_claim", None)
        return claim.status if claim is not None else None

    def get_claim_number(self, obj):
        claim = getattr(obj, "insurance_claim", None)
        return claim.number if claim is not None else None

    lines = VisitInvoiceLineSerializer(many=True, read_only=True)
    adjustments_detail = MedicalInvoiceAdjustmentSerializer(source="adjustments", many=True, read_only=True)
    patient_name = serializers.CharField(source="visit.patient.name", read_only=True)
    visit_number = serializers.CharField(source="visit.number", read_only=True)
    # بند ٥١: الباقة المغطية للزيارة (إن وُجدت) ورقمها للعرض.
    package_number = serializers.CharField(source="package.number", read_only=True, default=None)

    class Meta:
        model = VisitInvoice
        fields = [
            "id",
            "company",
            "branch",
            "visit",
            "visit_number",
            "patient_name",
            "package",
            "package_number",
            "number",
            "invoice_date",
            "examination_fee",
            "insurance_coverage_pct",
            "insurance_company",
            "insurance_policy_number",
            "adjustments_total",
            "tax_total",
            "total_amount",
            "patient_share",
            "insurance_share",
            "journal_entry",
            "status",
            "notes",
            "claim_id",
            "claim_status",
            "claim_number",
            "lines",
            "adjustments_detail",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "number",
            "insurance_coverage_pct",
            "insurance_company",
            "insurance_policy_number",
            "adjustments_total",
            "tax_total",
            "total_amount",
            "patient_share",
            "insurance_share",
            "journal_entry",
            "status",
            "created_at",
        ]


class VisitPaymentSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    invoice_number = serializers.CharField(source="invoice.number", read_only=True)

    class Meta:
        model = VisitPayment
        fields = [
            "id",
            "company",
            "branch",
            "invoice",
            "invoice_number",
            "treasury_account",
            "kind",
            "payment_date",
            "amount",
            "status",
            "notes",
            "created_at",
        ]
        read_only_fields = ["company", "status", "created_at"]

    def validate(self, attrs):
        # فرع التحصيل يجب أن يطابق فرع الفاتورة وشركتها، وحساب الخزينة
        # يجب أن ينتمي إلى الشركة نفسها (وإلى الفرع نفسه إن كان مربوطًا
        # بفرع) — وإلا ظهر التحصيل في تقارير فرع/شركة غير فرع الفاتورة.
        invoice = attrs.get("invoice") or getattr(self.instance, "invoice", None)
        branch = attrs.get("branch") or getattr(self.instance, "branch", None)
        treasury = attrs.get("treasury_account") or getattr(self.instance, "treasury_account", None)
        if invoice is not None and branch is not None:
            if branch.company_id != invoice.company_id:
                raise serializers.ValidationError({"branch": "فرع التحصيل لا ينتمي إلى شركة الفاتورة."})
            if branch.pk != invoice.branch_id:
                raise serializers.ValidationError({"branch": "فرع التحصيل لا يطابق فرع الفاتورة."})
        if invoice is not None and treasury is not None:
            if treasury.company_id != invoice.company_id:
                raise serializers.ValidationError({"treasury_account": "حساب الخزينة لا ينتمي إلى شركة الفاتورة."})
            if treasury.branch_id is not None and treasury.branch_id != invoice.branch_id:
                raise serializers.ValidationError(
                    {"treasury_account": "فرع حساب الخزينة لا يطابق فرع الفاتورة — اختر خزينة من نفس الفرع."}
                )
        return attrs


class InsuranceClaimSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    invoice_number = serializers.CharField(source="invoice.number", read_only=True)
    patient_name = serializers.CharField(source="invoice.visit.patient.name", read_only=True)

    def validate_invoice(self, invoice):
        # الفاتورة ثابتة منذ إنشاء المطالبة — قيودها وتحصيلاتها تخصها،
        # فلا تُنقل المطالبة لفاتورة مريض آخر.
        if self.instance is not None and invoice.pk != self.instance.invoice_id:
            raise serializers.ValidationError("فاتورة مطالبة التأمين لا يمكن تغييرها بعد إنشاء المطالبة.")
        return invoice

    class Meta:
        model = InsuranceClaim
        fields = [
            "id",
            "company",
            "invoice",
            "invoice_number",
            "patient_name",
            "number",
            "insurance_company",
            "policy_number",
            "claimed_amount",
            "approved_amount",
            "status",
            "submitted_date",
            "decision_date",
            "decision_notes",
            "resubmission_count",
            "settlement_date",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "number",
            "claimed_amount",
            "approved_amount",
            "status",
            "submitted_date",
            "decision_date",
            "created_at",
        ]


# ---------------------------------------------------------------------------
# بند ٥١ — الباقات والسلف ومخصص المطالبات
# ---------------------------------------------------------------------------


class MedicalPackageSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """تعريف باقة: عدد الزيارات والسعر وحساب الإيراد (افتراضيًا 4310)."""

    revenue_account_code = serializers.CharField(source="revenue_account.code", read_only=True, default=None)

    class Meta:
        model = MedicalPackage
        fields = [
            "id",
            "company",
            "name",
            "description",
            "visits_included",
            "price",
            "validity_days",
            "revenue_account",
            "revenue_account_code",
            "is_active",
            "created_at",
        ]
        read_only_fields = ["company", "created_at"]

    def validate_price(self, value):
        if value is None or value < 0:
            raise serializers.ValidationError("سعر الباقة لا يكون سالبًا.")
        return value

    def validate_visits_included(self, value):
        if not value or int(value) <= 0:
            raise serializers.ValidationError("عدد الزيارات يجب أن يكون أكبر من صفر.")
        return value

    def validate_revenue_account(self, account):
        if account is None:
            return account
        company = self._company() or getattr(self.instance, "company", None)
        if company is not None and account.company_id != company.pk:
            raise serializers.ValidationError("حساب الإيراد يتبع شركة أخرى.")
        from accounting.models import ChartOfAccount

        if account.kind != ChartOfAccount.Kind.REVENUE:
            raise serializers.ValidationError("حساب إيراد الباقة يجب أن يكون من نوع الإيراد.")
        return account


class PatientPackageConsumptionSerializer(serializers.ModelSerializer):
    # قيد استهلاك الباقة (إيراد مؤجل → إيراد) — بلا رقم القيد الشاشة كانت
    # بتعرض السطر بلا مرجع محاسبي.
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)

    class Meta:
        model = PatientPackageConsumption
        fields = [
            "id",
            "sequence",
            "visit",
            "invoice",
            "consumption_date",
            "amount",
            "reversed",
            "journal_entry",
            "journal_number",
            "notes",
        ]
        read_only_fields = fields


class PatientPackageSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    """باقة مشتراة: الرصيد المتبقي وقيمته هما ما يُعرض للمريض."""

    patient_name = serializers.CharField(source="patient.name", read_only=True)
    package_name = serializers.CharField(source="package.name", read_only=True)
    remaining_visits = serializers.IntegerField(read_only=True)
    remaining_value = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    consumed_value = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    consumptions = PatientPackageConsumptionSerializer(many=True, read_only=True)
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)
    # قيد انتهاء/تسوية الباقة بمصدره (patient_package_expiry) — يُقرأ من
    # annotation فى الـqueryset، فمافيش استعلام لكل باقة.
    expiry_journal_entry = serializers.SerializerMethodField()
    expiry_journal_number = serializers.SerializerMethodField()

    class Meta:
        model = PatientPackage
        fields = [
            "id",
            "company",
            "branch",
            "patient",
            "patient_name",
            "package",
            "package_name",
            "number",
            "purchase_date",
            "price",
            "visits_included",
            "visits_used",
            "remaining_visits",
            "remaining_value",
            "consumed_value",
            "expires_on",
            "treasury_account",
            "ledger_account",
            "journal_entry",
            "journal_number",
            "expiry_journal_entry",
            "expiry_journal_number",
            "status",
            "notes",
            "consumptions",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "number",
            "price",
            "visits_included",
            "visits_used",
            "expires_on",
            "ledger_account",
            "journal_entry",
            "status",
            "created_at",
        ]

    def get_expiry_journal_entry(self, obj):
        return getattr(obj, "expiry_journal_id", None)

    def get_expiry_journal_number(self, obj):
        return getattr(obj, "expiry_journal_number", None)


class PatientPackageSellSerializer(serializers.Serializer):
    """حمولة بيع باقة — الأرقام تُشتق من تعريف الباقة لا من العميل."""

    branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.all())
    patient = serializers.PrimaryKeyRelatedField(queryset=Patient.objects.all())
    package = serializers.PrimaryKeyRelatedField(queryset=MedicalPackage.objects.all())
    treasury_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())
    purchase_date = serializers.DateField(required=False, allow_null=True)
    ledger_account = serializers.PrimaryKeyRelatedField(
        queryset=ChartOfAccount.objects.all(), required=False, allow_null=True
    )
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class PatientAdvanceAllocationSerializer(serializers.ModelSerializer):
    invoice_number = serializers.CharField(source="invoice.number", read_only=True)
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)
    # فرق العملة المحقق يُرحّل في قيد مستقل (patient_advance_allocation_fx)
    # مصدره نفس التخصيص — يُقرأ من annotation، فمافيش استعلام لكل سطر.
    fx_journal_entry = serializers.SerializerMethodField()
    fx_journal_number = serializers.SerializerMethodField()

    class Meta:
        model = PatientAdvanceAllocation
        fields = [
            "id",
            "advance",
            "invoice",
            "invoice_number",
            "amount",
            "allocation_date",
            "origin",
            "journal_entry",
            "journal_number",
            "fx_journal_entry",
            "fx_journal_number",
            "reversed",
            "notes",
        ]
        read_only_fields = fields

    def get_fx_journal_entry(self, obj):
        return getattr(obj, "fx_journal_id", None)

    def get_fx_journal_number(self, obj):
        return getattr(obj, "fx_journal_number", None)


class PatientAdvanceSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    patient_name = serializers.CharField(source="patient.name", read_only=True)
    remaining_amount = serializers.DecimalField(max_digits=15, decimal_places=2, read_only=True)
    allocations = PatientAdvanceAllocationSerializer(many=True, read_only=True)

    class Meta:
        model = PatientAdvance
        fields = [
            "id",
            "company",
            "branch",
            "patient",
            "patient_name",
            "number",
            "advance_date",
            "amount",
            "allocated_amount",
            "refunded_amount",
            "remaining_amount",
            "treasury_account",
            "ledger_account",
            "status",
            "notes",
            "allocations",
            "created_at",
        ]
        read_only_fields = [
            "company",
            "number",
            "allocated_amount",
            "refunded_amount",
            "ledger_account",
            "status",
            "created_at",
        ]


class PatientAdvanceCreateSerializer(serializers.Serializer):
    branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.all())
    patient = serializers.PrimaryKeyRelatedField(queryset=Patient.objects.all())
    treasury_account = serializers.PrimaryKeyRelatedField(queryset=TreasuryAccount.objects.all())
    amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    advance_date = serializers.DateField(required=False, allow_null=True)
    ledger_account = serializers.PrimaryKeyRelatedField(
        queryset=ChartOfAccount.objects.all(), required=False, allow_null=True
    )
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class PatientAdvanceAllocateRequestSerializer(serializers.Serializer):
    invoice = serializers.PrimaryKeyRelatedField(queryset=VisitInvoice.objects.all())
    amount = serializers.DecimalField(max_digits=15, decimal_places=2, required=False, allow_null=True)
    allocation_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class PatientAdvanceRefundRequestSerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=15, decimal_places=2)
    refund_date = serializers.DateField(required=False, allow_null=True)
    treasury_account = serializers.PrimaryKeyRelatedField(
        queryset=TreasuryAccount.objects.all(), required=False, allow_null=True
    )
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class ClaimsProvisionSerializer(serializers.ModelSerializer):
    class Meta:
        model = ClaimsProvision
        fields = [
            "id",
            "company",
            "as_of_date",
            "basis_amount",
            "pct",
            "target_amount",
            "posted_amount",
            "journal_entry",
            "notes",
            "created_at",
        ]
        read_only_fields = fields


class ClaimsProvisionRequestSerializer(serializers.Serializer):
    as_of_date = serializers.DateField(required=False, allow_null=True)
    pct = serializers.DecimalField(max_digits=6, decimal_places=2)
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class DoctorSerializer(serializers.ModelSerializer):
    """طبيب = موظف HR بعلامة is_doctor — لا جدول أطباء منفصل (بند ٥١)."""

    branch_name = serializers.CharField(source="branch.name", read_only=True)
    department_name = serializers.CharField(source="department.name_ar", read_only=True)
    visits_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Employee
        fields = [
            "id",
            "code",
            "full_name_ar",
            "full_name_en",
            "is_doctor",
            "medical_specialty",
            "consultation_fee",
            "doctor_share_pct",
            "branch",
            "branch_name",
            "department",
            "department_name",
            "phone",
            "email",
            "status",
            "visits_count",
        ]
        read_only_fields = fields


class _CompanyScopedFieldsMixin:
    """تضييق المفاتيح المرجعية إلى شركة الطلب — بلا رفض الحقول غير المعروفة.

    `CompanyScopedRelatedFieldsMixin` الكاملة تضيّق وتضيف رفض أي حقل غير
    معروف في الجسم؛ مسلسلات الموديل دي بتستقبل أجسام الشاشات مباشرة، فأي
    حقل زائد كان يتحوّل ٤٠٠ بعد ما كان يمرّ. هنا التضييق وحده.
    """

    def get_fields(self):
        fields = super().get_fields()
        from core.serializers import CompanyScopedRelatedFieldsMixin

        company = CompanyScopedRelatedFieldsMixin._company(self)
        if company is None:
            return fields
        for field in fields.values():
            target = getattr(field, "child_relation", field)
            queryset = getattr(target, "queryset", None)
            if queryset is None or not hasattr(queryset.model, "company"):
                continue
            target.queryset = queryset.filter(company=company)
        return fields


class DoctorUpdateSerializer(_CompanyScopedFieldsMixin, serializers.ModelSerializer):
    """تعديل بيانات الطبيب على سجل الموظف — الحقول الطبية وحدها.

    الشاشة تعدّل الطبيب ولا تنشئ موظفًا: العقد والمرتب والحضور في الموارد
    البشرية، وإنشاء موظف من هنا كان يعني إما صلاحية `hr:create` في الدور
    الطبي أو سجل موظف ناقص. الحقول المفتوحة هنا هي التي تُعرّف الطبيب
    وتُستخدم في المواعيد والزيارات.
    """

    class Meta:
        model = Employee
        fields = [
            "is_doctor",
            "medical_specialty",
            "consultation_fee",
            "doctor_share_pct",
            "department",
            "phone",
            "email",
        ]


class MedicalSettingsSerializer(serializers.ModelSerializer):
    """إعدادات الموديول الطبي: سياسة انتهاء الباقة على مستوى الشركة."""

    class Meta:
        model = MedicalSettings
        fields = ("package_expiry_policy", "updated_at")
        read_only_fields = ("updated_at",)
