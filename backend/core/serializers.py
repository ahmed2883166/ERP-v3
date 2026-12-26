from decimal import Decimal

from django.db import IntegrityError, transaction
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from .email_change import EmailChangeError, normalize_email, request_email_change
from .models import Branch, Company, Currency, FiscalYear, Period, User
from .password_policy import password_errors


class DisplayNumberMixin:
    """يضيف `display_number` لكل مسلسل مستند مُرقَّم.

    المستند المسودة بلا رقم (نص فارغ، لا NULL)، فتُعرض باسم
    «مسودة #<المعرّف>» في كل قوائم وعناوين الواجهة بدل خانة فارغة.
    الحقل للقراءة فقط ويُحسب من النموذج، فلا يُكتب من العميل.
    """

    def get_fields(self):
        fields = super().get_fields()
        fields["display_number"] = serializers.CharField(read_only=True)
        return fields


class DocumentNumberField(serializers.CharField):
    """خانة رقم المستند: تُقرأ معروضةً («مسودة #١٢») وتُكتب يدويًا كنص خام.

    القراءة تمر بـ``display_number`` كما كانت (المسودة بلا رقم تُعرض
    «مسودة #المعرّف»، فلا خانة فارغة في أي شاشة)، والكتابة تقبل رقمًا
    يدويًا اختياريًا؛ تفريغه يعني «خُذ الرقم التلقائي عند الترحيل».
    """

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("allow_blank", True)
        kwargs.setdefault("max_length", 32)
        kwargs.setdefault("trim_whitespace", True)
        super().__init__(**kwargs)

    def get_attribute(self, instance):
        # الحقل يحتاج كائن المستند كله لا قيمة العمود وحدها: عرض المسودة
        # يستعمل معرّفها («مسودة #١٢»).
        return instance

    def to_representation(self, instance):
        from core.numbering import display_number

        return display_number(instance)


class BlankableDateField(serializers.DateField):
    """تاريخ اختياري يقبل "" كما ترسله الشاشات.

    حقول التاريخ في شاشات الإضافة تُرسل نصًا فارغًا حين لا يُملأ الحقل،
    وDRF يرفض "" بـ«صيغة التاريخ غير صحيحة». هنا "" وnull يعنيان «لا
    تاريخ» بلا خطأ، والقيمة غير الصحيحة تبقى مرفوضة.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault("allow_null", True)
        super().__init__(**kwargs)

    def to_internal_value(self, value):
        if isinstance(value, str) and not value.strip():
            return None
        return super().to_internal_value(value)


class NonNegativeLineMixin:
    """بنود المستندات: لا كمية ولا سعر ولا ضريبة ولا خصم سالب.

    القيم السالبة كانت تمر إلى الخدمة فتنهار (أمر بيع) أو تُعتمد بإجمالي
    سالب (أمر شراء/RFQ) — والرفض هنا 400 برسالة عربية واضحة.
    """

    NON_NEGATIVE_FIELDS = ("quantity", "unit_price", "unit_cost", "tax_rate", "discount_amount")

    def validate(self, attrs):
        attrs = super().validate(attrs)
        from decimal import Decimal as _Decimal

        for field in self.NON_NEGATIVE_FIELDS:
            if field not in self.fields:
                continue
            value = attrs.get(field, getattr(self.instance, field, None))
            if value is None:
                continue
            if _Decimal(str(value)) < 0:
                raise serializers.ValidationError({field: "القيمة لا تكون سالبة."})
        return attrs


class OptionalTextFieldsMixin:
    """الحقول النصية الاختيارية تقبل null و"" من الواجهة.

    كل شاشات الإضافة ترسل الحقل الفارغ `null` (email: email || null)،
    وDRF يبني الحقل من الموديل `required=False` بلا `allow_null` لأن
    العمود `blank=True, null=False` — فيرفض null برسالة «لا يمكن لهذا
    الحقل أن يكون فارغاً null» ويوقف حفظ العميل كله ولو كان البريد
    اختياريًا في الشاشة.

    هنا كل حقل نصي غير مطلوب يقبل `null`، ويُحوَّل `None` إلى `""` قبل
    الحفظ إن كان العمود لا يقبل NULL (وإلا انفجر الحفظ بـIntegrityError)،
    ويقبل `""` إن كان العمود `blank=True`. الحقول المطلوبة في الموديل
    (`blank=False`) لا تُفتح: null عليها يبقى مرفوضًا كما هو.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._null_to_blank = set()
        model = getattr(getattr(self, "Meta", None), "model", None)
        for name, field in self.fields.items():
            if field.read_only or field.required or not isinstance(field, serializers.CharField):
                continue
            model_field = None
            source = getattr(field, "source", None)
            if model is not None and source and source != "*":
                try:
                    model_field = model._meta.get_field(source)
                except Exception:
                    model_field = None
            if model_field is not None and not getattr(model_field, "blank", False):
                # عمود إلزامي في الموديل لكن الحقل غير مطلوب في المسلسل
                # (له قيمة افتراضية): لا نفتح عليه "" — null فقط إن كان
                # العمود نفسه يقبل NULL.
                if getattr(model_field, "null", False):
                    field.allow_null = True
                continue
            field.allow_null = True
            field.allow_blank = True
            if model_field is not None and not getattr(model_field, "null", False):
                self._null_to_blank.add(name)

    def to_internal_value(self, data):
        attrs = super().to_internal_value(data)
        for name in getattr(self, "_null_to_blank", ()):
            if attrs.get(name, serializers.empty) is None:
                attrs[name] = ""
        return attrs


class CompanyScopedRelatedFieldsMixin(OptionalTextFieldsMixin):
    """يضيّق كل حقل مرجعي إلى موديل يحمل company إلى شركة الطلب.

    حدود الشركة (بند 11 + ملحقا 119 حقلًا و76 زوجًا): بلا هذا
    التضييق يقبل المسلسل مفتاح مستند من شركة أخرى لمجرد وجوده،
    فيرتبط مستند شركة بمستند شركة ثانية. التضييق على الاستعلام
    يجعل المفتاح الأجنبي «غير موجود» عند التحقق، وvalidate أدناه
    فحص صريح ثانٍ لأي قيمة وصلت من مسار لا يمر بالاستعلام
    (كائنات متداخلة). بلا طلب في السياق (استدعاء داخلي) لا
    تضييق — الخدمات تفحص الشركة صراحة في مساراتها.

    company_lookups: للحقول التي تشير إلى موديل بلا حقل company نفسه
    (سطور المستندات: بند فاتورة، بند أمر شراء، بند استلام...). القيد
    هنا عبر مسار إلى الشركة: {"invoice_line": "invoice"} يعني أن
    invoice_line يجب أن يكون بندًا في فاتورة تابعة لشركة المستند.
    بلا هذا الخريطة يمرّ بند من شركة أخرى لأنه لا يحمل company_id
    فيُفلت من الفحصين أعلاه (مراجعة أمان SEC-03).
    """

    company_lookups = {}

    # حقول تُفحص شركتها صراحةً في validate() برسالة تسمّي السبب، فلا
    # تُضيَّق بالاستعلام هنا: التضييق يجعل المفتاح «غير موجود» عند التحقق،
    # فيقرأ المستخدم «معرف العنصر غير صالح» بدل «الحساب تابع لشركة أخرى».
    # لا يفتح بابًا: الفحص الصريح يرفض نفس القيم، لكنه يقول السبب.
    company_exempt_fields = ()

    def _company(self):
        # شركة المستند نفسه عند التعديل أولى من شركة الطلب،
        # وسياق company الصريح (تحقنه بعض الواجهات) قبل الطلب.
        instance = getattr(self, "instance", None)
        company = getattr(instance, "company", None)
        if company is not None:
            return company
        company = self.context.get("company")
        if company is not None:
            return company
        request = self.context.get("request")
        if request is None:
            return None
        if not hasattr(request, "query_params"):
            # طلب Django خام (لا DRF) — شركة المستخدم مباشرة.
            return getattr(getattr(request, "user", None), "company", None)
        from .permissions import company_from_request

        return company_from_request(request)

    def get_fields(self):
        fields = super().get_fields()
        company = self._company()
        if company is None:
            return fields
        exempt = set(self.company_exempt_fields)
        for name, field in fields.items():
            if name in exempt:
                continue
            # حقل مرجعي مفرد، أو متعدد عبر child_relation.
            target = getattr(field, "child_relation", field)
            qs = getattr(target, "queryset", None)
            if qs is None or not hasattr(qs.model, "company"):
                continue
            target.queryset = qs.filter(company=company)
        # حقول السطور: المرجع نفسه بلا company، فالتضييق عبر مساره.
        for name, path in self.company_lookups.items():
            field = fields.get(name)
            if field is None:
                continue
            target = getattr(field, "child_relation", field)
            qs = getattr(target, "queryset", None)
            if qs is None:
                continue
            target.queryset = qs.filter(**{f"{path}__company": company})
        return fields

    def to_internal_value(self, data):
        # حقول غير معروفة تُرفض صراحة بدل إسقاطها بصمت: العميل الذي
        # أرسل قيمة يجب أن يعلم أنها لن تُحفظ.
        #
        # حقول القراءة فقط: كل شاشات الإضافة تعيد إرسال `company` مع
        # الحفظ، ورفضه كان يمنع إنشاء عميل أو مورد أو صنف أصلًا برسالة
        # «company: هذا الحقل للقراءة فقط» — والقيمة المرسلة هي شركة
        # الطلب نفسها. فتُقبل القيمة المطابقة (هي الشركة المحسوبة من
        # الطلب، أو القيمة الحالية عند التعديل) وتُسقَط قبل التحقق،
        # وأي قيمة مختلفة تبقى مرفوضة: لا يحدد عميل شركة غير شركته،
        # ولا يستبدل حقلًا محسوبًا أو محميًا (دور، إقفال، افتراضي).
        if hasattr(data, "keys"):
            # حقول تأكيد الطلب (وسيط core.confirmations يقرأها من
            # الجسم نفسه) ليست حقول مستند — تُقبل وتُحذف هنا بدل
            # رفضها كحقول مجهولة فتكسر إعادة المحاولة المؤكدة.
            meta = {"confirm_negative_treasury", "confirm_budget_overrun"}
            if meta & set(data.keys()):
                data = {k: v for k, v in data.items() if k not in meta}
            errors = {}
            echoed = set()
            for key in data.keys():
                field = self.fields.get(key)
                if field is None:
                    errors[key] = "حقل غير معروف."
                elif field.read_only and key != "id":
                    if self._read_only_echo(key, field, data.get(key)):
                        echoed.add(key)
                    else:
                        errors[key] = "هذا الحقل للقراءة فقط ولا يُقبل عند الإدخال."
            if errors:
                raise serializers.ValidationError(errors)
            if echoed:
                data = {k: v for k, v in data.items() if k not in echoed}
        return super().to_internal_value(data)

    @staticmethod
    def _same_value(sent, current):
        """تساوٍ متسامح بين قيمة أرسلها العميل وقيمة الخادم."""
        if sent is None or current is None:
            return sent is None and current is None
        if isinstance(sent, (list, tuple)) or isinstance(current, (list, tuple)):
            sent_list = list(sent) if isinstance(sent, (list, tuple)) else [sent]
            current_list = list(current) if isinstance(current, (list, tuple)) else [current]
            if len(sent_list) != len(current_list):
                return False
            return all(CompanyScopedRelatedFieldsMixin._same_value(a, b) for a, b in zip(sent_list, current_list))
        if sent == current:
            return True
        try:
            from decimal import Decimal, InvalidOperation

            return Decimal(str(sent).strip()) == Decimal(str(current).strip())
        except (InvalidOperation, TypeError, ValueError):
            return str(sent).strip() == str(current).strip()

    def _read_only_echo(self, key, field, value):
        """هل القيمة المرسلة لحقل للقراءة فقط هي القيمة نفسها؟

        `company` تُقارن بالشركة المحسوبة من الطلب أو المستند؛ وغيرها
        يُقارن بالقيمة الحالية عند التعديل. الحقل الفارغ (None أو "")
        ليس محاولة كتابة، ويُقبل ويُسقَط.
        """
        if value is None or value == "":
            return True
        if key == "company":
            company = self._company()
            return company is not None and str(value).strip() == str(company.pk)
        instance = getattr(self, "instance", None)
        if instance is None:
            return False
        try:
            if isinstance(field, serializers.SerializerMethodField):
                current = field.to_representation(instance)
            else:
                current = field.get_attribute(instance)
        except Exception:
            return False
        return self._same_value(value, current)

    def run_validation(self, data=serializers.empty):
        # run_validation لا validate: مسلسلات كثيرة تعرّف validate
        # خاصة بها فتتجاوز فحص المزيج لو كان فيها.
        attrs = super().run_validation(data)
        company = self._company()
        if company is None:
            return attrs
        for name, value in attrs.items():
            values = value if isinstance(value, (list, tuple)) else [value]
            for item in values:
                item_company_id = getattr(item, "company_id", None)
                if item_company_id is not None and item_company_id != company.pk:
                    raise serializers.ValidationError({name: "هذا المرجع تابع لشركة أخرى."})
        # حقول السطور: فحص ثانٍ صريح بعد التضييق، لمسار لا يمر بالاستعلام.
        for name, path in self.company_lookups.items():
            if name not in attrs:
                continue
            value = attrs[name]
            values = value if isinstance(value, (list, tuple)) else [value]
            for item in values:
                owner = item
                for part in path.split("__"):
                    owner = getattr(owner, part, None)
                    if owner is None:
                        break
                # المسار يشير إلى المستند الأب، والشركة على المستند نفسه.
                owner = getattr(owner, "company", None) if owner is not None else None
                owner_pk = getattr(owner, "pk", None)
                if owner_pk is not None and owner_pk != company.pk:
                    raise serializers.ValidationError({name: "هذا المرجع تابع لشركة أخرى."})
        return attrs


class CurrencySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = Currency
        fields = ["id", "code", "name_ar", "name_en", "symbol"]


class CompanySerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    currency_code = serializers.CharField(source="currency.code", read_only=True)

    class Meta:
        model = Company
        fields = [
            "id",
            "name",
            "name_en",
            "tax_number",
            "phone",
            "email",
            "address",
            "currency",
            "currency_code",
            "country",
            # شهر بداية السنة المالية: يُقرأ في شاشة الشركة ويُرسل مع الإنشاء
            # لبناء أول سنة مالية على الشهر الصحيح.
            "fiscal_year_start_month",
            "activities",
            "prevent_self_approval",
            "sales_invoice_approval_required",
            "manual_journal_approval_threshold",
            # بند ٣٢: مفتاح ترحيل الشيكات المؤجلة يُرجَع في إعدادات
            # الشركة حتى تعرضه الشاشة (الواجهة لدى وكيل آخر).
            "post_dated_cheques_enabled",
            "default_cost_method",
            "require_cost_center_on_expense",
            "block_over_budget_expense",
            # بند ٣٢: مفتاح الشيكات الصادرة المؤجلة كان في الموديل وحده، فلا
            # سبيل لتفعيله من الشاشة. يُعرض ويُكتب كبقية إعدادات الشركة.
            "post_dated_cheques_enabled",
            "insurance_wage_policy",
            "insurance_review_month",
            # بند ١٣: حساب الرسوم الجمركية العابرة — يُربط افتراضيًا عند
            # تفعيل الاستيراد، ويُغيَّر من هنا.
            "customs_transit_account",
            "logo",
            "created_at",
        ]
        # «الأنشطة» ليست إعدادًا حرًا: تفعيلها يمرّ من مسار تفعيل النشاط
        # (يفحص الترخيص والبلد ويفعّل الموديولات واعتماداتها). كتابتها من
        # PATCH الشركة كانت تفتح نشاطًا بلا ترخيص وبلا موديولات، وتقبل
        # قيمة نشاط غير معروفة.
        read_only_fields = ["id", "created_at", "logo", "activities"]

    def validate(self, attrs):
        self._reject_direct_activities_write()
        self._validate_self_approval(attrs)
        self._validate_frozen_base_settings(attrs)
        self._validate_default_cost_method(attrs)
        return attrs

    def _reject_direct_activities_write(self):
        raw = getattr(self, "initial_data", None) or {}
        if "activities" not in raw:
            return
        incoming = raw.get("activities")
        current = list(getattr(self.instance, "activities", None) or [])
        if incoming == current:
            return
        raise serializers.ValidationError(
            {
                "activities": (
                    "الأنشطة تُفعَّل من مسار تفعيل النشاط (يفحص الترخيص والبلد ويفعّل موديولات "
                    "النشاط واعتماداتها)، ولا تُكتب مباشرة على بيانات الشركة."
                )
            }
        )

    def _validate_default_cost_method(self, attrs):
        """طريقة التقييم الافتراضية للشركة لا تتغير وأمامها مخزون وارث لها.

        الصنف بلا طريقة خاصة يورث طريقة الشركة لحظة كل حركة، فتغييرها
        يعيد تقييم رصيده القائم بالطريقة الجديدة بلا قيد مقابل في 1200:
        صنف على افتراضي FIFO ومخزونه 10×100 قيمته 1,000، ويصير 100 لو
        صار الافتراضي STD بتكلفة معيارية 10 (بند ٢/٦). الأصناف ذات
        الطريقة الخاصة لا تتأثر، فيكفي تعديلها أولًا إن أردت التغيير.
        """
        instance = self.instance
        if instance is None or instance.pk is None or "default_cost_method" not in attrs:
            return
        if attrs["default_cost_method"] == instance.default_cost_method:
            return
        from django.db.models import Q

        from retail.models import Product, Stock, StockCostLayer

        inherited = Product.objects.filter(company=instance).filter(Q(cost_method__isnull=True) | Q(cost_method=""))
        has_stock = (
            Stock.objects.filter(product__in=inherited).exclude(quantity=0).exists()
            or StockCostLayer.objects.filter(product__in=inherited, quantity__gt=0).exists()
        )
        if has_stock:
            raise serializers.ValidationError(
                {
                    "default_cost_method": (
                        "لا يمكن تغيير طريقة التقييم الافتراضية وأمامها أصناف بلا طريقة خاصة لها مخزون قائم — "
                        "دفتر مخزونها بُني بالطريقة الحالية وقيمته هي رصيد 1200. "
                        "اضبط طريقة الصنف صراحةً أو صفّر مخزونه أولًا."
                    )
                }
            )

    def _validate_frozen_base_settings(self, attrs):
        """العملة الأساسية وبلد الشركة يتجمّدان بعد بدء العمل بالشركة.

        العملة: كل قيد مرحّل محفوظ بعملة الشركة وقت ترحيله؛ تغييرها بعد ذلك
        يعيد تسمية دفاتر الشركة كلها بصمت — التقارير وإعادة التقييم تقرأ
        العملة الجديدة، والفواتير القديمة تصير «أجنبية» بسعر 1 بلا سعر صرف
        مسجّل. فالتجميد عند أول قيد مرحّل.

        البلد: أشدّ — يُقفل بأول بيانات حقيقية (قيد، مستند، طرف، موظف،
        مرتبات، إقفال)، لا بالقيود المرحّلة وحدها. الأرقام المرجعية
        (أكواد الضريبة، نسب الخصم، التأمينات، الدليل) تُبذر من حزمة البلد
        وقت الإعداد، فتبديله بعد أي بيانات يخلط قاعدتين في دفاتر واحدة.
        """
        instance = self.instance
        if instance is None or instance.pk is None:
            return
        if "country" in attrs and attrs["country"] != instance.country:
            from .services import country_change_blocked_message, first_country_change_blocker

            blocker = first_country_change_blocker(instance)
            if blocker:
                raise serializers.ValidationError({"country": country_change_blocked_message(blocker)})
        currency_changed = False
        if "currency" in attrs:
            new_currency = attrs["currency"]
            if getattr(new_currency, "pk", None) != instance.currency_id:
                currency_changed = True
        if not currency_changed:
            return
        from accounting.models import JournalEntry

        if JournalEntry.objects.filter(company=instance, status=JournalEntry.Status.POSTED).exists():
            raise serializers.ValidationError(
                {"currency": "لا يمكن تغييره بعد وجود قيود مرحّلة — يحتاج معالجة محاسبية لا تعديل إعداد."}
            )

    def update(self, instance, validated_data):
        """حفظ تعديل الشركة، وتبديل البيانات المرجعية إن تغيّر البلد.

        التغيير مسموح فقط لشركة بلا بيانات (الحارس في validate)، وعندها
        تُبنى الأكواد والنسب والدليل من حزمة البلد الجديد بدل أن تبقى
        بيانات البلد القديم بجواره.
        """
        old_country = instance.country
        company = super().update(instance, validated_data)
        if company.country != old_country:
            from .services import refresh_country_reference_data

            refresh_country_reference_data(company)
        return company

    def _validate_self_approval(self, attrs):
        """«منع اعتماد المنشئ لمستنده»: يغيّره مدير الشركة لشركته، أو المشرف العام.

        الحارس في assert_not_self_approval يقرأ الإعداد من قاعدة البيانات
        لحظة الاعتماد، فمن يكتبه يستطيع اعتماد مستنده بنفسه. لذلك يبقى
        التغيير محصورًا في الشركة نفسها: الاستعلام محدود بشركة المستخدم،
        والتغيير يُسجَّل في سجل التدقيق بالقيمة القديمة والجديدة والفاعل
        (perform_update في core/views.py) — فإضعاف الضابط حادثة تُقرأ وحدها.

        قرار أحمد (١٣/١٢/٢٠٢٦): مدير الشركة يغيّره لشركته. قبل ذلك كان
        المشرف العام وحده يملكه، فشركة بمحاسب واحد لا تستطيع ترحيل أي
        مستند (كل اعتماد يرفضه assert_not_self_approval) بلا تدخل مدير
        النظام — وهو إعداد شركة لا إعداد نظام.
        """
        touched = [key for key in ("prevent_self_approval", "manual_journal_approval_threshold") if key in attrs]
        if not touched:
            return attrs
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if user is not None and getattr(user, "is_superuser", False):
            return attrs
        if (
            self.instance is not None
            and user is not None
            and getattr(user, "company_id", None) is not None
            and user.company_id == self.instance.pk
        ):
            # مدير الشركة على شركته: مسموح، ويُسجَّل في التدقيق.
            return attrs
        if "prevent_self_approval" in attrs:
            new_value = bool(attrs["prevent_self_approval"])
            if self.instance is None:
                # الإنشاء: لا يُنشأ إعداد معطَّل إلا من مشرف عام.
                allowed = new_value
            else:
                # التعديل: إرسال القيمة نفسها ليس تغييرًا فلا يُرفض.
                allowed = new_value == self.instance.prevent_self_approval
            if not allowed:
                raise PermissionDenied(
                    "تغيير إعداد «منع اعتماد المنشئ لمستنده» متاح لمدير الشركة على شركته وللمشرف العام؛"
                )
        if "manual_journal_approval_threshold" in attrs and self.instance is not None:
            # نفس حارس prevent_self_approval: رفع حد اعتماد القيد اليدوي
            # لمليون يُلغي الضابط، فلا يغيّره إلا مدير الشركة على شركته
            # (ويُسجَّل في التدقيق) أو المشرف العام.
            new_threshold = Decimal(str(attrs["manual_journal_approval_threshold"]))
            if new_threshold != self.instance.manual_journal_approval_threshold:
                raise PermissionDenied("تغيير «حد اعتماد القيد اليدوي» متاح لمدير الشركة على شركته وللمشرف العام؛")
        return attrs


class BranchSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = Branch
        fields = ["id", "company", "name", "address", "phone", "is_main"]
        read_only_fields = ["company"]


class UserLookupSerializer(serializers.ModelSerializer):
    """قراءة خفيفة للمستخدمين: الهوية والاسم فقط.

    تُستخدم في القوائم التي تحتاج اختيار مستخدم (مثل فلتر سجل التدقيق)
    لمن لا يملك core:manage، فلا تصل بيانات حساب أحد (بريد، هاتف،
    دور، فرع، حالة) لمن لا يدير المستخدمين.
    """

    class Meta:
        model = User
        fields = ["id", "username", "first_name", "last_name"]
        read_only_fields = fields


class UserSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    company_name = serializers.CharField(source="company.name", read_only=True)
    mfa_enrolled = serializers.SerializerMethodField()
    mfa_enrollment_required = serializers.SerializerMethodField()
    assigned_roles = serializers.SerializerMethodField()
    is_owner = serializers.SerializerMethodField()

    def get_is_owner(self, obj) -> bool:
        """هل هذا حساب مالك الشركة؟ (المشرف العام يُعدّ مالكًا أيضًا.)

        الواجهة تستخدمه لتعطيل أزرار التفعيل — والخادم هو الحكم في كل حال.
        """
        if getattr(obj, "is_superuser", False):
            return True
        from .permissions import company_owner_id

        return company_owner_id(obj.company) == obj.pk

    def get_assigned_roles(self, obj) -> list[dict]:
        """الأدوار المسندة فعلًا (UserRole) — لا حقل User.role القديم.

        حقل role تسمية قديمة؛ الشاشة تعرض الأدوار المسندة حتى يظهر الدور
        المخصص باسمه لا ككود في حقل قديم.
        """
        return [{"code": ur.role.code, "name_ar": ur.role.name_ar} for ur in obj.user_roles.all()]

    def get_mfa_enrolled(self, obj) -> bool:
        """هل فعّل صاحب البطاقة المصادقة الثنائية؟ (حالة فقط، لا سر ولا رموز)"""
        from .mfa import is_enrolled

        return is_enrolled(obj)

    def get_mfa_enrollment_required(self, obj) -> bool:
        """هل هو مشرف عام لم يسجل جهازه بعد؟ (تعرض الواجهة شاشة التسجيل)"""
        from .mfa import enrollment_required

        return enrollment_required(obj)

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "first_name",
            "last_name",
            "email",
            "email_verified",
            "pending_email",
            "pending_email_requested_at",
            "phone",
            "role",
            "assigned_roles",
            "company",
            "company_name",
            "branch",
            "theme",
            "is_active",
            "is_superuser",
            "is_owner",
            "must_change_password",
            "mfa_enrolled",
            "mfa_enrollment_required",
        ]
        # role للقراءة فقط: تغيير دور مستخدم يمر بإسناد الأدوار
        # (permissions.UserRole) المحمي، لا بتعديل بطاقة المستخدم.
        read_only_fields = [
            "id",
            "company",
            "role",
            "assigned_roles",
            "is_superuser",
            "email_verified",
            "pending_email",
            "pending_email_requested_at",
            "must_change_password",
        ]

    def to_internal_value(self, data):
        # الواجهة تعيد إرسال نموذج المستخدم كاملًا ومعه الدور الحالي؛
        # القيمة المطابقة للدور الحالي تُسقط هنا بصمت فيبقى التعديل
        # يعمل، وأي قيمة مختلفة يرفضها فحص الحقول للقراءة فقط في
        # CompanyScopedRelatedFieldsMixin برسالة صريحة.
        instance = getattr(self, "instance", None)
        if instance is not None and hasattr(data, "keys") and "role" in data:
            if str(data.get("role") or "") == instance.role:
                data = {k: v for k, v in data.items() if k != "role"}
        return super().to_internal_value(data)

    def update(self, instance, validated_data):
        """تعديل البريد لا يُطبَّق مباشرة حتى من المدير.

        البريد الجديد يمر بنفس مسار المستخدم: يُحفظ معلّقًا ويُرسل إليه
        رابط تحقق، ويبقى القديم هو الفعّال. فلا يستطيع من يملك جلسة إدارة
        (أو مدير أخطأ في الكتابة) أن يحوّل البريد ثم يستقبل رابط الاستعادة.
        """
        new_email = validated_data.pop("email", None)
        user = super().update(instance, validated_data)
        if new_email is not None and normalize_email(new_email) != normalize_email(user.email):
            request = self.context.get("request")
            actor = getattr(request, "user", None)
            try:
                request_email_change(user, new_email, actor=actor, request=request)
            except EmailChangeError as exc:
                raise serializers.ValidationError({"email": exc.message}) from None
        return user


def assert_user_branch_within_actor(actor, company, branch, *, target=None):
    """حارس فرع المستخدم في بطاقة المستخدم: نفس شروط إجراء set-branch.

    مدير فرع (بلا branch:all) لا ينقل مستخدمًا إلى فرع آخر ولا إلى «بلا
    فرع» (وهو إسناد عام يفتح كل الفروع)، ولا يغيّر فرعه هو — وإلا صار
    `PATCH /api/users/{id}/` طريقًا لتجاوز حارس مبدّل الفروع.
    """
    from rest_framework.exceptions import PermissionDenied

    from .permissions import can_view_all_branches

    if actor is None or not getattr(actor, "is_authenticated", False):
        return
    if getattr(actor, "is_superuser", False) or can_view_all_branches(actor, company):
        return
    if target is not None and getattr(target, "pk", None) == actor.pk:
        raise PermissionDenied("لا يمكنك تغيير فرعك — يغيّره مدير الشركة.")
    if branch is None:
        raise PermissionDenied("إسناد مستخدم بلا فرع يحتاج صلاحية كل الفروع (branch:all).")
    if branch.pk != getattr(actor, "branch_id", None):
        raise PermissionDenied("لا يمكنك إسناد مستخدم إلى فرع خارج فرعك.")


class UserCreateSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    # الطول والمدققات كلها في password_errors (سياسة واحدة لكل مسارات
    # تعيين كلمة المرور) — لا فحص طول منفصل هنا يفوت مدققات Django.
    password = serializers.CharField(write_only=True)
    # كود الدور: دور الشركة (افتراضي أو مخصص) لا قائمة الأدوار القديمة
    # المحصورة في حقل User.role، فالفحص على جدول الأدوار في validate.
    role = serializers.CharField(required=False, allow_blank=True, max_length=32)

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "first_name",
            "last_name",
            "email",
            "phone",
            "role",
            "company",
            "branch",
            "password",
        ]
        read_only_fields = ["company"]

    def validate(self, attrs):
        # إنشاء مستخدم بدور = منح صلاحيات: لا يمر إلا لحامل
        # permissions:manage، وبصلاحيات لا تتجاوز صلاحيات المُنشئ في
        # شركته — وإلا صار إنشاء مستخدم بدور admin باب تصعيد.
        attrs = super().validate(attrs)
        # كلمة المرور الجديدة تُفحص بمدققات Django فوق الحد الأدنى القديم
        # (6 أحرف)، على كائن المستخدم الجديد نفسه لفحص التشابه مع اسمه.
        errors = password_errors(
            attrs.get("password"),
            user=User(
                username=attrs.get("username") or "",
                first_name=attrs.get("first_name") or "",
                last_name=attrs.get("last_name") or "",
                email=attrs.get("email") or "",
            ),
        )
        if errors:
            raise serializers.ValidationError({"password": errors})
        # الحارس يعمل دائمًا: كان مشروطًا بوجود حقل الفرع في الطلب، فحذف
        # الحقل يُنشئ مستخدمًا بلا فرع (إسناد عام يفتح كل الفروع) بلا أي
        # فحص من مدير فرع — تجاوز كامل لمبدّل الفروع.
        actor = getattr(self.context.get("request"), "user", None)
        assert_user_branch_within_actor(actor, self._company(), attrs.get("branch"))
        # البريد فريد على مستوى النظام لا الشركة: الدخول واستعادة كلمة
        # المرور بالبريد على مستوى النظام، فتكراره يجعل الاستعادة تصل
        # لحساب عشوائي من بين الحسابات المتشابهة.
        email = (attrs.get("email") or "").strip()
        if email:
            from .email_change import email_in_use

            if email_in_use(email):
                raise serializers.ValidationError(
                    {"email": "هذا البريد مستخدم في حساب آخر — البريد فريد على مستوى النظام كله."}
                )
        role_code = attrs.get("role")
        if not role_code:
            return attrs
        from rest_framework.exceptions import PermissionDenied

        from permissions.models import Role
        from permissions.services import get_user_permissions, role_permission_codes, user_has_permission

        request = self.context.get("request")
        creator = getattr(request, "user", None)
        company = self._company()
        if company is None:
            raise PermissionDenied("لا توجد شركة نشطة لإنشاء المستخدم فيها.")
        if not user_has_permission(creator, company, "permissions", "manage"):
            raise PermissionDenied("إنشاء مستخدم بدور يتطلب صلاحية إدارة الصلاحيات (permissions:manage).")
        # الدور المطلوب دور حقيقي في الشركة (افتراضي أو مخصص)، لا مجرد كود
        # يُحفظ في حقل User.role: الصلاحيات تأتي من الإسناد الذي يُنشأ في create.
        role = Role.objects.filter(company=company, code=role_code).first()
        if role is None:
            raise serializers.ValidationError({"role": "الدور غير موجود في هذه الشركة — أنشئه من شاشة الصلاحيات أولًا."})
        extra = sorted(role_permission_codes(role) - get_user_permissions(creator, company))
        if extra:
            raise PermissionDenied(f"لا يمكن إنشاء مستخدم بدور يملك صلاحيات لا تملكها: {'، '.join(extra)}.")
        self._role_to_assign = role
        self._creator = creator
        return attrs

    def create(self, validated_data):
        password = validated_data.pop("password")
        user = User(**validated_data)
        user.set_password(password)
        # كلمة المرور وضعها المدير: يغيّرها الموظف بنفسه عند أول دخول.
        user.must_change_password = True
        # حقل User.role القديم تسمية فقط: يحمل أكواد الأدوار الافتراضية،
        # وأي كود مخصص يُترك على أضيق قيمة (viewer) لأن الصلاحيات من الإسناد
        # لا من هذا الحقل (وإلا سقط المستخدم على احتياطي لا يمثّل دوره).
        if user.role not in User.Role.values:
            user.role = User.Role.VIEWER
        try:
            # نقطة حفظ داخلية: سباق اسم مستخدم مكرر (طلبان متزامنان
            # يمرّان فحص التفرّد معًا) يرفع IntegrityError — يُترجم 400
            # برسالة مفهومة بدل 500، والمعاملة الخارجية تبقى سليمة.
            with transaction.atomic():
                user.save()
        except IntegrityError:
            raise serializers.ValidationError({"username": "اسم المستخدم مستخدم بالفعل — اختر اسمًا آخر."}) from None
        role = getattr(self, "_role_to_assign", None)
        if role is not None:
            # الإسناد هو ما يمنح الصلاحيات فعلًا؛ بدونه كان الدور المخصص
            # يُحفظ على المستخدم ولا يُسند له شيء (فلا صلاحيات).
            from permissions.services import PermissionEscalation, assign_role

            try:
                assign_role(user, role, user.company, user.branch, actor=getattr(self, "_creator", None))
            except PermissionEscalation as exc:
                raise PermissionDenied(str(exc)) from None
        return user


class FiscalYearSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    closing_entry_number = serializers.CharField(source="closing_entry.number", read_only=True)

    class Meta:
        model = FiscalYear
        fields = [
            "id",
            "company",
            "name",
            "start_date",
            "end_date",
            "is_closed",
            "closing_entry",
            "closing_entry_number",
        ]
        # is_closed للقراءة فقط: الإقفال/إعادة الفتح عبر إجراءيهما
        # فقط (قيد إقفال + قفل)، لا بقلب العلم مباشرة.
        read_only_fields = ["company", "is_closed", "closing_entry", "closing_entry_number"]

    def validate(self, attrs):
        # N-02: منع تداخل السنوات المالية للشركة (تحقق النموذج).
        from django.core.exceptions import ValidationError as DjangoValidationError

        from .permissions import company_from_request

        instance = self.instance or FiscalYear()
        if "name" in attrs:
            company = self._company()
            duplicate = (
                FiscalYear.objects.filter(company=company, name=attrs["name"]) if company else FiscalYear.objects.none()
            )
            if self.instance is not None:
                duplicate = duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():
                raise serializers.ValidationError(
                    {"name": "يوجد سنة مالية بنفس الاسم في هذه الشركة — اختر اسمًا مختلفًا."}
                )
        for field in ("name", "start_date", "end_date"):
            if field in attrs:
                setattr(instance, field, attrs[field])
        if not instance.company_id:
            request = self.context.get("request")
            company = company_from_request(request) if request is not None else None
            if company is not None:
                instance.company = company
        try:
            instance.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
        # CR-03: تعديل حدود السنة لا يترك قيودًا مرحّلة خارجها ولا يمسّ
        # فترة مقفلة — وإلا خرجت قيود من نطاق الإقفال والتقارير بصمت.
        if self.instance is not None and self.instance.pk:
            from .services import fiscal_year_date_change_blockers

            blockers = fiscal_year_date_change_blockers(
                self.instance,
                attrs.get("start_date", self.instance.start_date),
                attrs.get("end_date", self.instance.end_date),
            )
            if blockers:
                raise serializers.ValidationError({"detail": " ".join(blockers)})
        return attrs


class PeriodSerializer(CompanyScopedRelatedFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = Period
        fields = ["id", "fiscal_year", "name", "start_date", "end_date", "is_closed"]
        read_only_fields = ["is_closed"]

    def validate(self, attrs):
        # N-02: منع تداخل الفترات وخروجها عن سنتها (تحقق النموذج).
        from django.core.exceptions import ValidationError as DjangoValidationError

        instance = self.instance or Period()
        for field in ("fiscal_year", "name", "start_date", "end_date"):
            if field in attrs:
                setattr(instance, field, attrs[field])
        try:
            instance.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
        # CR-03: تعديل حدود السنة لا يترك قيودًا مرحّلة خارجها ولا يمسّ
        # فترة مقفلة — وإلا خرجت قيود من نطاق الإقفال والتقارير بصمت.
        if self.instance is not None and self.instance.pk:
            from .services import fiscal_year_date_change_blockers

            blockers = fiscal_year_date_change_blockers(
                self.instance,
                attrs.get("start_date", self.instance.start_date),
                attrs.get("end_date", self.instance.end_date),
            )
            if blockers:
                raise serializers.ValidationError({"detail": " ".join(blockers)})
        return attrs
