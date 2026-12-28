from decimal import Decimal, ROUND_HALF_UP

from rest_framework import serializers

from core.serializers import CompanyScopedRelatedFieldsMixin

from core.permissions import default_branch_for_create

from .models import ServiceBillingCycle, ServiceContract, ServiceOrder, ServiceWorkOrderMaterial


def _company(serializer, attrs):
    if serializer.instance is not None:
        return serializer.instance.company
    if attrs.get("company") is not None:
        return attrs["company"]
    request = serializer.context.get("request")
    return getattr(getattr(request, "user", None), "company", None)


def _normalize_checklist(value):
    if value is None:
        return []
    if isinstance(value, str):
        value = [line.strip() for line in value.splitlines() if line.strip()]
    if not isinstance(value, list):
        raise serializers.ValidationError("قائمة المهام يجب أن تكون قائمة.")
    normalized = []
    for item in value:
        if isinstance(item, str):
            title, done = item.strip(), False
        elif isinstance(item, dict):
            title, done = str(item.get("title") or "").strip(), bool(item.get("done"))
        else:
            raise serializers.ValidationError("كل مهمة يجب أن تكون نصًا أو كائنًا بعنوان وحالة.")
        if title:
            normalized.append({"title": title, "done": done})
    return normalized


class ServiceContractSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # الأرقام المالية تُرفض هنا (400 برسالة عربية) قبل أن تصل إلى قيد
    # قاعدة البيانات — IntegrityError من CheckConstraint يخرج 500 بلا
    # رسالة مفهومة للمستخدم.
    price = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        required=False,
        min_value=Decimal("0"),
        error_messages={"min_value": "سعر العقد لا يكون سالبًا."},
    )
    total_amount = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        required=False,
        min_value=Decimal("0"),
        error_messages={"min_value": "إجمالي العقد لا يكون سالبًا."},
    )
    hourly_rate = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        required=False,
        min_value=Decimal("0"),
        error_messages={"min_value": "سعر الساعة لا يكون سالبًا."},
    )
    tax_rate = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        required=False,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
        error_messages={
            "min_value": "نسبة الضريبة لا تكون سالبة.",
            "max_value": "نسبة الضريبة لا تتجاوز مئة بالمئة.",
        },
    )
    wht_rate = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        required=False,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
    )
    billing_day = serializers.IntegerField(
        required=False,
        min_value=1,
        max_value=28,
        error_messages={
            "min_value": "يوم الفوترة من 1 إلى 28.",
            "max_value": "يوم الفوترة من 1 إلى 28.",
        },
    )
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    billing_mode_display = serializers.CharField(source="get_billing_mode_display", read_only=True)
    open_orders_count = serializers.SerializerMethodField()
    cycles_count = serializers.SerializerMethodField()

    class Meta:
        model = ServiceContract
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "customer",
            "customer_name",
            "title",
            "service_type",
            "category",
            "description",
            "start_date",
            "end_date",
            "billing_mode",
            "billing_mode_display",
            "price",
            "total_amount",
            "hourly_rate",
            "tax_rate",
            "wht_rate",
            "currency",
            "billing_day",
            "status",
            "status_display",
            "renewed_from",
            "termination_date",
            "notes",
            "open_orders_count",
            "cycles_count",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "company",
            "status",
            "renewed_from",
            "termination_date",
            "created_by",
            "created_at",
            "updated_at",
        ]

    def get_open_orders_count(self, obj):
        return obj.orders.filter(status__in=("DRAFT", "ASSIGNED", "IN_PROGRESS")).count()

    def get_cycles_count(self, obj):
        return obj.billing_cycles.exclude(status="CANCELLED").count()

    def validate(self, attrs):
        attrs = default_branch_for_create(self, attrs)
        company = _company(self, attrs)
        customer = attrs.get("customer", getattr(self.instance, "customer", None))
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        if self.instance is None and customer is None:
            raise serializers.ValidationError({"customer": "اختر العميل."})
        if company is not None:
            if customer is not None and customer.company_id != company.pk:
                raise serializers.ValidationError({"customer": "العميل يجب أن يتبع نفس الشركة."})
            if branch is not None and branch.company_id != company.pk:
                raise serializers.ValidationError({"branch": "الفرع يجب أن يتبع نفس الشركة."})
        start = attrs.get("start_date", getattr(self.instance, "start_date", None))
        end = attrs.get("end_date", getattr(self.instance, "end_date", None))
        if start and end and end < start:
            raise serializers.ValidationError({"end_date": "تاريخ الانتهاء قبل تاريخ البدء."})
        if "total_amount" in attrs and "price" not in attrs:
            attrs["price"] = attrs["total_amount"]
        if "price" in attrs:
            attrs["total_amount"] = attrs["price"]
        if self.instance is not None and self.instance.status in (
            ServiceContract.Status.COMPLETED,
            ServiceContract.Status.CANCELLED,
            # «منتهٍ بتسوية» عقد انتهى فعلًا وله إشعار دائن على دوراته:
            # تعديل عميله أو تواريخه أو قيمه بعد التسوية يخلّ بما سُوّي.
            ServiceContract.Status.TERMINATED,
        ):
            protected = {"customer", "branch", "billing_mode", "price", "total_amount", "start_date", "end_date"}
            if protected.intersection(attrs):
                raise serializers.ValidationError("لا يمكن تعديل بيانات عقد مكتمل أو ملغي.")
        # طريقة الفوترة تُجمَّد بعد أول أمر شغل منفّذ أو أول دورة فوترة:
        # تحويل «مرة واحدة» إلى اشتراك بعد تنفيذ أوامر يجعل دورات الاشتراك
        # تفوتر قيمة الاشتراك فقط، والأوامر تبقى «مغطاة بالاشتراك» فلا
        # تُفوتر أبدًا؛ والعكس يفتح فوترة مزدوجة لشهر مفوتر.
        instance = self.instance
        # بعد وجود دورة فوترة (أو أول أمر شغل مفوتر) صار للعقد أساس مرحّل:
        # العميل والفرع يُحدّدان ما فُوتر ولمن، وتاريخ النهاية لا يرجع قبل آخر
        # فترة مولّدة. مدة الاشتراك (بداية/نهاية) تبقى قابلة للتعديل (دفعة 4
        # و7)، أما القيم المالية فتتجمّد: تعديلها يجعل العقد يقول 9,999
        # والفواتير الصادرة تقول 1,000.
        if instance is not None and instance.pk is not None:
            from .models import ServiceBillingCycle, ServiceOrder

            cycles = ServiceBillingCycle.objects.filter(contract=instance).exclude(
                status=ServiceBillingCycle.Status.CANCELLED
            )
            billed_order = ServiceOrder.objects.filter(contract=instance, sales_invoice__isnull=False).exists()
            if cycles.exists() or billed_order:
                # العملة وبداية العقد تُجمَّدان مع العميل والفرع: الدورات
                # المولّدة بُنيت على عملة العقد وتواريخه، فتغييرهما يجعل
                # الدورات التالية تُفوتر بأساس آخر بلا أي أثر في السابقة.
                frozen = {
                    field: getattr(attrs[field], "pk", attrs[field])
                    for field in ("customer", "branch", "currency", "start_date")
                    if field in attrs and attrs[field] != getattr(instance, field)
                }
                if frozen:
                    raise serializers.ValidationError(
                        "العقد له دورة فوترة مولّدة — لا يمكن تعديل العميل أو الفرع أو العملة أو تاريخ البدء بعدها."
                    )
                last_end = cycles.order_by("-period_end").values_list("period_end", flat=True).first()
                new_end = attrs.get("end_date")
                if new_end is not None and last_end is not None and new_end < last_end:
                    raise serializers.ValidationError(
                        {"end_date": f"تاريخ النهاية لا يسبق نهاية آخر دورة مولّدة ({last_end})."}
                    )
                if {"price", "total_amount", "hourly_rate", "tax_rate"}.intersection(attrs):
                    raise serializers.ValidationError(
                        "لا يمكن تعديل قيم العقد المالية بعد إصدار أول دورة فوترة أو أول أمر شغل مفوتر — "
                        "اعمل عقدًا جديدًا أو أمر شغل جديد بالسعر الجديد."
                    )
        if instance is not None and instance.pk is not None and "billing_mode" in attrs:
            new_mode = attrs["billing_mode"]
            if new_mode != instance.billing_mode:
                from .models import ServiceBillingCycle, ServiceOrder

                has_orders = (
                    ServiceOrder.objects.filter(contract=instance)
                    .exclude(status=ServiceOrder.Status.CANCELLED)
                    .exists()
                )
                has_cycles = ServiceBillingCycle.objects.filter(contract=instance).exists()
                if has_orders or has_cycles:
                    raise serializers.ValidationError(
                        {"billing_mode": "لا يمكن تغيير طريقة الفوترة بعد وجود أوامر شغل أو دورات فوترة على العقد."}
                    )
        return attrs


class ServiceWorkOrderMaterialSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # الخامة: كمية موجبة وسعر ونسبة في مداهما — الرفض 400 لا IntegrityError.
    quantity = serializers.DecimalField(
        max_digits=14,
        decimal_places=3,
        min_value=Decimal("0.001"),
        error_messages={"min_value": "كمية الخامة يجب أن تكون أكبر من صفر."},
    )
    unit_price = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        required=False,
        min_value=Decimal("0"),
        error_messages={"min_value": "سعر بيع الخامة لا يكون سالبًا."},
    )
    tax_rate = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        required=False,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
        error_messages={
            "min_value": "نسبة الضريبة لا تكون سالبة.",
            "max_value": "نسبة الضريبة لا تتجاوز مئة بالمئة.",
        },
    )
    product_name = serializers.CharField(source="product.name", read_only=True)
    product_sku = serializers.CharField(source="product.sku", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    charge_amount = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    # رقم قيد صرف الخامة — اللينك كان بيفتح الكارت بلا رقم، والرقم هو اللى
    # بيربط المستند بالقيد فى عين المحاسب.
    journal_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)
    # ردّ الخامة: الردّ الجزئي يُرحّل قيدًا مستقلاً بمصدره (1200/5000)، والردّ
    # الكامل يعكس قيد الصرف فيصير `journal_entry` فارغًا — فبلا الحقلين كان
    # قيد الردّ يختفي من الشاشة تمامًا بعد الردّ.
    return_journal_entry = serializers.SerializerMethodField()
    return_journal_number = serializers.SerializerMethodField()

    class Meta:
        model = ServiceWorkOrderMaterial
        fields = [
            "id",
            "order",
            "product",
            "product_name",
            "product_sku",
            "warehouse",
            "warehouse_name",
            "location",
            "batch",
            "serial_numbers",
            "quantity",
            "unit_price",
            "tax_rate",
            "is_billable",
            "charge_amount",
            "consumed",
            "consumed_at",
            "unit_cost",
            "total_cost",
            "journal_entry",
            "journal_number",
            "return_journal_entry",
            "return_journal_number",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "consumed",
            "consumed_at",
            "unit_cost",
            "total_cost",
            "journal_entry",
            "created_by",
            "created_at",
            "updated_at",
        ]

    def validate(self, attrs):
        order = attrs.get("order", getattr(self.instance, "order", None))
        product = attrs.get("product", getattr(self.instance, "product", None))
        warehouse = attrs.get("warehouse", getattr(self.instance, "warehouse", None))
        location = attrs.get("location", getattr(self.instance, "location", None))
        if order is None:
            raise serializers.ValidationError({"order": "اختر أمر الشغل."})
        # الفحص على الأمر الهدف لا على حالة الإنشاء وحدها: نقل خامة غير
        # مصروفة إلى أمر منفذ/مفوتر/ملغي كان يمرّ (الفحص كان للإنشاء فقط)،
        # فتبقى الخامة معلّقة على أمر لا يُفوتر ولا يُصرف منه شيء.
        moving_to_other_order = self.instance is not None and order.pk != self.instance.order_id
        if (self.instance is None or moving_to_other_order) and order.status in (
            ServiceOrder.Status.DONE,
            ServiceOrder.Status.INVOICED,
            ServiceOrder.Status.CANCELLED,
        ):
            raise serializers.ValidationError("لا يمكن إضافة خامة لأمر منفذ أو مفوتر أو ملغي — أعد فتحه أولًا.")
        if self.instance is not None and self.instance.consumed:
            raise serializers.ValidationError("الخامة مصروفة من المخزون — لا يمكن تعديلها.")
        if product is not None:
            if product.company_id != order.company_id:
                raise serializers.ValidationError({"product": "الخامة يجب أن تتبع نفس الشركة."})
            if product.is_service:
                raise serializers.ValidationError({"product": "لا يمكن صرف منتج خدمة من المخزون كخامة."})
            if self.instance is None:
                attrs.setdefault("unit_price", product.sale_price)
                attrs.setdefault("tax_rate", product.tax_rate)
        if warehouse is not None:
            if warehouse.company_id != order.company_id or (order.branch_id and warehouse.branch_id != order.branch_id):
                raise serializers.ValidationError({"warehouse": "المخزن يجب أن يتبع فرع أمر الشغل."})
            if warehouse.is_transit:
                raise serializers.ValidationError({"warehouse": "لا يمكن صرف خامات من مخزن عابر."})
        if location is not None:
            if warehouse is not None and location.warehouse_id != warehouse.pk:
                raise serializers.ValidationError({"location": "موقع التخزين يجب أن يتبع المخزن المحدد."})
            if order.branch_id and location.warehouse.branch_id != order.branch_id:
                raise serializers.ValidationError({"location": "موقع التخزين يجب أن يتبع فرع أمر الشغل."})
        return attrs

    def get_return_journal_entry(self, obj):
        return getattr(obj, "return_journal_id", None)

    def get_return_journal_number(self, obj):
        return getattr(obj, "return_journal_number", None)


class ServiceOrderSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # نفس قاعدة العقد: السالب يُرفض في الـ API برد 400، لا بقيد قاعدة البيانات.
    amount = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        required=False,
        min_value=Decimal("0"),
        error_messages={"min_value": "أجرة الخدمة لا تكون سالبة."},
    )
    hourly_rate = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        required=False,
        min_value=Decimal("0"),
        error_messages={"min_value": "سعر الساعة لا يكون سالبًا."},
    )
    tax_rate = serializers.DecimalField(
        max_digits=5,
        decimal_places=2,
        required=False,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
        error_messages={
            "min_value": "نسبة الضريبة لا تكون سالبة.",
            "max_value": "نسبة الضريبة لا تتجاوز مئة بالمئة.",
        },
    )
    actual_hours = serializers.DecimalField(
        max_digits=14,
        decimal_places=3,
        required=False,
        min_value=Decimal("0"),
        error_messages={"min_value": "ساعات التنفيذ لا تكون سالبة."},
    )
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    contract_title = serializers.CharField(source="contract.title", read_only=True)
    contract_billing_mode = serializers.CharField(source="contract.billing_mode", read_only=True)
    technician_name = serializers.CharField(source="technician.full_name_ar", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    priority_display = serializers.CharField(source="get_priority_display", read_only=True)
    invoice_number = serializers.CharField(source="sales_invoice.number", read_only=True)
    invoice_status = serializers.CharField(source="sales_invoice.status", read_only=True)
    materials = ServiceWorkOrderMaterialSerializer(many=True, read_only=True)
    materials_cost = serializers.SerializerMethodField()
    materials_charge = serializers.SerializerMethodField()
    # قيد أمر الشغل: تحويل تكلفة الخامات من أعمال تحت التنفيذ عند الإنجاز
    # (1240/5000)، ويُعكس عند إعادة الفتح. القيد مخزَّن بمصدره
    # (source_type=service_wip_transfer, source_id=معرّف الأمر) لا بمفتاح على
    # الأمر، فيُقرأ من الـannotation فى الـqueryset (Subquery واحد للقائمة).
    journal_entry = serializers.SerializerMethodField()
    journal_number = serializers.SerializerMethodField()
    service_charge = serializers.SerializerMethodField()
    billable_amount = serializers.SerializerMethodField()

    class Meta:
        model = ServiceOrder
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "contract",
            "contract_title",
            "contract_billing_mode",
            "customer",
            "customer_name",
            "technician",
            "technician_name",
            "title",
            "description",
            "status",
            "status_display",
            "priority",
            "priority_display",
            "amount",
            "hourly_rate",
            "tax_rate",
            "bill_outside_subscription",
            "order_date",
            "scheduled_date",
            "checklist",
            "actual_hours",
            "completion_notes",
            "completed_at",
            "completed_date",
            "sales_invoice",
            "invoice_number",
            "invoice_status",
            "billing_cycle",
            "billed_amount",
            "invoiced_at",
            "materials",
            "materials_cost",
            "materials_charge",
            "journal_entry",
            "journal_number",
            "service_charge",
            "billable_amount",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "company",
            "status",
            "completed_at",
            "completed_date",
            "sales_invoice",
            "billing_cycle",
            "billed_amount",
            "invoiced_at",
            "created_by",
            "created_at",
            "updated_at",
        ]

    def get_journal_entry(self, obj):
        return getattr(obj, "wip_journal_id", None)

    def get_journal_number(self, obj):
        return getattr(obj, "wip_journal_number", None)

    def get_materials_cost(self, obj):
        return str(
            sum((m.total_cost for m in obj.materials.all()), Decimal("0")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        )

    def get_materials_charge(self, obj):
        return str(
            sum((m.charge_amount for m in obj.materials.all() if m.consumed), Decimal("0")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        )

    def get_service_charge(self, obj):
        from .services import order_service_charge

        return str(order_service_charge(obj))

    def get_billable_amount(self, obj):
        from .services import order_billable_amount

        # نفس قاعدة الفوترة الفعلية (create_invoice_from_orders و
        # generate_billing_cycle): أمر تحت اشتراك شهري بمبلغ ثابت تغطيه قيمة
        # الاشتراك فلا تُحتسب خدمته؛ أما أمر بلا مبلغ ثابت (أجرة ساعات) أو
        # «خارج نطاق الاشتراك» فيُفوتر، وكان الـAPI يعرض صفرًا بينما
        # الفاتورة الدورية تُدرج الساعات (M-102).
        monthly = bool(obj.contract_id) and obj.contract.billing_mode == ServiceContract.BillingMode.MONTHLY
        covered_by_subscription = monthly and (obj.amount or Decimal("0")) > 0 and not obj.bill_outside_subscription
        return str(order_billable_amount(obj, include_service=not covered_by_subscription))

    def validate_checklist(self, value):
        return _normalize_checklist(value)

    def validate(self, attrs):
        company = _company(self, attrs)
        contract = attrs.get("contract", getattr(self.instance, "contract", None))
        if self.instance is None and contract is not None:
            if attrs.get("customer") is None:
                attrs["customer"] = contract.customer
            if attrs.get("branch") is None:
                attrs["branch"] = contract.branch
            if not attrs.get("hourly_rate"):
                attrs["hourly_rate"] = contract.hourly_rate
            attrs.setdefault("tax_rate", contract.tax_rate)
        attrs = default_branch_for_create(self, attrs)
        customer = attrs.get("customer", getattr(self.instance, "customer", None))
        branch = attrs.get("branch", getattr(self.instance, "branch", None))
        technician = attrs.get("technician", getattr(self.instance, "technician", None))
        if self.instance is None and customer is None:
            raise serializers.ValidationError({"customer": "اختر العميل أو عقدًا له عميل."})
        if company is not None:
            if customer is not None and customer.company_id != company.pk:
                raise serializers.ValidationError({"customer": "العميل يجب أن يتبع نفس الشركة."})
            if branch is not None and branch.company_id != company.pk:
                raise serializers.ValidationError({"branch": "الفرع يجب أن يتبع نفس الشركة."})
            if contract is not None and contract.company_id != company.pk:
                raise serializers.ValidationError({"contract": "العقد يجب أن يتبع نفس الشركة."})
            if technician is not None and technician.company_id != company.pk:
                raise serializers.ValidationError({"technician": "الفني يجب أن يتبع نفس الشركة."})
        if contract is not None:
            if customer is not None and contract.customer_id and customer.pk != contract.customer_id:
                raise serializers.ValidationError({"customer": "عميل أمر الشغل يجب أن يطابق عميل العقد."})
            if branch is not None and contract.branch_id and branch.pk != contract.branch_id:
                raise serializers.ValidationError({"branch": "فرع أمر الشغل يجب أن يطابق فرع العقد."})
            contract_changed = self.instance is not None and contract.pk != self.instance.contract_id
            if (self.instance is None or contract_changed) and contract.status != ServiceContract.Status.ACTIVE:
                raise serializers.ValidationError(
                    {"contract": "لا يمكن إنشاء أمر شغل إلا على عقد نشط — فعّل العقد أولًا."}
                )
        if technician is not None and branch is not None and technician.branch_id not in (None, branch.pk):
            raise serializers.ValidationError({"technician": "الفني يجب أن يتبع نفس فرع أمر الشغل."})
        if self.instance is not None and self.instance.status in (
            ServiceOrder.Status.INVOICED,
            ServiceOrder.Status.CANCELLED,
        ):
            raise serializers.ValidationError("لا يمكن تعديل أمر مفوتر أو ملغي.")
        if self.instance is not None and self.instance.status == ServiceOrder.Status.DONE:
            protected = {"customer", "branch", "contract", "amount", "hourly_rate", "tax_rate", "actual_hours"}
            if protected.intersection(attrs):
                raise serializers.ValidationError("أعد فتح أمر الشغل قبل تعديل بياناته المالية أو عميله.")
        return attrs

    def create(self, validated_data):
        order = super().create(validated_data)
        if order.technician_id and order.status == ServiceOrder.Status.DRAFT:
            order.status = ServiceOrder.Status.ASSIGNED
            order.save(update_fields=["status", "updated_at"])
        return order

    def update(self, instance, validated_data):
        order = super().update(instance, validated_data)
        if order.technician_id and order.status == ServiceOrder.Status.DRAFT and "technician" in validated_data:
            order.status = ServiceOrder.Status.ASSIGNED
            order.save(update_fields=["status", "updated_at"])
        return order


class ServiceBillingCycleSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    contract_title = serializers.CharField(source="contract.title", read_only=True)
    customer_name = serializers.CharField(source="contract.customer.name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    invoice_number = serializers.CharField(source="sales_invoice.number", read_only=True)
    invoice_status = serializers.CharField(source="sales_invoice.status", read_only=True)
    invoice_total = serializers.DecimalField(
        source="sales_invoice.total", max_digits=14, decimal_places=2, read_only=True
    )
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    # خدمي 12: إعلان الجزئية والمتبقي — دورة جزئية لا تُقرأ شهرًا
    # كاملًا، والمتبقي هو سقف ما يجوز فوترته بعدها من نفس الشهر.
    is_partial = serializers.SerializerMethodField()
    month_amount = serializers.SerializerMethodField()
    remaining_amount = serializers.SerializerMethodField()

    def _month_bounds_amount(self, obj):
        import calendar
        import datetime

        contract = obj.contract
        month_start = obj.period_start.replace(day=1)
        month_end = datetime.date(
            month_start.year, month_start.month, calendar.monthrange(month_start.year, month_start.month)[1]
        )
        full_start = max(month_start, contract.start_date or month_start)
        full_end = min(month_end, contract.end_date or month_end)
        if full_end < full_start:
            return full_start, full_end, Decimal("0")
        days_in_month = (month_end - month_start).days + 1
        covered = (full_end - full_start).days + 1
        amount = (contract.price * Decimal(covered) / Decimal(days_in_month)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        return full_start, full_end, amount

    def get_is_partial(self, obj):
        full_start, full_end, _ = self._month_bounds_amount(obj)
        return obj.period_start > full_start or obj.period_end < full_end

    def get_month_amount(self, obj):
        return str(self._month_bounds_amount(obj)[2])

    def get_remaining_amount(self, obj):
        from django.db.models import Sum

        _, _, month_amount = self._month_bounds_amount(obj)
        billed = ServiceBillingCycle.objects.filter(
            contract_id=obj.contract_id,
            period_start__year=obj.period_start.year,
            period_start__month=obj.period_start.month,
        ).exclude(status=ServiceBillingCycle.Status.CANCELLED).aggregate(total=Sum("amount"))["total"] or Decimal("0")
        remaining = month_amount - billed
        return str(remaining if remaining > 0 else Decimal("0.00"))

    class Meta:
        model = ServiceBillingCycle
        fields = [
            "id",
            "company",
            "branch",
            "branch_name",
            "contract",
            "contract_title",
            "customer_name",
            "period_start",
            "period_end",
            "invoice_date",
            "amount",
            "is_partial",
            "month_amount",
            "remaining_amount",
            "status",
            "status_display",
            "sales_invoice",
            "invoice_number",
            "invoice_status",
            "invoice_total",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields
