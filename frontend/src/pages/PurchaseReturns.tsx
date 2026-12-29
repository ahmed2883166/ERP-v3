import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type PurchaseInvoice,
  type PurchaseReturn,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../components/ui";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import {
  draftLineError,
  emptyPricedLine,
  formatQty,
  linesSummary,
  PricedLinesEditor,
  today,
  useDocAction,
  useLookups,
  type PricedLineDraft,
} from "./commercial";
import { PrintDocumentButton } from "../components/PrintDocumentButton";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { DocumentHistoryPanel } from "../components/DocumentHistory";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { RowActions } from "../components/RowActions";
import { JournalEntryCard, JournalInlineLink } from "../components/JournalEntryCard";
import { ProcStatusBadge } from "./procurement/status";

const STATUS_OPTIONS = [
  { value: "DRAFT", label: "مسودة" },
  { value: "POSTED", label: "مرحّلة" },
  { value: "REVERSED", label: "معكوسة" },
];

export default function PurchaseReturnsPage() {
  const [historyDoc, setHistoryDoc] = useState<{ id: number; number?: string | null; display_number?: string | null } | null>(null);
  // كارت القيد المفتوح من عمود «رقم القيد».
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("purchasing:create");
  const canPost = hasPerm("purchasing:post");
  const canReverse = hasPerm("purchasing:reverse");
  const showActions = canPost || canReverse;
  const companyId = companyIdOf(user);
  // شاشتان مستقلتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/purchasing/returns/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [supplier, setSupplier] = useState("");
  const [branch, setBranch] = useDefaultBranch();
  const [returnDate, setReturnDate] = useState(today());
  const [purchaseInvoice, setPurchaseInvoice] = useState("");
  const [notes, setNotes] = useState("");
  const [lines, setLines] = useState<PricedLineDraft[]>([emptyPricedLine()]);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState("");
  // «إخفاء المعكوس» افتراضيًا (طلب أحمد ٢٨/١٢): القوايم تبقى نضيفة،
  // والمستخدم يظهر المعكوس لما يحتاجه بدل ما يلاقيه مخلوطًا بالشغّال.
  const [hideReversed, setHideReversed] = useState(true);
  const isReversedRow = (value?: string | null) => String(value ?? "").toUpperCase() === "REVERSED";
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (status) q.set("status", status);
    if (dateFrom) q.set("date_from", dateFrom);
    if (dateTo) q.set("date_to", dateTo);
    return `/purchasing/returns/?${q.toString()}`;
  };
  const returns = useLoad<PurchaseReturn[]>(
    () => apiGet<PurchaseReturn[]>(listUrl()),
    [companyId, debouncedSearch, status, dateFrom, dateTo],
  );
  const invoices = useLoad<PurchaseInvoice[]>(
    () =>
      apiGet<PurchaseInvoice[]>(`/purchasing/invoices/?company=${companyId}`),
    [companyId],
  );
  const reload = async () => {
    returns.setData(await apiGet<PurchaseReturn[]>(listUrl()));
  };
  const actions = useDocAction("/purchasing/returns", reload);

  // (١٧ ديسمبر ٢٠٢٦) الحل الجذري يحتاج `returned_quantity` على سطر الفاتورة
  // من الباك إند؛ هنا نحسبها من المرتجعات المرحّلة المحمّلة في الشاشة، وقد
  // ينقص الحساب مرتجعًا قديمًا خارج نطاق الفلتر الحالي.
  // الكمية المرتجعة فعلًا لكل سطر، من المرتجعات المرحّلة المحمّلة — البند
  // يُعبّأ بالمتبقي لا بكامل كمية الفاتورة.
  const returnedByInvoiceLine = (invoiceId: string): Map<number, number> => {
    const map = new Map<number, number>();
    for (const r of returns.data ?? []) {
      if (String(r.purchase_invoice ?? "") !== invoiceId) continue;
      if (r.status && r.status !== "POSTED") continue;
      for (const l of r.lines ?? []) {
        if (!l.invoice_line) continue;
        map.set(
          l.invoice_line,
          (map.get(l.invoice_line) ?? 0) + Number(l.quantity),
        );
      }
    }
    return map;
  };

  const pickInvoice = (invoiceId: string) => {
    setPurchaseInvoice(invoiceId);
    if (!invoiceId) return;
    const inv = (invoices.data ?? []).find((x) => String(x.id) === invoiceId);
    if (!inv) return;
    setSupplier(String(inv.supplier ?? ""));
    // فرع المرتجع = فرع فاتورة الشراء (الباك-إند يرفض غيره)، فيُختار تلقائيًا.
    if (inv.branch) setBranch(String(inv.branch));
    const returned = returnedByInvoiceLine(invoiceId);
    setLines(
      (inv.lines ?? [])
        .map((l) => ({
          l,
          remaining: Number(l.quantity) - (returned.get(l.id ?? -1) ?? 0),
        }))
        .filter(({ remaining }) => remaining > 0)
        .map(({ l, remaining }) => ({
          product: String(l.product),
          quantity: remaining,
          unit_price: Number(l.unit_cost),
          tax_rate: Number(l.tax_rate),
          discount_amount: 0,
          link: l.id ?? null,
          linkLabel: `${l.product_name ?? ""} — متبقي ${formatQty(remaining)} من ${formatQty(Number(l.quantity))}`,
        })),
    );
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    const lineError = draftLineError(lines, { price: true, tax: true });
    if (lineError) return setFormError(lineError);
    const valid = lines.filter((l) => l.product);
    if (!supplier) return setFormError("اختر المورد.");
    if (!branch) return setFormError("اختر الفرع.");
    if (valid.length === 0)
      return setFormError("أضف سطرًا واحدًا على الأقل بمنتج وكمية صحيحة.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<PurchaseReturn>("/purchasing/returns/", {
        company: companyId,
        branch: branch ? Number(branch) : null,
        supplier: supplier ? Number(supplier) : null,
        purchase_invoice: purchaseInvoice ? Number(purchaseInvoice) : null,
        return_date: returnDate,
        notes: notes.trim() || null,
        lines: valid.map((l) => ({
          product: Number(l.product),
          invoice_line: l.link ?? null,
          quantity: l.quantity,
          unit_cost: l.unit_price,
          tax_rate: l.tax_rate,
        })),
      });
      setLines([emptyPricedLine()]);
      setPurchaseInvoice("");
      setNotes("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/purchasing/returns");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر حفظ المرتجع");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "مرتجع موردين جديد" : "مرتجعات الموردين"}
        subtitle={
          isNew
            ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
            : "إرجاع بضاعة للموردين وترحيل المرتجع"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/purchasing/returns">
            ← رجوع للقائمة
          </Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات المرتجع">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>فاتورة الشراء (اختياري — يعبئ البنود)</span>
                <select
                  value={purchaseInvoice}
                  onChange={(e) => pickInvoice(e.target.value)}
                >
                  <option value="">— بدون فاتورة —</option>
                  {(invoices.data ?? [])
                    // مسودة أو معكوسة لا يُرتجَع منها شيء.
                    .filter((inv) => inv.status === "POSTED")
                    .map((inv) => (
                      <option key={inv.id} value={String(inv.id)}>
                        {inv.number ?? inv.id} — {inv.supplier_name ?? ""}
                      </option>
                    ))}
                </select>
              </label>
              <label className="field">
                <span>المورد *</span>
                <select
                  value={supplier}
                  onChange={(e) => setSupplier(e.target.value)}
                  required
                >
                  <option value="">— اختر المورد —</option>
                  {(lookups.suppliers.data ?? []).map((s) => (
                    <option key={s.id} value={String(s.id)}>
                      {s.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>الفرع *</span>
                <select
                  value={branch}
                  onChange={(e) => setBranch(e.target.value)}
                  required
                >
                  <option value="">— اختر الفرع —</option>
                  {(lookups.branches.data ?? []).map((b) => (
                    <option key={b.id} value={String(b.id)}>
                      {b.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>التاريخ *</span>
                <DateInput value={returnDate} onChange={(v) => setReturnDate(v)} required />
              </label>
            </div>
            <label className="field">
              <span>ملاحظات</span>
              <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
            </label>
            <h3 className="sub-title">البنود</h3>
            <PricedLinesEditor
              lines={lines}
              onChange={setLines}
              products={lookups.products.data ?? []}
              priceLabel="تكلفة الوحدة"
              saleMode={false}
            />
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ المرتجع"}
              </Button>
              <Link
                className="btn btn-outline-secondary"
                to="/purchasing/returns"
              >
                رجوع للقائمة
              </Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
          <Card title="قائمة المرتجعات">
            <div style={{ marginBottom: "0.75rem" }}>
              <CreateLink className="btn btn-primary" to="/purchasing/returns/new">+ مرتجع جديد</CreateLink>
            </div>
            <ErrorBox message={actions.error} />
            <ListFilters
              search={search}
              onSearchChange={setSearch}
              searchPlaceholder="ابحث برقم المرتجع أو اسم المورد…"
              statusOptions={STATUS_OPTIONS}
              status={status}
              onStatusChange={setStatus}
              hideReversed={hideReversed}
              onHideReversedChange={setHideReversed}
              showDates
              dateFrom={dateFrom}
              dateTo={dateTo}
              onDateFromChange={setDateFrom}
              onDateToChange={setDateTo}
              count={(returns.data ?? []).length}
              onClear={() => {
                setSearch("");
                setStatus("");
                setDateFrom("");
                setDateTo("");
              }}
            />
            {returns.loading ? (
              <Loading />
            ) : returns.error ? (
              <ErrorBox message={returns.error} />
            ) : (returns.data ?? []).length === 0 ? (
              <EmptyState title="لا توجد مرتجعات بعد." />
            ) : (
              <DataTable<PurchaseReturn>
                tableClassName="table--mobile-cards"
                rows={(returns.data ?? []).filter((row) => !(hideReversed && isReversedRow(row.status)))}
                rowKey={(r) => r.id}
                searchable={false}
                columns={[
                  { key: "number", header: "الرقم", render: (r) => r.number ?? r.id },
                  {
                    key: "return_date",
                    header: "التاريخ",
                    date: true,
                    render: (r) => fmtDateDMY(r.return_date),
                  },
                  {
                    key: "supplier",
                    header: "المورد",
                    emphasis: "name",
                    render: (r) => r.supplier_name ?? "—",
                    secondary: (r) => linesSummary(r.lines ?? []),
                  },
                  {
                    key: "status",
                    header: "الحالة",
                    render: (r) => <ProcStatusBadge status={r.status} />,
                  },
                  {
                    key: "total",
                    header: "الإجمالي",
                    numeric: true,
                    render: (r) => fmtMoney(r.total ?? 0),
                  },
                  {
                    key: "journal",
                    header: "رقم القيد",
                    className: "col-code",
                    // رقم القيد كان نصًّا لا يُفتح — صار يفتح الكارت بسطوره.
                    render: (r) =>
                      r.journal_entry ? (
                        <JournalInlineLink
                          number={r.journal_number}
                          onClick={() => setJournalFor(Number(r.journal_entry))}
                        />
                      ) : (
                        "—"
                      ),
                  },
                  {
                    key: "actions",
                    header: "إجراءات",
                    render: (r) => (
                      <RowActions
                        primary={
                          showActions && canPost && r.status === "DRAFT" ? (
                            <Button variant="outline-primary" size="sm" type="button" disabled={actions.busy(r.id)} onClick={() => void actions.act(r.id, "post", r.number)}>
                              ترحيل
                            </Button>
                          ) : (
                            <Button variant="outline-secondary" size="sm" type="button" onClick={() => setHistoryDoc(historyDoc?.id === r.id ? null : r)}>
                              سجل
                            </Button>
                          )
                        }
                      >
                        <PrintDocumentButton docType="purchase_return" id={r.id} />
                        {showActions && canReverse && r.status === "POSTED" && (
                          <Button variant="outline-danger" size="sm" type="button" disabled={actions.busy(r.id)} onClick={() => void actions.act(r.id, "reverse", r.number)}>
                            عكس
                          </Button>
                        )}
                      </RowActions>
                    ),
                  },
                ]}
              />
            )}
          </Card>
        </>
      )}
      {historyDoc && (
        <Card title={`سجل مرتجع الشراء رقم ${historyDoc.number ?? historyDoc.id}`}>
          <DocumentHistoryPanel endpoint={`/purchasing/returns/${historyDoc.id}/history/`} />
          <div className="form-actions">
            <Button variant="outline-secondary" type="button" onClick={() => setHistoryDoc(null)}>
              إغلاق
            </Button>
          </div>
        </Card>
      )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد مرتجع الشراء" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}