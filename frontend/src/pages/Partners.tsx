import { useState, type FormEvent } from "react";
import { ApiFieldError, apiDelete, apiGet, apiPost, apiPut, companyIdOf, fmtMoney, type Partner, type PaymentTerm, type PriceList } from "../api";
import { useCompanyModule } from "../hooks/useCompanyModule";
import { useAuth } from "../auth";
import { oneOfParam, searchParam } from "../deepLink";
import { usePermissions } from "../permissions";
import { DataTable, Card, ErrorBox, Loading, PageHeader, StatusBadge, useLoad } from "../components/ui";
import { SectionTabPanel, SectionTabs } from "../components/SectionTabs";
import { PartnerContacts } from "./partnerContacts";
import { PartnerMerge } from "./partnerMerge";
import { JournalEntryCard, JournalInlineLink } from "../components/JournalEntryCard";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { DateInput } from "../components/DateInput";

const CREDIT_BADGE: Record<string, { label: string; tone: "green" | "amber" | "red" }> = {
  ok: { label: "ضمن الحد", tone: "green" },
  near: { label: "قريب من الحد", tone: "amber" },
  over: { label: "تجاوز الحد", tone: "red" },
};

function PartnerSection({
  title,
  endpoint,
  companyId,
  isCustomer,
  terms,
}: {
  title: string;
  endpoint: string;
  companyId: number;
  isCustomer: boolean;
  terms: PaymentTerm[];
}) {
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("partners:create");
  const canEdit = hasPerm("partners:edit");
  const canDelete = hasPerm("partners:edit");
  // تاب لكل صف مفتوح: «بيانات» أو «جهات الاتصال» (هـ١٥) — بلا صفحة تفاصيل جديدة.
  const [rowTab, setRowTab] = useState<Record<number, "data" | "contacts" | "merge">>({});
  const [name, setName] = useState("");
  // كارت قيد الرصيد الافتتاحي: القيد يُقرأ بمصدره (نوع الافتتاح + معرّف الطرف)
  // فلا حاجة لحقل جديد فى مسلسل الطرف ولا استعلام لكل صف.
  const [openingJournal, setOpeningJournal] = useState<number | null>(null);
  const [phone, setPhone] = useState("");
  const [email, setEmail] = useState("");
  // الرقم الضريبي مطلوب للفاتورة الإلكترونية، والعنوان يظهر في المستندات.
  const [taxNumber, setTaxNumber] = useState("");
  // الرقم القومي/الجواز — عمود «ID» في شيت إقرار القيمة المضافة.
  const [nationalId, setNationalId] = useState("");
  const [address, setAddress] = useState("");
  const [openingBalance, setOpeningBalance] = useState("");
  // تاريخ قيد الرصيد الافتتاحي (M-001): فارغه = اليوم في الخادم. بلا هذا
  // الحقل يقع رصيد الترحيل في تاريخ الحفظ لا في بداية الفترة التي يخصها.
  const [openingDate, setOpeningDate] = useState("");
  const [creditLimit, setCreditLimit] = useState("");
  const [discountPercent, setDiscountPercent] = useState("");
  const [discountFixed, setDiscountFixed] = useState("");
  const [paymentTerm, setPaymentTerm] = useState("");
  // مهلة السداد بالأيام على مستوى الشريك: تسبق شرط السداد وإعداد الشركة.
  const [termsDays, setTermsDays] = useState("");
  // قائمة الأسعار الافتراضية للشريك (بيع للعميل، شراء للمورد). الخادم يرفض
  // النوع الغلط بـ400، فالقائمة المعروضة مقيّدة بنوع الشريك نفسه.
  const [priceList, setPriceList] = useState("");
  const [editingId, setEditingId] = useState<number | null>(null);
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  // تعديل الرصيد الافتتاحي (إجراء مستقل بقيد فرق + سبب) — لا يمر عبر
  // حفظ التعديل العادي، لأن الخلفية ترفض تغيير الرصيد الافتتاحي
  // من PUT/PATCH بخطأ 400.
  const [newOpeningBalance, setNewOpeningBalance] = useState("");
  const [adjustReason, setAdjustReason] = useState("");
  const [adjusting, setAdjusting] = useState(false);

  // فلتر جاهز من رابط البحث العام (Ctrl+K) — قيمة ابتدائية فقط.
  const [search, setSearch] = useState(() => searchParam());
  // سطر تفاصيل تحت الصف للأعمدة الزايدة (بلا تمرير أفقي).
  const [openRows, setOpenRows] = useState<Set<number>>(new Set());
  const toggleRow = (id: number) =>
    setOpenRows((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const debouncedSearch = useDebouncedValue(search);

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId) });
    if (debouncedSearch) q.set("search", debouncedSearch);
    return `${endpoint}?${q.toString()}`;
  };
  const list = useLoad<Partner[]>(
    () => apiGet<Partner[]>(listUrl()),
    [companyId, debouncedSearch],
  );
  const priceListsActive = useCompanyModule(companyId, "price_lists");
  const priceLists = useLoad<PriceList[]>(
    () =>
      priceListsActive ? apiGet<PriceList[]>(
        `/price_lists/price-lists/?company=${companyId}&kind=${
          isCustomer ? "SALE" : "PURCHASE"
        }`,
      ) : Promise.resolve([]),
    [priceListsActive, companyId, isCustomer],
  );

  const termName = (id?: number | null) =>
    terms.find((t) => t.id === id)?.name ?? "—";

  const resetForm = () => {
    setName("");
    setPhone("");
    setEmail("");
    setTaxNumber("");
    setAddress("");
    setOpeningBalance("");
    setOpeningDate("");
    setCreditLimit("");
    setDiscountPercent("");
    setDiscountFixed("");
    setPaymentTerm("");
    setTermsDays("");
    setPriceList("");
    setEditingId(null);
    setNewOpeningBalance("");
    setAdjustReason("");
  };

  const startEdit = (p: Partner) => {
    setEditingId(p.id);
    setName(p.name);
    setPhone(p.phone ?? "");
    setEmail(p.email ?? "");
    setTaxNumber(p.tax_number ?? "");
    setNationalId(p.national_id ?? "");
    setAddress(p.address ?? "");
    setOpeningBalance(p.opening_balance != null ? String(p.opening_balance) : "");
    setOpeningDate("");
    setCreditLimit(p.credit_limit != null ? String(p.credit_limit) : "");
    setDiscountPercent(p.discount_percent != null ? String(p.discount_percent) : "");
    setDiscountFixed(p.discount_fixed != null ? String(p.discount_fixed) : "");
    setPaymentTerm(p.payment_term ? String(p.payment_term) : "");
    setTermsDays(p.payment_terms_days != null ? String(p.payment_terms_days) : "");
    setPriceList(p.price_list ? String(p.price_list) : "");
    setFormError(null);
    setNewOpeningBalance("");
    setAdjustReason("");
  };

  const adjustOpeningBalance = async () => {
    if (!editingId) return;
    if (!newOpeningBalance || !adjustReason.trim()) {
      setFormError("أدخل الرصيد الافتتاحي الجديد وسبب التعديل.");
      return;
    }
    const party = (list.data ?? []).find((p) => p.id === editingId);
    if (
      !window.confirm(
        `تعديل الرصيد الافتتاحي لـ${party?.name ?? "الشريك"} إلى ${fmtMoney(Number(newOpeningBalance) || 0)}` +
          ` (كان ${fmtMoney(party?.opening_balance ?? 0)})؟ التعديل يُسجَّل في سجل التدقيق ويؤثر على أرصدة التقارير.`,
      )
    )
      return;
    setFormError(null);
    setAdjusting(true);
    try {
      await apiPost<Partner>(`${endpoint}${editingId}/adjust-opening-balance/?company=${companyId}`, {
        new_opening_balance: Number(newOpeningBalance),
        reason: adjustReason.trim(),
      });
      resetForm();
      list.setData(await apiGet<Partner[]>(listUrl()));
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر تعديل الرصيد الافتتاحي");
    } finally {
      setAdjusting(false);
    }
  };

  const removePartner = async (p: Partner) => {
    if (!window.confirm(`حذف «${p.name}»؟ لا يمكن حذف شريك له مستندات.`)) return;
    setDeletingId(p.id);
    setFormError(null);
    try {
      await apiDelete(`${endpoint}${p.id}/?company=${companyId}`);
      list.setData(await apiGet<Partner[]>(listUrl()));
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر الحذف");
    } finally {
      setDeletingId(null);
    }
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setFormError(null);
    setSaving(true);
    try {
      // الرصيد الافتتاحي يُرسَل عند الإنشاء فقط؛ في التعديل يُستبعد
      // (undefined يُحذف من JSON) لأن إرساله بقيمة مختلفة ترفضه الخلفية 400،
      // والتعديل الحقيقي عبر إجراء «تعديل الرصيد الافتتاحي» أدناه.
      // حقول الائتمان والخصم للعميل فقط؛ undefined للمورد فلا يُرسل.
      const payload: Record<string, unknown> = {
        company: companyId,
        name,
        phone: phone || null,
        email: email || null,
        tax_number: taxNumber.trim(),
        // الرقم القومي للعميل فقط: المورد لا حقل له في الخادم فيتجاهله،
        // والقيمة تُرسل مفتاحًا صريحًا حتى يراها حارس عقد الشاشات
        // (الـspread الشرطي كان يخفيها عن الحارس).
        national_id: isCustomer ? nationalId.trim() : "",
        address: address.trim(),
        payment_term: paymentTerm ? Number(paymentTerm) : null,
        opening_balance: editingId ? undefined : openingBalance ? Number(openingBalance) : 0,
        opening_date: editingId ? undefined : openingDate || null,
        credit_limit: isCustomer ? (creditLimit ? Number(creditLimit) : 0) : undefined,
        discount_percent: isCustomer ? (discountPercent ? Number(discountPercent) : 0) : undefined,
        discount_fixed: isCustomer ? (discountFixed ? Number(discountFixed) : 0) : undefined,
        payment_terms_days: termsDays === "" ? null : Number(termsDays),
        // قائمة أسعار الشريك: بيع للعميل وشراء للمورد (النوع مضمون من القائمة
        // المعروضة). فارغة = بلا قائمة خاصة.
        ...(priceListsActive ? { price_list: priceList ? Number(priceList) : null } : {}),
        // تأكيد تكرار الاسم: الحفظ الأول لا يؤكّد شيئًا (undefined يُسقط
        // المفتاح من JSON فلا يُرسل أصلًا)، وإعادة الإرسال بعد موافقة
        // المستخدم ترسله true صراحةً.
        confirm_duplicate_name: undefined as boolean | undefined,
      };
      // الرصيد الافتتاحي لا يُرسل عند التعديل: المفتاح يُحذف تمامًا بدل
      // إرسال undefined (اختبار الشاشة يتحقق من غياب المفتاح).
      if (editingId) delete payload.opening_balance;
      if (editingId) delete payload.opening_date;
      if (editingId) {
        await apiPut<Partner>(`${endpoint}${editingId}/?company=${companyId}`, payload);
      } else {
        try {
          await apiPost<Partner>(endpoint, payload);
        } catch (err) {
          const message = err instanceof Error ? err.message : "";
          // الخادم يرفض الاسم المكرر ويطلب confirm_duplicate_name صريحًا؛
          // الشاشة كانت لا ترسله أبدًا فيستحيل إنشاء شريك ثانٍ بنفس الاسم.
          // المطابقة على مسار الحقل (errors.name) لا على نص حر: أي خطأ تحقق
          // آخر بنفس العبارة كان سيعيد الإرسال بتأكيد لم يقصده المستخدم.
          const fieldErrors =
            err instanceof ApiFieldError ? err.fields.name : undefined;
          const nameText = Array.isArray(fieldErrors)
            ? fieldErrors.map(String).join(" ")
            : String(fieldErrors ?? "");
          if (
            !/confirm_duplicate_name/.test(nameText) &&
            !/بنفس الاسم بالفعل/.test(nameText)
          )
            throw err;
          if (
            !window.confirm(
              `${message}\n\nهل هذا شريك مختلف فعلًا وله نفس الاسم؟ سيُحفظ كسجل منفصل.`,
            )
          )
            return;
          await apiPost<Partner>(endpoint, {
            ...payload,
            confirm_duplicate_name: true,
          });
        }
      }
      resetForm();
      list.setData(await apiGet<Partner[]>(listUrl()));
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر الحفظ");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card title={title}>
      {canCreate && (
        <form className="form-grid" onSubmit={submit}>
        <label className="field">
          <span>الاسم *</span>
          <input value={name} onChange={(e) => setName(e.target.value)} required />
        </label>
        <label className="field">
          <span>الهاتف</span>
          <input value={phone} onChange={(e) => setPhone(e.target.value)} />
        </label>
        <label className="field">
          <span>البريد الإلكتروني</span>
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
        </label>
        <label className="field">
          <span>الرقم الضريبي</span>
          <input value={taxNumber} onChange={(e) => setTaxNumber(e.target.value)} dir="ltr" />
        </label>
        {isCustomer && (
          <label className="field">
            <span>الرقم القومي / رقم جواز السفر</span>
            <input
              value={nationalId}
              onChange={(e) => setNationalId(e.target.value)}
              dir="ltr"
              title="مطلوب في شيت إقرار القيمة المضافة لفاتورة المستهلك النهائي"
            />
          </label>
        )}
        <label className="field">
          <span>العنوان</span>
          <input value={address} onChange={(e) => setAddress(e.target.value)} />
        </label>
        <label className="field">
          <span>الرصيد الافتتاحي</span>
          <input
            type="number"
            step="0.01"
            value={openingBalance}
            onChange={(e) => setOpeningBalance(e.target.value)}
            disabled={editingId !== null}
            title={editingId !== null ? "الرصيد الافتتاحي لا يُعدَّل من هنا — استخدم «تعديل الرصيد الافتتاحي» أدناه مع سبب." : undefined}
          />
          {editingId !== null && (
            <small className="muted">للقراءة فقط عند التعديل — غيّره من «تعديل الرصيد الافتتاحي» أدناه.</small>
          )}
        </label>
        <label className="field">
          <span>تاريخ الرصيد الافتتاحي</span>
          <DateInput
            value={openingDate}
            onChange={setOpeningDate}
            disabled={editingId !== null}
            title="تاريخ قيد الرصيد الافتتاحي في الدفاتر. اتركه فارغًا ليُسجَّل بتاريخ اليوم."
          />
          <small className="muted">
            تاريخ قيد الرصيد الافتتاحي — اتركه فارغًا ليُسجَّل بتاريخ اليوم.
          </small>
        </label>
        <label className="field">
          <span>شرط السداد</span>
          <select value={paymentTerm} onChange={(e) => setPaymentTerm(e.target.value)}>
            <option value="">— الافتراضي (نقدي) —</option>
            {terms.map((t) => (
              <option key={t.id} value={String(t.id)}>
                {t.name} ({t.days} يوم){t.is_default ? " — افتراضي" : ""}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>مهلة السداد (أيام) — تتخطى شرط السداد</span>
          <input
            type="number"
            min="0"
            step="1"
            value={termsDays}
            onChange={(e) => setTermsDays(e.target.value)}
            placeholder="اتركه فارغًا لاستخدام إعداد الشركة"
            title="تاريخ استحقاق الفاتورة = تاريخ الفاتورة + هذه المهلة. تُستخدم قبل شرط السداد وقبل مهلة الشركة الافتراضية."
          />
        </label>
        {priceListsActive && <label className="field">
          <span>
            {isCustomer ? "قائمة أسعار البيع" : "قائمة أسعار الشراء"} (اختياري)
          </span>
          <select
            value={priceList}
            onChange={(e) => setPriceList(e.target.value)}
          >
            <option value="">— بلا قائمة خاصة —</option>
            {(priceLists.data ?? []).map((pl) => (
              <option key={pl.id} value={String(pl.id)}>
                {pl.name}
                {pl.is_default ? " (افتراضية)" : ""}
              </option>
            ))}
          </select>
        </label>}
        {isCustomer && (
          <>
            <label className="field">
              <span>حد الائتمان (0 = بلا حد)</span>
              <input type="number" step="0.01" min="0" value={creditLimit} onChange={(e) => setCreditLimit(e.target.value)} />
            </label>
            <label className="field">
              <span>خصم العميل % (يُطبَّق تلقائيًا)</span>
              <input type="number" step="0.01" min="0" max="100" value={discountPercent} onChange={(e) => setDiscountPercent(e.target.value)} />
            </label>
            <label className="field">
              <span>خصم ثابت (إن لم توجد نسبة)</span>
              <input type="number" step="0.01" min="0" value={discountFixed} onChange={(e) => setDiscountFixed(e.target.value)} />
            </label>
          </>
        )}
        <div className="form-actions">
          <Button variant="primary" type="submit" disabled={saving}>
            {saving ? "جارٍ الحفظ…" : editingId ? "حفظ التعديل" : "إضافة"}
          </Button>
          {editingId && (
            <Button variant="outline-secondary" type="button" onClick={resetForm}>
              إلغاء التعديل
            </Button>
          )}
        </div>
        {editingId && canEdit && (
          <div className="form-grid" aria-label="تعديل الرصيد الافتتاحي">
            <label className="field">
              <span>الرصيد الافتتاحي الجديد</span>
              <input
                type="number"
                step="0.01"
                value={newOpeningBalance}
                onChange={(e) => setNewOpeningBalance(e.target.value)}
                placeholder="مثال: 70000"
              />
            </label>
            <label className="field">
              <span>سبب التعديل *</span>
              <input
                value={adjustReason}
                onChange={(e) => setAdjustReason(e.target.value)}
                placeholder="يُحفظ في سجل التدقيق مع قيد الفرق"
              />
            </label>
            <div className="form-actions">
              <Button variant="outline-secondary" type="button" disabled={adjusting || !newOpeningBalance || !adjustReason.trim()} onClick={() => void adjustOpeningBalance()}
              >
                {adjusting ? "جارٍ التعديل…" : "تعديل الرصيد الافتتاحي"}
              </Button>
            </div>
          </div>
        )}
      </form>
      )}
      <ErrorBox message={formError} />
      <ListFilters
        search={search}
        onSearchChange={setSearch}
        searchPlaceholder="ابحث بالاسم أو الهاتف أو البريد…"
        count={(list.data ?? []).length}
        onClear={() => setSearch("")}
      />
      {list.loading ? (
        <Loading />
      ) : list.error ? (
        <ErrorBox message={list.error} />
      ) : (list.data ?? []).length === 0 ? (
        <EmptyState title="لا توجد بيانات بعد." />
      ) : (
        <>
          {/* عمود الإجراءات مثبت وحده (sticky-actions-solo): الجار هنا «الخصم»
              لا «حالة الحد»، وتثبيت عمود أقل أهمية ممنوع، وترتيب الأعمدة لا
              يتغير. الصنف يُضاف فقط حين يوجد عمود إجراءات. */}
          <DataTable
            tableClassName={`table--mobile-cards${canEdit || canDelete ? " sticky-actions-solo table-dense" : ""}`}
            columns={[
              {
                key: "name",
                header: "الاسم",
                emphasis: "name",
                text: true,
                width: "14rem",
                render: (p) => p.name,
                secondary: (p) => (termName(p.payment_term) !== "—" ? termName(p.payment_term) : null),
              },
              {
                key: "opening_balance",
                header: "الرصيد الافتتاحي",
                numeric: true,
                render: (p) => (
                  <>
                    {fmtMoney(p.opening_balance ?? 0)}
                    {Number(p.opening_balance ?? 0) !== 0 ? (
                      <div>
                        <JournalInlineLink onClick={() => setOpeningJournal(p.id)} />
                      </div>
                    ) : null}
                  </>
                ),
              },

              ...(isCustomer
                ? [
                    {
                      key: "credit_limit",
                      header: "حد الائتمان",
                      numeric: true,
                      render: (p: Partner) =>
                        p.credit_limit != null && Number(p.credit_limit) > 0
                          ? fmtMoney(p.credit_limit)
                          : "بلا حد",
                    },
                    {
                      key: "outstanding",
                      header: "المستحق",
                      numeric: true,
                      render: (p: Partner) => fmtMoney(p.outstanding ?? 0),
                    },
                    {
                      key: "credit_status",
                      header: "حالة الحد",
                      width: "7rem",
                      render: (p: Partner) => (
                        <StatusBadge tone={CREDIT_BADGE[p.credit_status ?? "ok"].tone}>
                          {CREDIT_BADGE[p.credit_status ?? "ok"].label}
                        </StatusBadge>
                      ),
                    },
                  ]
                : []),
              ...(canEdit || canDelete
                ? [
                    {
                      key: "actions",
                      header: "إجراءات",
                      render: (p: Partner) => (
                        <>
                          {canEdit && (
                            <Button
                              variant="outline-secondary"
                              size="sm"
                              type="button"
                              onClick={() => startEdit(p)}
                            >
                              تعديل
                            </Button>
                          )}
                          {canDelete && (
                            <Button
                              variant="outline-danger"
                              size="sm"
                              type="button"
                              disabled={deletingId === p.id}
                              onClick={() => void removePartner(p)}
                            >
                              {deletingId === p.id ? "جارٍ…" : "حذف"}
                            </Button>
                          )}
                        </>
                      ),
                    },
                  ]
                : []),
              {
                key: "details",
                header: "",
                width: "3rem",
                render: (p: Partner) => (
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    aria-expanded={openRows.has(p.id)}
                    aria-label={openRows.has(p.id) ? "إخفاء التفاصيل" : "تفاصيل الطرف"}
                    onClick={() => toggleRow(p.id)}
                  >
                    {openRows.has(p.id) ? "▾" : "▸"}
                  </button>
                ),
              },
            ]}
            rows={list.data ?? []}
            rowKey={(p) => p.id}
            renderDetailRow={(p) =>
              openRows.has(p.id) ? (
                <div>
                  <SectionTabs
                    tabs={[
                      { key: "data", label: "بيانات" },
                      { key: "contacts", label: "جهات الاتصال" },
                      { key: "merge", label: "دمج مكرر" },
                    ]}
                    active={rowTab[p.id] ?? "data"}
                    onChange={(tab) => setRowTab((prev) => ({ ...prev, [p.id]: tab }))}
                    idPrefix={`partner-${p.id}`}
                    ariaLabel={`أقسام الطرف ${p.name}`}
                  />
                  <SectionTabPanel tab="data" active={(rowTab[p.id] ?? "data") === "data"} idPrefix={`partner-${p.id}`}>
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(auto-fit, minmax(14rem, 1fr))",
                    gap: "0.35rem 1.5rem",
                  }}
                >
                  <span>
                    <span className="muted">الهاتف: </span>
                    <strong dir="ltr">{p.phone || "—"}</strong>
                  </span>
                  {isCustomer && (
                    <span>
                      <span className="muted">الخصم: </span>
                      <strong className="num">
                        {Number(p.discount_percent ?? 0) > 0
                          ? `${p.discount_percent}%`
                          : Number(p.discount_fixed ?? 0) > 0
                            ? fmtMoney(p.discount_fixed ?? 0)
                            : "—"}
                      </strong>
                    </span>
                  )}
                </div>
                  </SectionTabPanel>
                  <SectionTabPanel tab="merge" active={rowTab[p.id] === "merge"} idPrefix={`partner-${p.id}`}>
                    <PartnerMerge
                      partner={p}
                      isCustomer={isCustomer}
                      companyId={companyId}
                      candidates={list.data ?? []}
                      onMerged={async () => {
                        list.setData(await apiGet<Partner[]>(listUrl()));
                      }}
                    />
                  </SectionTabPanel>
                  <SectionTabPanel tab="contacts" active={rowTab[p.id] === "contacts"} idPrefix={`partner-${p.id}`}>
                    <PartnerContacts
                      partnerId={p.id}
                      isCustomer={isCustomer}
                      companyId={companyId}
                      canEdit={canEdit}
                    />
                  </SectionTabPanel>
                </div>
              ) : null
            }
          />
        </>
      )}
      {openingJournal != null && (
        <JournalEntryCard
          sourceType={
            isCustomer
              ? ["customer_opening", "customer_opening_adjustment"]
              : ["supplier_opening", "supplier_opening_adjustment"]
          }
          sourceId={openingJournal}
          title="قيد الرصيد الافتتاحي"
          onClose={() => setOpeningJournal(null)}
        />
      )}
    </Card>
  );
}

function PaymentTermsCard({ companyId, terms, reload }: {
  companyId: number;
  terms: PaymentTerm[];
  reload: () => Promise<void>;
}) {
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("partners:create");
  const [name, setName] = useState("");
  const [days, setDays] = useState("30");
  const [isDefault, setIsDefault] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSaving(true);
    try {
      await apiPost<PaymentTerm>("/partners/payment-terms/", {
        company: companyId,
        name,
        days: Number(days),
        is_default: isDefault,
      });
      setName("");
      setDays("30");
      setIsDefault(false);
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر الحفظ");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card title="شروط السداد">
      <p className="muted">
        شروط السداد تُحفظ على العميل/المورد، والفاتورة الجديدة تأخذ شرطه
        وتحسب تاريخ استحقاقها منه (المتأخر = تجاوز تاريخ الاستحقاق).
      </p>
      {canCreate && (
        <form className="form-grid" onSubmit={submit}>
          <label className="field">
            <span>الاسم *</span>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="مثال: آجل 45 يومًا" required />
          </label>
          <label className="field">
            <span>الأيام *</span>
            <input type="number" min="0" value={days} onChange={(e) => setDays(e.target.value)} required />
          </label>
          <label className="field">
            <span>افتراضي للشركة</span>
            <input type="checkbox" checked={isDefault} onChange={(e) => setIsDefault(e.target.checked)} />
          </label>
          <div className="form-actions">
            <Button variant="primary" type="submit" disabled={saving}>
              {saving ? "جارٍ الحفظ…" : "إضافة شرط"}
            </Button>
          </div>
        </form>
      )}
      <ErrorBox message={error} />
      <DataTable
        columns={[
          { key: "name", header: "الاسم", text: true, render: (t) => t.name },
          { key: "days", header: "الأيام", width: "6rem", render: (t) => t.days },
          {
            key: "is_default",
            header: "افتراضي",
            width: "6rem",
            render: (t) => (t.is_default ? "نعم" : "—"),
          },
        ]}
        rows={terms}
        rowKey={(t) => t.id}
      />
    </Card>
  );
}

export default function PartnersPage() {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [reloadKey, setReloadKey] = useState(0);
  // تابات منفصلة بدل تكديس الثلاثة في شاشة واحدة: العملاء، الموردون، شروط السداد.
  const [tab, setTab] = useState<"customers" | "suppliers" | "terms">(() =>
    oneOfParam("tab", ["customers", "suppliers", "terms"] as const, "customers"),
  );
  const terms = useLoad<PaymentTerm[]>(
    () => apiGet<PaymentTerm[]>(`/partners/payment-terms/?company=${companyId}`),
    [companyId, reloadKey],
  );
  const reloadTerms = async () => {
    terms.setData(await apiGet<PaymentTerm[]>(`/partners/payment-terms/?company=${companyId}`));
    setReloadKey((k) => k + 1);
  };
  const TABS = [
    { key: "customers", label: "عملاء" },
    { key: "suppliers", label: "موردون" },
    { key: "terms", label: "شروط السداد" },
  ] as const;
  return (
    <div>
      <PageHeader title="العملاء والموردون" subtitle="إدارة بيانات الشركاء التجاريين — خصم العميل، شروط السداد، حد الائتمان" />
      <div className="tabs" role="tablist" aria-label="أقسام الشركاء">
        {TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={tab === t.key}
            className={`tab${tab === t.key ? " active" : ""}`}
            onClick={() => setTab(t.key)}
          >
            {t.label}
          </button>
        ))}
      </div>
      {tab === "terms" && (
        <PaymentTermsCard companyId={companyId ?? 0} terms={terms.data ?? []} reload={reloadTerms} />
      )}
      {tab === "customers" && (
        <PartnerSection title="العملاء" endpoint="/partners/customers/" companyId={companyId ?? 0} isCustomer terms={terms.data ?? []} />
      )}
      {tab === "suppliers" && (
        <PartnerSection title="الموردون" endpoint="/partners/suppliers/" companyId={companyId ?? 0} isCustomer={false} terms={terms.data ?? []} />
      )}
    </div>
  );
}
