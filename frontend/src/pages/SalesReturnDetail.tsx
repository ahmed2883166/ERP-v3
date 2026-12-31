// وضع عرض مرتجع البيع: بيانات وبنود وإجماليات وقيد الترحيل، مع أزرار
// تناسب الحالة: ترحيل/حذف للمسودة، وعكس بقيد للمرحّل.
//
// بنود المرتجع لا تُعدَّل بعد الحفظ (الخادم يرفض تعديل البنود صراحةً لأنها
// تُعيد حساب التكلفة والتتبّع): المسودة الخطأ تُحذف ويُنشأ غيرها.
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  apiDelete,
  apiGet,
  apiPost,
  companyIdOf,
  fmtMoney,
  type SalesReturn,
} from "../api";
import { useAuth } from "../auth";
import { usePermissions } from "../permissions";
import { Button } from "../components/Button";
import { PrintDocumentButton } from "../components/PrintDocumentButton";
import { RowActions } from "../components/RowActions";
import { DocumentChatter } from "../components/DocumentChatter";
import {
  DocFields,
  DocSection,
  DocTotals,
  DocViewPage,
  JournalLink,
} from "../components/DocumentView";
import { DataTable, DocumentStatusBadge, ErrorBox, useLoad } from "../components/ui";
import { fmtDateDMY } from "../dates";

export default function SalesReturnDetailPage() {
  const { id } = useParams();
  const { user } = useAuth();
  const { hasPerm } = usePermissions();
  const companyId = companyIdOf(user);
  const navigate = useNavigate();
  const canPost = hasPerm("retail:post");
  const canReverse = hasPerm("retail:reverse");
  const canDelete = hasPerm("retail:delete");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  // معالجة الزائد عن رصيد العميل: الافتراضي عُرف الشركات — إشعار دائن فوق
  // المستحق التزام مقدمة للعميل (2140) بمستنده، لا رصيد سالب على 1100.
  const [excessToAdvance, setExcessToAdvance] = useState(true);

  const record = useLoad<SalesReturn>(
    () => apiGet<SalesReturn>(`/retail/returns/${id}/?company=${companyId}`),
    [id, companyId, reloadKey],
  );

  const doc = record.data;
  const status = doc?.status ?? "";
  // الزائد الذي يحسبه الخادم (نفس حساب الترحيل): لا يُعرض الخيار إلا حين
  // يوجد زائد فعلًا على فاتورة أصل، وبلا رد نقدي من خزينة.
  const excessToAdvanceAmount = Number(doc?.excess_to_advance_amount ?? 0);
  const canChooseExcess = status === "DRAFT" && excessToAdvanceAmount > 0;

  const run = async (work: () => Promise<unknown>, fallback: string) => {
    setBusy(true);
    setActionError(null);
    try {
      await work();
      setReloadKey((k) => k + 1);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : fallback);
    } finally {
      setBusy(false);
    }
  };

  const post = () => {
    const excessNote = canChooseExcess
      ? excessToAdvance
        ? ` الزائد ${fmtMoney(excessToAdvanceAmount)} سيُقيَّد دفعة مقدمة للعميل (2140) بمستند في شاشة الدفعات المقدمة.`
        : ` الزائد ${fmtMoney(excessToAdvanceAmount)} سيبقى رصيدًا دائنًا على حساب العميل (1100).`
      : "";
    if (
      !window.confirm(
        `ترحيل المرتجع ${doc?.number ?? id} بمبلغ ${fmtMoney(doc?.total ?? 0)}؟ ` +
          `سيُعاد المخزون ويُنشأ القيد.${excessNote}`,
      )
    )
      return;
    void run(
      () =>
        apiPost(
          `/retail/returns/${id}/post/`,
          canChooseExcess ? { excess_to_customer_advance: excessToAdvance } : {},
        ),
      "تعذّر ترحيل المرتجع",
    );
  };

  const reverse = () => {
    const reason = window.prompt(
      `سبب عكس المرتجع ${doc?.number ?? id}؟ يُسجَّل في سجل التدقيق.`,
      "",
    );
    if (reason === null) return;
    if (!reason.trim()) {
      setActionError("عكس المرتجع يحتاج سببًا مكتوبًا.");
      return;
    }
    void run(
      () => apiPost(`/retail/returns/${id}/reverse/`, { reason: reason.trim() }),
      "تعذّر عكس المرتجع",
    );
  };

  const removeDraft = () => {
    if (!window.confirm("حذف مسودة المرتجع نهائيًا؟ لا يمكن التراجع.")) return;
    setBusy(true);
    setActionError(null);
    apiDelete(`/retail/returns/${id}/?company=${companyId}`)
      .then(() => navigate("/retail/returns"))
      .catch((err) => setActionError(err instanceof Error ? err.message : "تعذّر حذف المسودة"))
      .finally(() => setBusy(false));
  };

  return (
    <DocViewPage
      title={doc ? `مرتجع بيع ${doc.number ?? `مسودة #${doc.id}`}` : "مرتجع بيع"}
      subtitle="عرض المستند — البيانات والبنود والإجماليات"
      badge={doc ? <DocumentStatusBadge status={doc.status} /> : undefined}
      backTo="/retail/returns"
      backLabel="← رجوع لمرتجعات البيع"
      // هيد المستند: إجراء أساسي واحد ظاهر، والباقي في «…» (قاعدة الفواتير).
      actions={
        <RowActions
          primary={
            status === "DRAFT" && canPost ? (
              <Button variant="primary" size="sm" type="button" disabled={busy} onClick={post}>
                {busy ? "جارٍ التنفيذ…" : "ترحيل"}
              </Button>
            ) : null
          }
        >
          {status === "DRAFT" && canDelete && (
            <Button variant="outline-danger" size="sm" type="button" disabled={busy} onClick={removeDraft}>
              حذف المسودة
            </Button>
          )}
          {status === "POSTED" && canReverse && (
            <Button variant="outline-danger" size="sm" type="button" disabled={busy} onClick={reverse}>
              عكس بقيد
            </Button>
          )}
          <PrintDocumentButton docType="sales_return" id={Number(id)} />
        </RowActions>
      }
      loading={record.loading}
      error={record.error}
      missing={doc ? undefined : "المرتجع غير موجود."}
    >
      {doc && (
        <>
          <ErrorBox message={actionError} />
          {status === "POSTED" && (
            <p className="muted">المرتجع مرحّل: لا تُعدَّل بنوده — يُعكس بقيد ثم يُنشأ غيره.</p>
          )}

          <DocFields
            rows={[
              { label: "الرقم", value: doc.number ?? "— (يُمنح عند الترحيل)" },
              { label: "التاريخ", value: fmtDateDMY(doc.return_date) },
              { label: "العميل", value: doc.customer_name ?? "—" },
              { label: "الفرع", value: doc.branch_name ?? "—" },
              {
                // القائمة التي سعّرت المرتجع (موروثة من فاتورة البيع): أثر
                // يوضّح من أين جاء السعر — تُخفى حين لا قائمة.
                label: "قائمة الأسعار",
                value: doc.price_list_name ?? "",
                hideWhenEmpty: true,
              },
              {
                label: "فاتورة البيع",
                value: doc.sales_invoice ? (
                  <Link to={`/retail/invoices/${doc.sales_invoice}`}>فاتورة #{doc.sales_invoice}</Link>
                ) : (
                  "بدون فاتورة"
                ),
              },
              {
                label: "قيد الترحيل",
                value: doc.journal_number ? (
                  <JournalLink number={doc.journal_number} />
                ) : (
                  "لم يُرحَّل بعد"
                ),
              },
            ]}
          />

          {canChooseExcess && (
            <DocSection title="الزائد عن رصيد العميل">
              <p className="muted">
                إجمالي المرتجع يتجاوز المستحق على الفاتورة بمبلغ{" "}
                <strong>{fmtMoney(excessToAdvanceAmount)}</strong>. العُرف المحاسبي: هذا الزائد التزام
                مقدمة للعميل (2140) بمستند يُخصَّص على فواتير لاحقة أو يُردّ بردّ مقدمة — لا رصيد
                سالب على حساب العميل (1100).
              </p>
              <label className="checkbox-field">
                <input
                  type="checkbox"
                  checked={excessToAdvance}
                  disabled={busy}
                  onChange={(event) => setExcessToAdvance(event.target.checked)}
                />
                <span>ترحيل الزائد دفعة مقدمة للعميل (2140) بمستند ظاهر في شاشة الدفعات المقدمة</span>
              </label>
              {!excessToAdvance && (
                <p className="muted">
                  بدون التحديد يبقى الزائد رصيدًا دائنًا على حساب العميل (1100) — السلوك القائم.
                </p>
              )}
            </DocSection>
          )}

          <DocSection title="البنود">
            <DataTable
              tableClassName="table--mobile-cards"
              rowKey={(line, index) => line.id ?? index}
              emptyMessage="لا بنود في هذا المرتجع."
              columns={[
                {
                  key: "product",
                  header: "الصنف",
                  text: true,
                  emphasis: "name",
                  render: (line) => line.product_name ?? line.product,
                  secondary: (line) =>
                    [
                      Number(line.discount_amount ?? 0)
                        ? `خصم: ${fmtMoney(Number(line.discount_amount))}`
                        : null,
                      `ضريبة ${line.tax_rate}%`,
                    ]
                      .filter(Boolean)
                      .join(" · "),
                },
                { key: "qty", header: "الكمية", align: "end", width: "6rem", render: (line) => line.quantity },
                {
                  key: "price",
                  header: "سعر الوحدة",
                  align: "end",
                  width: "8rem",
                  render: (line) => fmtMoney(Number(line.unit_price ?? 0)),
                },
                {
                  key: "total",
                  header: "إجمالي السطر",
                  align: "end",
                  width: "8.5rem",
                  emphasis: "total",
                  render: (line) => fmtMoney(Number(line.line_total ?? 0)),
                },
              ]}
              rows={doc.lines ?? []}
            />
          </DocSection>

          <DocTotals
            rows={[
              { label: "الإجمالي قبل الضريبة", value: fmtMoney(Number(doc.subtotal ?? 0)) },
              { label: "الخصم", value: fmtMoney(Number(doc.discount_total ?? 0)) },
              ...(Number(doc.adjustments_total ?? 0) !== 0
                ? [
                    { label: "تسويات", value: fmtMoney(Number(doc.adjustments_total ?? 0)) },
                    {
                      label: "ضريبة التسويات",
                      value: fmtMoney(Number(doc.adjustments_tax_total ?? 0)),
                    },
                  ]
                : []),
              { label: "الضريبة", value: fmtMoney(Number(doc.tax_total ?? 0)) },
              { label: "الإجمالي", value: fmtMoney(Number(doc.total ?? 0)), strong: true },
            ]}
          />

          <DocSection title="السجل">
            <DocumentChatter endpoint={`/retail/returns/${doc.id}/history/`} />
          </DocSection>
        </>
      )}
    </DocViewPage>
  );
}
