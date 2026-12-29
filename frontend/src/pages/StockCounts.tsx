// الجرد الفعلي (الحزمة ب): إنشاء جلسة ← بدء (لقطة الكميات الدفترية،
// العدّ أعمى: العادّ لا يرى الكمية الدفترية) ← إدخال المعدود ←
// مراجعة الفروق ← اعتماد يرحّل تسوية مخزون عبر المسار القائم.
import { useState, type FormEvent } from "react";
import { useDefaultBranch } from "../hooks/useDefaultBranch";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  companyIdOf,
  type ProductBatch,
  type StockCountSession,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../components/ui";
import { DocumentHistoryPanel } from "../components/DocumentHistory";
import { ListFilters, useDebouncedValue } from "../components/ListFilters";
import { statusAr, today, useDocAction, useLookups } from "./commercial";
import { fmtDateDMY } from "../dates";
import { DateInput } from "../components/DateInput";
import { Button } from "../components/Button";
import { EmptyState } from "../components/EmptyState";
import { RowActions } from "../components/RowActions";
import { JournalEntryCard, JournalInlineLink } from "../components/JournalEntryCard";
import { DocStatusBadge } from "./procurement/status";
import { SearchSelect } from "../components/SearchSelect";

interface CountDraft {
  product: string;
  batch: string;
}

export default function StockCountsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("retail:create");
  const canPost = hasPerm("retail:post");
  const canApprove = hasPerm("retail:approve");
  // إلغاء جلسة الجرد يمر على retail:edit في الخادم لا على اعتماد/ترحيل.
  const canEdit = hasPerm("retail:edit");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/retail/stock-counts/new"));
  const navigate = useNavigate();
  const lookups = useLookups(companyId);

  const [formError, setFormError] = useState<string | null>(null);
  // كارت القيد المفتوح من عمود «التسوية».
  const [journalFor, setJournalFor] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [branch, setBranch] = useDefaultBranch();
  const [countDate, setCountDate] = useState(today());
  // بند ٢٣: جرد مخزن بعينه — اختياري. فاضي = جرد الفرع كله كما كان.
  const [warehouse, setWarehouse] = useState("");
  const [notes, setNotes] = useState("");
  const [items, setItems] = useState<CountDraft[]>([{ product: "", batch: "" }]);

  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search);
  const [status, setStatus] = useState("");
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [countInputs, setCountInputs] = useState<Record<number, string>>({});
  const [actionError, setActionError] = useState<string | null>(null);
  // نافذة الاعتماد: سبب اختياري يوضّح للتدقيق لماذا اعتُمد فرق الجرد.
  const [approveFor, setApproveFor] = useState<StockCountSession | null>(null);
  // عكس جلسة معتمدة: يرجّع التسوية الناتجة وأرصدة التشغيلات معًا.
  const [reverseFor, setReverseFor] = useState<StockCountSession | null>(null);
  const [reverseReason, setReverseReason] = useState("");
  const [reversing, setReversing] = useState(false);
  const [approveReason, setApproveReason] = useState("");
  const [approving, setApproving] = useState(false);

  const listUrl = () => {
    const q = new URLSearchParams({ company: String(companyId ?? "") });
    if (debouncedSearch) q.set("search", debouncedSearch);
    if (status) q.set("status", status);
    return `/retail/stock-counts/?${q.toString()}`;
  };
  const list = useLoad<StockCountSession[]>(() => apiGet<StockCountSession[]>(listUrl()), [
    companyId,
    debouncedSearch,
    status,
  ], listUrl());
  const reload = async () => {
    list.setData(await apiGet<StockCountSession[]>(listUrl()));
  };
  const actions = useDocAction("/retail/stock-counts", reload);
  const batches = useLoad<ProductBatch[]>(
    () => apiGet<ProductBatch[]>(`/retail/batches/?company=${companyId}`),
    [companyId],
  );
  // مخازن فرع الجلسة وحدها: الخادم يرفض مخزنًا من فرع آخر، فلا نعرضه أصلًا.
  const warehouses = useLoad<{ id: number; name: string }[]>(
    () =>
      branch
        ? apiGet<{ id: number; name: string }[]>(
            `/warehouses/warehouses/?company=${companyId}&branch=${branch}`,
          )
        : Promise.resolve([] as { id: number; name: string }[]),
    [companyId, branch],
  );

  const setItem = (i: number, patch: Partial<CountDraft>) =>
    setItems((prev) => prev.map((it, idx) => (idx === i ? { ...it, ...patch } : it)));

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!branch) return setFormError("اختر الفرع.");
    const valid = items.filter((it) => it.product);
    if (valid.length === 0) return setFormError("أضف منتجًا واحدًا على الأقل.");
    const missingBatch = valid.some((it) => {
      const product = (lookups.products.data ?? []).find((p) => String(p.id) === it.product);
      return product?.tracking_mode === "BATCH" && !it.batch;
    });
    if (missingBatch)
      return setFormError("المنتج متتبع بالتشغيلة — حدّد التشغيلة في بند الجرد.");
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<StockCountSession>("/retail/stock-counts/", {
        company: companyId,
        branch: branch ? Number(branch) : null,
        count_date: countDate,
        warehouse: warehouse ? Number(warehouse) : null,
        notes: notes || undefined,
        products: valid.map((it) => ({
          product: Number(it.product),
          batch: it.batch ? Number(it.batch) : null,
        })),
      });
      setItems([{ product: "", batch: "" }]);
      setNotes("");
      setWarehouse("");
      await reload();
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/retail/stock-counts");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إنشاء الجلسة");
    } finally {
      setSaving(false);
    }
  };

  const submitCounts = async (session: StockCountSession) => {
    // السطر الذي لم يُدخل له عدّ لا يُرسل: الفراغ كان يصبح صفرًا فيُحفظ
    // عجزًا حقيقيًا في الجرد (FE-07). الصفر المدخل صراحةً يبقى صفرًا.
    const counts = (session.lines ?? [])
      .map((l) => {
        const raw = String(countInputs[l.id] ?? "").trim();
        return { line_id: l.id, counted_quantity: raw === "" ? NaN : Number(raw) };
      })
      .filter((c) => Number.isFinite(c.counted_quantity) && c.counted_quantity >= 0);
    if (counts.length === 0) {
      setActionError("أدخل كمية معدودة واحدة على الأقل.");
      return;
    }
    setActionError(null);
    try {
      await apiPost(`/retail/stock-counts/${session.id}/submit-count/`, { counts });
      await reload();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر حفظ العدّ");
    }
  };

  const approve = async () => {
    if (!approveFor) return;
    setActionError(null);
    setApproving(true);
    try {
      // السبب اختياري: الباك اند يسجّله في التدقيق ويضعه ملاحظات على التسوية.
      const reason = approveReason.trim();
      await apiPost(`/retail/stock-counts/${approveFor.id}/approve/`, reason ? { reason } : {});
      setApproveFor(null);
      setApproveReason("");
      await reload();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر الاعتماد");
    } finally {
      setApproving(false);
    }
  };

  const reverse = async () => {
    if (!reverseFor) return;
    if (!reverseReason.trim()) {
      setActionError("سبب عكس الجرد مطلوب.");
      return;
    }
    setActionError(null);
    setReversing(true);
    try {
      await apiPost(`/retail/stock-counts/${reverseFor.id}/reverse/`, {
        reason: reverseReason.trim(),
      });
      setReverseFor(null);
      setReverseReason("");
      await reload();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر عكس الجرد");
    } finally {
      setReversing(false);
    }
  };

  const productName = (id: number) =>
    (lookups.products.data ?? []).find((p) => p.id === id)?.name ?? String(id);

  return (
    <div>
      <PageHeader
        title={isNew ? "جلسة جرد جديدة" : "الجرد الفعلي"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "جلسة جرد أعمى: العادّ لا يرى الكمية الدفترية أثناء العدّ، ثم مراجعة الفروق واعتمادها كتسوية مخزون"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/retail/stock-counts">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات الجلسة">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>الفرع *</span>
                <select value={branch} onChange={(e) => setBranch(e.target.value)} required>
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
                <DateInput value={countDate} onChange={(v) => setCountDate(v)} required />
              </label>
              <label className="field">
                <span>المخزن (اختياري)</span>
                <select
                  value={warehouse}
                  onChange={(e) => setWarehouse(e.target.value)}
                  aria-describedby="stock-count-warehouse-hint"
                >
                  <option value="">— كل مخازن الفرع —</option>
                  {(warehouses.data ?? []).map((w) => (
                    <option key={w.id} value={String(w.id)}>
                      {w.name}
                    </option>
                  ))}
                </select>
                <small className="muted" id="stock-count-warehouse-hint">
                  اختر مخزنًا لجرد هذا المخزن وحده؛ اتركه فاضيًا لجرد الفرع كله.
                </small>
              </label>
              <label className="field">
                <span>ملاحظات</span>
                <input value={notes} onChange={(e) => setNotes(e.target.value)} />
              </label>
            </div>
            <h3 className="sub-title">المنتجات المراد جردها</h3>
            {items.map((it, i) => (
              <div key={i} className="line-row">
                <SearchSelect
                  bare
                  ariaLabel="المنتج"
                  value={it.product}
                  onChange={(v) => setItem(i, { product: v, batch: "" })}
                  emptyLabel="— اختر المنتج —"
                  placeholder="اسم الصنف أو كوده"
                  options={(lookups.products.data ?? []).map((p) => ({
                    value: String(p.id),
                    label: p.name,
                    code: p.sku,
                  }))}
                />
                {(() => {
                  const product = (lookups.products.data ?? []).find(
                    (p) => String(p.id) === it.product,
                  );
                  return product?.tracking_mode === "BATCH" ? (
                    <select value={it.batch} required onChange={(e) => setItem(i, { batch: e.target.value })}>
                      <option value="">— اختر التشغيلة * —</option>
                      {(batches.data ?? [])
                        .filter((b) => String(b.product) === it.product)
                        .map((b) => (
                          <option key={b.id} value={String(b.id)}>
                            {b.batch_number} (تنتهي {fmtDateDMY(b.expiry_date)})
                          </option>
                        ))}
                    </select>
                  ) : null;
                })()}
                <Button variant="primary" size="sm" type="button" onClick={() => setItems((p) => [...p, { product: "", batch: "" }])}
                >
                  +
                </Button>
              </div>
            ))}
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "إنشاء الجلسة (مسودة)"}
              </Button>
                <Link className="btn btn-outline-secondary" to="/retail/stock-counts">رجوع للقائمة</Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <>
      <Card title="جلسات الجرد">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/retail/stock-counts/new">+ جديد</CreateLink>
        </div>
        <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الجلسة…"
          statusOptions={[
            { value: "DRAFT", label: "مسودة" },
            { value: "COUNTING", label: "جارٍ العدّ" },
            { value: "REVIEW", label: "بانتظار المراجعة" },
            { value: "APPROVED", label: "معتمدة" },
            { value: "CANCELLED", label: "ملغاة" },
          ]}
          status={status}
          onStatusChange={setStatus}
          count={(list.data ?? []).length}
          onClear={() => {
            setSearch("");
            setStatus("");
          }}
        />
        <ErrorBox message={actions.error} />
        <ErrorBox message={actionError} />
        {list.loading ? (
          <Loading />
        ) : list.error ? (
          <ErrorBox message={list.error} />
        ) : (list.data ?? []).length === 0 ? (
          <EmptyState title="لا توجد جلسات جرد بعد." />
        ) : (
          <DataTable
            tableClassName="table--mobile-cards"
            rowKey={(s) => s.id}
            emptyMessage="لا توجد جلسات جرد بعد."
            columns={[
              { key: "number", header: "الرقم", width: "8rem", render: (s) => s.number ?? s.id },
              { key: "date", header: "التاريخ", width: "7rem", render: (s) => fmtDateDMY(s.count_date) },
              { key: "branch", header: "الفرع", text: true, render: (s) => s.branch_name ?? "—" },
              {
                key: "status",
                header: "الحالة",
                width: "8rem",
                render: (s) => <DocStatusBadge status={s.status} label={statusAr(s.status)} />,
              },
              {
                key: "lines",
                header: "البنود",
                align: "end",
                width: "5.5rem",
                render: (s) => (s.lines ?? []).length,
              },
              {
                key: "adjustment",
                header: "التسوية",
                width: "9rem",
                render: (s) =>
                  s.adjustment ? (
                    <>
                      <Link
                        to={`/retail/adjustments?search=${encodeURIComponent(
                          s.adjustment_number ?? String(s.adjustment),
                        )}`}
                      >
                        {s.adjustment_number ?? s.adjustment}
                      </Link>
                      {s.adjustment_status ? (
                        <span className="muted small"> — {statusAr(s.adjustment_status)}</span>
                      ) : null}
                      {s.adjustment_journal_entry ? (
                        <div>
                          <JournalInlineLink
                            onClick={() => setJournalFor(Number(s.adjustment_journal_entry))}
                          />
                        </div>
                      ) : null}
                    </>
                  ) : (
                    "—"
                  ),
              },
              {
                key: "actions",
                header: "إجراءات",
                width: "12rem",
                render: (s) => (
                  <RowActions
                    primary={
                      <>
                        {s.status === "DRAFT" && canPost && (
                          <Button
                            variant="outline-primary"
                            size="sm"
                            type="button"
                            disabled={actions.busy(s.id, "start")}
                            onClick={() => actions.act(s.id, "start")}
                          >
                            بدء العدّ
                          </Button>
                        )}
                        {s.status === "REVIEW" && canApprove && (
                          <Button
                            variant="outline-primary"
                            size="sm"
                            type="button"
                            onClick={() => {
                              setApproveFor(s);
                              setApproveReason("");
                              setActionError(null);
                            }}
                          >
                            اعتماد وترحيل الفروق
                          </Button>
                        )}
                        {s.status === "APPROVED" && canApprove && (
                          <Button
                            variant="outline-danger"
                            size="sm"
                            type="button"
                            onClick={() => {
                              setReverseFor(s);
                              setReverseReason("");
                              setActionError(null);
                            }}
                          >
                            عكس الجرد
                          </Button>
                        )}
                        {(s.status === "DRAFT" || s.status === "COUNTING" || s.status === "REVIEW") &&
                          canEdit && (
                            <Button
                              variant="outline-danger"
                              size="sm"
                              type="button"
                              disabled={actions.busy(s.id, "cancel")}
                              onClick={() => actions.act(s.id, "cancel")}
                            >
                              إلغاء
                            </Button>
                          )}
                      </>
                    }
                  >
                    <Button
                      variant="outline-secondary"
                      size="sm"
                      type="button"
                      onClick={() => setExpandedId(expandedId === s.id ? null : s.id)}
                    >
                      {expandedId === s.id ? "إخفاء التفاصيل" : "التفاصيل"}
                    </Button>
                  </RowActions>
                ),
              },
            ]}
            rows={list.data ?? []}
            renderDetailRow={(s) =>
              expandedId === s.id ? (
                <>
                  <DataTable
                    tableClassName="table--mobile-cards"
                    rowKey={(l) => l.id}
                    searchable={false}
                    columns={[
                      {
                        key: "product",
                        header: "المنتج",
                        text: true,
                        render: (l) => l.product_name ?? productName(l.product),
                      },
                      { key: "batch", header: "التشغيلة", width: "7rem", render: (l) => l.batch_number ?? "—" },
                      {
                        key: "system",
                        header: "الكمية الدفترية",
                        align: "end",
                        width: "8.5rem",
                        render: (l) =>
                          s.status === "COUNTING" ? "— (عدّ أعمى)" : (l.system_quantity ?? "—"),
                      },
                      {
                        key: "counted",
                        header: "الكمية المعدودة",
                        align: "end",
                        width: "9rem",
                        render: (l) =>
                          s.status === "COUNTING" ? (
                            <input
                              type="number"
                              step="0.001"
                              min="0"
                              value={countInputs[l.id] ?? ""}
                              onChange={(e) =>
                                setCountInputs((prev) => ({ ...prev, [l.id]: e.target.value }))
                              }
                            />
                          ) : (
                            (l.counted_quantity ?? "—")
                          ),
                      },
                      {
                        key: "difference",
                        header: "الفرق",
                        align: "end",
                        width: "7rem",
                        render: (l) => (s.status === "COUNTING" ? "—" : (l.difference ?? "—")),
                      },
                    ]}
                    rows={s.lines ?? []}
                  />
                  {s.status === "COUNTING" && (
                    <div className="form-actions">
                      <Button variant="primary" type="button" onClick={() => submitCounts(s)}>
                        حفظ العدّ ونقل للمراجعة
                      </Button>
                    </div>
                  )}
                  {s.status === "APPROVED" && s.adjustment && (
                    <p className="muted small">
                      رُحّلت الفروق في تسوية مخزون رقم{" "}
                      <Link
                        to={`/retail/adjustments?search=${encodeURIComponent(
                          s.adjustment_number ?? String(s.adjustment),
                        )}`}
                      >
                        {s.adjustment_number ?? s.adjustment}
                      </Link>
                      {" — "}حالة التسوية المرتبطة: {statusAr(s.adjustment_status)}
                    </p>
                  )}
                  {s.status === "REVERSED" && (
                    <p className="muted small">
                      جلسة معكوسة: التسوية الناتجة وأرصدة التشغيلات رجعت لحالة ما قبل الاعتماد.
                    </p>
                  )}
                  {/* تاب السجل: أحداث الجلسة من سجل التدقيق نفسه (بلا سجلات
                      مكررة) بنفس جدول سطر-لكل-عملية المستخدم في كل المستندات. */}
                  <DocumentHistoryPanel
                    endpoint={`/retail/stock-counts/${s.id}/history/`}
                    title={`سجل الجرد ${s.number ?? s.id}`}
                  />
                </>
              ) : null
            }
          />
        )}
      </Card>
      <p className="muted small">
        أثناء العدّ تُقفل منتجات الجلسة في الفرع عن التسويات اليدوية الأخرى حتى الاعتماد أو الإلغاء.
      </p>

      {reverseFor && (
        <div className="erp-modal-backdrop" onClick={() => !reversing && setReverseFor(null)}>
          <div
            className="erp-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="reverse-count-title"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="erp-modal-head">
              <div>
                <h2 id="reverse-count-title">عكس جلسة الجرد</h2>
                <p className="muted small">
                  جلسة {reverseFor.number} — تُعكس التسوية رقم {reverseFor.adjustment_number ?? reverseFor.adjustment} وترجع أرصدة التشغيلات معها.
                </p>
              </div>
            </div>
            <form
              className="form-col"
              onSubmit={(e) => {
                e.preventDefault();
                void reverse();
              }}
            >
              <label className="field">
                <span>سبب العكس (إلزامي)</span>
                <textarea
                  value={reverseReason}
                  onChange={(e) => setReverseReason(e.target.value)}
                  rows={3}
                  maxLength={500}
                  placeholder="مثال: عدّ خاطئ على التشغيلة أُعيد جردها من جديد"
                />
              </label>
              <ErrorBox message={actionError} />
              <div className="erp-modal-actions">
                <Button variant="primary" type="submit" disabled={reversing}>
                  {reversing ? "جارٍ العكس…" : "عكس الجرد"}
                </Button>
                <Button variant="primary" type="button" disabled={reversing} onClick={() => setReverseFor(null)}
                >
                  إلغاء
                </Button>
              </div>
            </form>
          </div>
        </div>
      )}
      {approveFor && (
        <div className="erp-modal-backdrop" onClick={() => !approving && setApproveFor(null)}>
          <div
            className="erp-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="approve-count-title"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="erp-modal-head">
              <div>
                <h2 id="approve-count-title">اعتماد الجرد وترحيل الفروق</h2>
                <p className="muted small">
                  جلسة {approveFor.number} — سيُرحَّل فرق الجرد كتسوية مخزون.
                </p>
              </div>
            </div>
            <form
              className="form-col"
              onSubmit={(e) => {
                e.preventDefault();
                void approve();
              }}
            >
              <label className="field">
                <span>سبب الاعتماد (اختياري)</span>
                <textarea
                  value={approveReason}
                  onChange={(e) => setApproveReason(e.target.value)}
                  rows={3}
                  maxLength={500}
                  placeholder="مثال: فروق ناتجة عن جرد فعلي بعد إعادة ترتيب المخزن"
                />
              </label>
              <ErrorBox message={actionError} />
              <div className="erp-modal-actions">
                <Button variant="primary" type="submit" disabled={approving}>
                  {approving ? "جارٍ الاعتماد…" : "اعتماد وترحيل"}
                </Button>
                <Button variant="primary" type="button" disabled={approving} onClick={() => setApproveFor(null)}
                >
                  إلغاء
                </Button>
              </div>
            </form>
          </div>
        </div>
      )}
        </>
      )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد تسوية الجرد" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}
