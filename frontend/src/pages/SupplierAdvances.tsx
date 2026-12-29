import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import { apiGet, apiPost, apiPostNoBody, companyIdOf, fmtMoney, type SupplierAdvance } from "../api";
import { useAuth } from "../auth";
import { hasAnyPerm, usePermissions } from "../permissions";
import { DOCUMENT_STATUS_AR, labelOf } from "../labels";
import { Card, DataTable, ErrorBox, Loading, PageHeader, StatusBadge, useLoad, type BadgeTone, CreateLink } from "../components/ui";
import { today, useLookups } from "./commercial";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { RowActions } from "../components/RowActions";
import {
  LedgerAccountField,
  UnusedSubAccountsNotice,
  useLedgerTree,
} from "../components/LedgerTreeAccount";
import { SearchSelect } from "../components/SearchSelect";

const STATUS_BADGE: Record<SupplierAdvance["status"], { label: string; tone: BadgeTone }> = {
  OPEN: { label: "مفتوحة", tone: "blue" },
  PARTIALLY_CONSUMED: { label: "مستهلكة جزئيًا", tone: "amber" },
  CONSUMED: { label: "مستهلكة بالكامل", tone: "green" },
  REVERSED: { label: "معكوسة", tone: "red" },
};

/** مفتاح عدم تكرار لدفعة المورد المقدمة (ضغطتان/إعادة إرسال = دفعة واحدة). */
function newAdvanceKey(): string {
  const cryptoObj = globalThis.crypto as Crypto | undefined;
  if (cryptoObj?.randomUUID) return cryptoObj.randomUUID();
  return `sadv-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export default function SupplierAdvancesPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  // دفعات مقدمة للموردين: مشتريات أو شراكات (بديل إضافي).
  const canPost = hasAnyPerm(hasPerm, ["purchasing:post", "partners:post"]);
  const canReverse = hasAnyPerm(hasPerm, ["purchasing:reverse", "partners:reverse"]);
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/purchasing/supplier-advances/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);
  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [statusFilter, setStatusFilter] = useState("");
  const [saving, setSaving] = useState(false);
  // المفتاح يُولَّد مع فتح الشاشة، ويثبت على إعادة الإرسال/الخطأ، ويتبدّل بعد
  // نجاح الحفظ فقط — فدبل-كليك أو retry شبكة لا ينشئ دفعتين ولا حركتي خزينة.
  const [advanceKey, setAdvanceKey] = useState(() => newAdvanceKey());
  const [busyId, setBusyId] = useState<number | null>(null);
  const [supplier, setSupplier] = useState("");
  const [branch, setBranch] = useDefaultBranch();
  const [treasuryAccount, setTreasuryAccount] = useState("");
  const [advanceDate, setAdvanceDate] = useState(today());
  const [amount, setAmount] = useState("");
  const [notes, setNotes] = useState("");
  // حساب الدليل (الدفعة المقدمة) — فارغ = الجذر 1190.
  const [ledgerAccount, setLedgerAccount] = useState("");
  const ledgerTree = useLedgerTree(companyId, "1190");

  const advances = useLoad<SupplierAdvance[]>(
    () => apiGet<SupplierAdvance[]>(`/purchasing/supplier-advances/?company=${companyId ?? ""}`),
    [companyId],
  );
  const refresh = async () => {
    advances.setData(await apiGet<SupplierAdvance[]>(`/purchasing/supplier-advances/?company=${companyId ?? ""}`));
  };
  // تصفية القائمة في الواجهة (بحث برقم الدفعة/المورّد + حالة) — نفس شريط
  // الفلاتر الموحّد في باقي القوائم.
  const advanceRows = (advances.data ?? []).filter((a) => {
    if (statusFilter && a.status !== statusFilter) return false;
    const needle = debouncedSearch.trim();
    if (!needle) return true;
    return [a.number, a.supplier_name, a.ledger_account_code]
      .filter(Boolean)
      .some((value) => String(value).includes(needle));
  });

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!supplier) return setFormError("اختر المورّد.");
    if (!branch) return setFormError("اختر الفرع.");
    if (!treasuryAccount) return setFormError("اختر حساب الخزينة / البنك.");
    if (!(Number(amount) > 0)) return setFormError("أدخل مبلغًا صحيحًا أكبر من صفر.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<SupplierAdvance>("/purchasing/supplier-advances/", {
        company: companyId,
        branch: branch ? Number(branch) : null,
        supplier: supplier ? Number(supplier) : null,
        treasury_account: treasuryAccount ? Number(treasuryAccount) : null,
        advance_date: advanceDate,
        amount: Number(amount),
        notes: notes || undefined,
        ledger_account: ledgerAccount ? Number(ledgerAccount) : null,
        idempotency_key: advanceKey,
      });
      // دفعة جديدة بعد النجاح: مفتاح جديد، فلا يُعاد استخدام مفتاح محفوظ.
      setAdvanceKey(newAdvanceKey());
      setAmount("");
      setNotes("");
      await refresh();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/purchasing/supplier-advances");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ الدفعة المقدمة");
    } finally {
      setSaving(false);
    }
  };

  const reverseAdvance = async (adv: SupplierAdvance) => {
    if (!window.confirm(`عكس الدفعة المقدمة ${adv.number ?? adv.id}؟ سيُردّ المبلغ إلى الخزينة.`)) return;
    setActionError(null);
    setBusyId(adv.id);
    try {
      await apiPostNoBody<SupplierAdvance>(`/purchasing/supplier-advances/${adv.id}/reverse/`);
      await refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر عكس الدفعة المقدمة");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "دفعة مقدمة جديدة" : "الدفعات المقدمة للموردين"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "مبالغ مدفوعة قبل الفاتورة — أصل (1190) يُستهلك تلقائيًا عند ترحيل فاتورة الشراء"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/purchasing/supplier-advances">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && canPost && (
        <Card title="بيانات الدفعة">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <SearchSelect
                label="المورّد"
                required
                value={supplier}
                onChange={setSupplier}
                emptyLabel={null}
                placeholder="اكتب الاسم أو الموبايل"
                options={(lookups.suppliers.data ?? []).map((s) => ({
                  value: String(s.id),
                  label: s.name,
                  extra: [s.phone, s.tax_number].filter(Boolean).join(" "),
                }))}
              />
              <label className="field">
                <span>الفرع *</span>
                <select value={branch} onChange={(e) => setBranch(e.target.value)} required>
                  <option value="">— اختر الفرع —</option>
                  {(lookups.branches.data ?? []).map((b) => (
                    <option key={b.id} value={String(b.id)}>{b.name}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>حساب الخزينة / البنك *</span>
                <select value={treasuryAccount} onChange={(e) => setTreasuryAccount(e.target.value)} required>
                  <option value="">— اختر الحساب —</option>
                  {(lookups.treasury.data ?? []).map((t) => (
                    <option key={t.id} value={String(t.id)}>{t.name} ({t.kind})</option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={advanceDate} onChange={(v) => setAdvanceDate(v)} required />
              </label>
              <label className="field">
                <span>المبلغ *</span>
                <input type="number" step="0.01" min="0" value={amount} onChange={(e) => setAmount(e.target.value)} required />
              </label>
              <LedgerAccountField
                label="حساب الدليل (الدفعة المقدمة)"
                value={ledgerAccount}
                onChange={setLedgerAccount}
                accounts={ledgerTree.data ?? []}
                hint="فارغ = الجذر 1190."
              />
              <label className="field">
                <span>ملاحظات</span>
                <input value={notes} onChange={(e) => setNotes(e.target.value)} />
              </label>
            </div>
            <p className="muted small">تُسجَّل مدينًا على دفعات مقدمة للموردين (1190)، ولا تخفض ذمم المورّد حتى تأتي الفاتورة.</p>
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ الدفعة المقدمة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/purchasing/supplier-advances">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}
      {!isNew && (
        <>
      <Card title="قائمة الدفعات المقدمة">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/purchasing/supplier-advances/new">+ دفعة مقدمة جديدة</CreateLink>
        </div>
        <ErrorBox message={actionError} />
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الدفعة أو اسم المورّد…"
          statusOptions={[
            { value: "OPEN", label: "مفتوحة" },
            { value: "PARTIALLY_CONSUMED", label: "مستهلكة جزئيًا" },
            { value: "CONSUMED", label: "مستهلكة بالكامل" },
            { value: "REVERSED", label: "معكوسة" },
          ]}
          status={statusFilter}
          onStatusChange={setStatusFilter}
          count={advanceRows.length}
          onClear={() => {
            setSearch("");
            setStatusFilter("");
          }}
        />
        <UnusedSubAccountsNotice
          accounts={ledgerTree.data ?? []}
          usedIds={(advances.data ?? []).map((a) => a.ledger_account)}
        />
        {advances.loading ? (
          <Loading />
        ) : advances.error ? (
          <ErrorBox message={advances.error} />
        ) : advanceRows.length === 0 ? (
          <EmptyState
            title={
              search.trim() || statusFilter
                ? "لا نتائج مطابقة للبحث."
                : "لا توجد دفعات مقدمة بعد."
            }
          />
        ) : (
          <DataTable<SupplierAdvance>
            tableClassName="table--mobile-cards"
            rows={advanceRows}
            rowKey={(adv) => adv.id}
            columns={[
              {
                key: "number",
                header: "الرقم",
                width: "8.5rem",
                className: "nowrap",
                render: (adv) => adv.number ?? adv.id,
              },
              {
                key: "advance_date",
                header: "التاريخ",
                date: true,
                render: (adv) => fmtDateDMY(adv.advance_date),
              },
              {
                key: "supplier",
                header: "المورّد",
                emphasis: "name",
                render: (adv) => adv.supplier_name ?? "—",
                secondary: (adv) => (
                  <>
                    خزينة: {adv.treasury_account_name ?? "—"} · دليل:{" "}
                    <span dir="ltr">{adv.ledger_account_code ?? adv.ledger_account_name ?? "—"}</span>
                  </>
                ),
              },
              {
                key: "amount",
                header: "المبلغ",
                numeric: true,
                render: (adv) => fmtMoney(adv.amount),
              },
              {
                key: "consumed",
                header: "المستهلك / المتبقي",
                numeric: true,
                render: (adv) => (
                  <>
                    {fmtMoney(adv.consumed_amount)}
                    <div className="muted small">{fmtMoney(adv.remaining_amount)}</div>
                  </>
                ),
              },
              {
                key: "status",
                header: "الحالة",
                render: (adv) => {
                  // حالة غير معروفة في خريطة الشاشة: تُعرض من خريطة التسميات
                  // العربية الموحّدة قبل القيمة الإنجليزية الخام (كانت تطلع POSTED).
                  const badge =
                    STATUS_BADGE[adv.status] ??
                    { label: labelOf(DOCUMENT_STATUS_AR, adv.status), tone: "grey" as BadgeTone };
                  return <StatusBadge tone={badge.tone}>{badge.label}</StatusBadge>;
                },
              },
              {
                key: "actions",
                header: "إجراءات",
                render: (adv) => (
                  <RowActions
                    primary={
                      canReverse && adv.status !== "REVERSED" && Number(adv.consumed_amount) === 0 ? (
                        <Button variant="outline-secondary" size="sm" type="button" disabled={busyId === adv.id} onClick={() => reverseAdvance(adv)}>
                          عكس الدفعة
                        </Button>
                      ) : null
                    }
                  />
                ),
              },
            ]}
          />
        )}
      </Card>
        </>
      )}
    </div>
  );
}
