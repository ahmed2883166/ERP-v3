// طلبات الاعتماد المالي: بوابة الاعتماد العامة للمستندات التي لا
// اعتماد لها أصلًا (فاتورة شراء / أمر شراء / دفعة مورّد / حركة خزينة /
// شراء أصول) ولتجاوز حد الخصم في فاتورة البيع. المنشئ لا يعتمد طلبه،
// والرفض بسبب مكتوب — نفس نمط اعتماد فواتير المبيعات.
import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  apiGet,
  apiPost,
  apiPostNoBody,
  companyIdOf,
  fmtMoney,
} from "./api";
import { useAuth } from "../../auth";
import { usePermissions } from "../../permissions";
import {
  Card,
  ErrorBox,
  Loading,
  PageHeader,
  StatusBadge,
  DataTable,
  useLoad, CreateLink } from "../../components/ui";
import { Button } from "../../components/Button";
import { EmptyState } from "../../components/EmptyState";

interface ApprovalRequest {
  id: number;
  doc_type: string;
  document_id: number;
  document_number: string;
  requested_amount: string;
  discount_pct: string | null;
  discount_amount: string | null;
  reason: string;
  snapshot: Record<string, unknown>;
  status: string;
  rejection_reason: string;
  requested_by_name: string | null;
  approved_by_name: string | null;
  valid_until: string | null;
  is_expired: boolean;
  created_at: string;
}

const DOC_TYPE_LABELS: Record<string, string> = {
  SALES_INVOICE: "فاتورة بيع",
  PURCHASE_INVOICE: "فاتورة شراء",
  PURCHASE_ORDER: "أمر شراء",
  SUPPLIER_PAYMENT: "دفعة مورّد",
  TREASURY_MOVEMENT: "حركة خزينة",
  TREASURY_TRANSFER: "تحويل خزينة",
  ASSET_PURCHASE: "شراء أصول",
  RESTAURANT_ORDER: "طلب مطعم",
};

const STATUS_BADGE: Record<string, { label: string; tone: "grey" | "blue" | "green" | "amber" | "red" }> = {
  DRAFT: { label: "مسودة", tone: "grey" },
  PENDING: { label: "بانتظار الاعتماد", tone: "amber" },
  APPROVED: { label: "معتمد", tone: "green" },
  REJECTED: { label: "مرفوض", tone: "red" },
};

// نص تأكيد الاعتماد: نوع الطلب ورقمه والمبلغ — فيعرف المعتمِد ما يعتمده
// قبل الضغط على «موافق».
function approveConfirmText(r: ApprovalRequest): string {
  const type = DOC_TYPE_LABELS[r.doc_type] ?? r.doc_type;
  const amount = r.requested_amount
    ? ` بمبلغ ${fmtMoney(r.requested_amount)}`
    : "";
  return `اعتماد ${type} ${r.document_number}${amount}؟`;
}

export function RequestsPage() {
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("approvals:create");
  const canApprove = hasPerm("approvals:approve");
  const companyId = companyIdOf(user);
  // شاشتان: القائمة ومسار الإنشاء.
  const isNew = Boolean(useMatch("/approvals/requests/new"));
  const navigate = useNavigate();

  const [docType, setDocType] = useState("");
  const [documentId, setDocumentId] = useState("");
  const [reason, setReason] = useState("");
  const [requestedAmount, setRequestedAmount] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [typeFilter, setTypeFilter] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [rejectingId, setRejectingId] = useState<number | null>(null);
  const [rejectReason, setRejectReason] = useState("");

  const listUrl =
    `/approvals/requests/?company=${companyId}` +
    (statusFilter ? `&status=${statusFilter}` : "") +
    (typeFilter ? `&doc_type=${typeFilter}` : "");
  const requests = useLoad<ApprovalRequest[]>(
    async () => apiGet<ApprovalRequest[]>(listUrl),
    [companyId, statusFilter, typeFilter, refreshKey],
  );
  const selected = requests.data?.find((r) => r.id === selectedId) ?? null;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!docType || !documentId) {
      setFormError("اختر نوع المستند ورقمه قبل الإرسال.");
      return;
    }
    if (!reason.trim()) {
      setFormError("اكتب سبب طلب الاعتماد.");
      return;
    }
    setFormError(null);
    setSaving(true);
    try {
      await apiPost<ApprovalRequest>("/approvals/requests/", {
        company: companyId,
        doc_type: docType,
        document_id: Number(documentId),
        reason: reason.trim(),
        requested_amount: requestedAmount || undefined,
      });
      setDocType("");
      setDocumentId("");
      setReason("");
      setRequestedAmount("");
      setRefreshKey((k) => k + 1);
      // الشاشتان منفصلتان: بعد الحفظ نرجع للقائمة.
      navigate("/approvals/requests");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إنشاء الطلب");
    } finally {
      setSaving(false);
    }
  };

  const act = async (
    id: number,
    kind: "submit" | "approve" | "reject",
    options?: { body?: unknown; confirmText?: string },
  ) => {
    // S9-03: الاعتماد لا يقع بضغطة واحدة — يُعرض نوع الطلب والمبلغ
    // قبل التنفيذ، والإلغاء يوقف الطلب كأنه لم يُضغط.
    if (options?.confirmText && !window.confirm(options.confirmText)) return;
    setActionError(null);
    try {
      const data =
        kind === "submit" || kind === "approve"
          ? await apiPostNoBody<ApprovalRequest>(
              `/approvals/requests/${id}/${kind}/`,
            )
          : await apiPost<ApprovalRequest>(
              `/approvals/requests/${id}/${kind}/`,
              options?.body ?? {},
            );
      void data;
      setRejectingId(null);
      setRejectReason("");
      setRefreshKey((k) => k + 1);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر تنفيذ الإجراء");
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "طلب اعتماد جديد" : "طلبات الاعتماد المالي"}
        subtitle={isNew ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا" : "بوابة الاعتماد العامة: فاتورة شراء، أمر شراء، دفعة مورّد، حركة خزينة، شراء أصول — وتجاوز حد الخصم في فاتورة البيع. المنشئ لا يعتمد طلبه، والرفض بسبب مكتوب"}
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/approvals/requests">← رجوع للقائمة</Link>
        </div>
      )}
      {isNew && canCreate && (
        <Card title="بيانات الطلب">
          <form onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>نوع المستند</span>
                <select value={docType} onChange={(e) => setDocType(e.target.value)}>
                  <option value="">— اختر —</option>
                  {Object.entries(DOC_TYPE_LABELS).map(([v, l]) => (
                    <option key={v} value={v}>
                      {l}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>معرّف المستند (رقمه الداخلي)</span>
                <input
                  type="number"
                  min="1"
                  value={documentId}
                  onChange={(e) => setDocumentId(e.target.value)}
                  placeholder="مثال: 12"
                />
              </label>
              <label className="field">
                <span>المبلغ المطلوب (فارغ = إجمالي المستند)</span>
                <input
                  type="number"
                  step="0.01"
                  min="0"
                  value={requestedAmount}
                  onChange={(e) => setRequestedAmount(e.target.value)}
                />
              </label>
              <label className="field">
                <span>سبب طلب الاعتماد</span>
                <input
                  type="text"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  placeholder="مثال: خصم 20% لعميل كبير"
                />
              </label>
              <div className="form-actions">
                <Button variant="primary" type="submit" disabled={saving}>
                  {saving ? "جارٍ الحفظ…" : "إنشاء الطلب"}
                </Button>
                <Link className="btn btn-outline-secondary" to="/approvals/requests">رجوع للقائمة</Link>
              </div>
            </div>
            {formError && <ErrorBox message={formError} />}
          </form>
        </Card>
      )}
      {!isNew && (
        <>
      <Card title="الطلبات">
        <div style={{ marginBottom: "0.75rem" }}>
          <CreateLink className="btn btn-primary" to="/approvals/requests/new">+ طلب اعتماد جديد</CreateLink>
        </div>
        <div className="form-grid">
          <label className="field">
            <span>الحالة</span>
            <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
              <option value="">كل الحالات</option>
              {Object.entries(STATUS_BADGE).map(([v, b]) => (
                <option key={v} value={v}>
                  {b.label}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>نوع المستند</span>
            <select value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)}>
              <option value="">كل الأنواع</option>
              {Object.entries(DOC_TYPE_LABELS).map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
          </label>
        </div>
        {actionError && <ErrorBox message={actionError} />}
        {requests.loading ? (
          <Loading />
        ) : requests.error ? (
          <ErrorBox message={requests.error} />
        ) : !requests.data || requests.data.length === 0 ? (
          <EmptyState title="لا توجد طلبات اعتماد بعد." />
        ) : (
          <DataTable
            columns={[
              {
                key: "document",
                header: "المستند",
                className: "nowrap",
                width: "8rem",
                render: (r) => (
                  <button
                    className="btn btn-ghost"
                    type="button"
                    onClick={() => setSelectedId(selectedId === r.id ? null : r.id)}
                  >
                    {r.document_number}
                  </button>
                ),
              },
              {
                key: "doc_type",
                header: "النوع",
                width: "9rem",
                render: (r) => DOC_TYPE_LABELS[r.doc_type] ?? r.doc_type,
              },
              {
                key: "requested_amount",
                header: "المبلغ",
                numeric: true,
                render: (r) => fmtMoney(r.requested_amount),
              },

              {
                key: "status",
                header: "الحالة",
                width: "8.5rem",
                render: (r) => {
                  const badge = STATUS_BADGE[r.status] ?? { label: r.status, tone: "grey" as const };
                  return <StatusBadge tone={badge.tone}>{badge.label}</StatusBadge>;
                },
              },
              {
                key: "requested_by",
                header: "طلبه",
                width: "8rem",
                render: (r) => r.requested_by_name ?? "—",
              },
              {
                key: "actions",
                header: "",
                render: (r) => (
                  <>
                    {r.status === "DRAFT" && canCreate && (
                      <button className="btn btn-ghost" type="button" onClick={() => act(r.id, "submit")}>
                        إرسال للاعتماد
                      </button>
                    )}
                    {r.status === "PENDING" && canApprove && (
                      <>
                        <Button
                          variant="primary"
                          type="button"
                          onClick={() => void act(r.id, "approve", { confirmText: approveConfirmText(r) })}
                        >
                          اعتماد
                        </Button>{" "}
                        <button
                          className="btn btn-ghost"
                          type="button"
                          onClick={() => setRejectingId(rejectingId === r.id ? null : r.id)}
                        >
                          رفض
                        </button>
                      </>
                    )}
                  </>
                ),
              },
            ]}
            rows={requests.data ?? []}
              renderDetailRow={(r) => (
                <div className="report-detail-row">
                  <span>
                    <span className="muted">الخصم وقت الطلب: </span>
                    {r.discount_pct != null ? `${r.discount_pct}% (${fmtMoney(r.discount_amount)})` : "—"}
                  </span>
                  <span>
                    <span className="muted">صلاحية الاعتماد: </span>
                    {r.status !== "APPROVED"
                      ? "—"
                      : r.is_expired
                        ? "انتهت الصلاحية"
                        : r.valid_until
                          ? `صالح حتى ${r.valid_until.slice(0, 16).replace("T", " ")}`
                          : "بلا انتهاء"}
                  </span>
                </div>
              )}
            rowKey={(r) => r.id}
          />
        )}
        {rejectingId != null && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void act(rejectingId, "reject", {
                body: { reason: rejectReason },
              });
            }}
          >
            <div className="form-grid">
              <label className="field">
                <span>سبب الرفض (إلزامي)</span>
                <input
                  type="text"
                  value={rejectReason}
                  onChange={(e) => setRejectReason(e.target.value)}
                  placeholder="مثال: المبلغ غير مبرر"
                />
              </label>
              <div className="form-actions">
                <Button variant="primary" type="submit">
                  تأكيد الرفض
                </Button>
              </div>
            </div>
          </form>
        )}
        {selected && (
          <div>
            <h4>
              لقطة المستند — {DOC_TYPE_LABELS[selected.doc_type]}{" "}
              {selected.document_number}
            </h4>
            <p className="muted">{selected.reason}</p>
            {selected.rejection_reason && (
              <p>
                <strong>سبب الرفض: </strong>
                {selected.rejection_reason}
              </p>
            )}
            <DataTable
              columns={[
                { key: "field", header: "الحقل", width: "12rem", render: (row) => row.field },
                { key: "value", header: "القيمة", text: true, render: (row) => row.value },
              ]}
              rows={Object.entries(selected.snapshot).map(([field, value]) => ({
                field,
                value: value == null ? "—" : String(value),
              }))}
              rowKey={(row) => row.field}
              searchable={false}
            />
          </div>
        )}
      </Card>
        </>
      )}
    </div>
  );
}
