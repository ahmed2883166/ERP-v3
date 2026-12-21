// شهادات أعمال مقاولي الباطن: أساس الاعتراف بتكلفة مقاول الباطن.
// الشهادة كانت موجودة في الخادم (create_subcontractor_certificate + إجراء
// approve) بلا أي شاشة، فتكلفة مقاول الباطن كانت تُعترف بها عند الدفع فقط
// ويظهر ربح المشروع مضخَّمًا ما دامت الأعمال المعتمدة لم تُدفع.
import { useState, type FormEvent } from "react";
import { Link, useMatch, useNavigate } from "react-router-dom";
import {
  contractingApi,
  fmtMoney,
  type SubcontractorCertificate,
} from "../../api";
import { usePermissions } from "../../permissions";
import { Card, ErrorBox, Loading, PageHeader, useLoad, CreateLink } from "../../components/ui";
import { fmtDateDMY } from "../../dates";
import { StatusPill, today, useContractingLookups, useRowFilter } from "./shared";
import { DateInput } from "../../components/DateInput";
import { Button } from "../../components/Button";
import { RowActions } from "../../components/RowActions";
import { PrintDocumentButton } from "../../components/PrintDocumentButton";
import { EmptyState } from "../../components/EmptyState";
import { ListFilters } from "../../components/ListFilters";

const CERT_STATUS_AR: Record<string, string> = {
  DRAFT: "مسودة",
  APPROVED: "معتمدة",
};

export default function CertificatesPage() {
  const { hasPerm } = usePermissions();
  const canCreate = hasPerm("contracting:post");
  const canApprove = hasPerm("contracting:post");
  const { companyId, subContracts } = useContractingLookups();
  const isNew = Boolean(useMatch("/contracting/sub-certificates/new"));
  const navigate = useNavigate();

  const [formError, setFormError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [contract, setContract] = useState("");
  const [certificateDate, setCertificateDate] = useState(today());
  const [amount, setAmount] = useState("");
  const [taxRate, setTaxRate] = useState("");
  const [withholdingRate, setWithholdingRate] = useState("");
  const [notes, setNotes] = useState("");

  const list = useLoad<SubcontractorCertificate[]>(
    () => contractingApi.certificates.list(companyId ?? 0),
    [companyId],
  );
  const { search, setSearch, filtered } = useRowFilter(list.data ?? []);

  const refresh = async () => {
    list.setData(await contractingApi.certificates.list(companyId ?? 0));
  };

  const activeContracts = (subContracts.data ?? []).filter((c) => c.status === "ACTIVE");
  const selectedContract = activeContracts.find((c) => String(c.id) === contract);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!companyId) return;
    if (!contract) return setFormError("اختر عقد مقاول الباطن.");
    const value = Number(amount);
    if (!Number.isFinite(value) || value <= 0)
      return setFormError("قيمة الأعمال المعتمدة يجب أن تكون أكبر من صفر.");
    setFormError(null);
    setSaving(true);
    try {
      const payload = {
        company: companyId,
        contract: Number(contract),
        certificate_date: certificateDate,
        amount: value,
        tax_rate: taxRate ? Number(taxRate) : 0,
        withholding_rate: withholdingRate ? Number(withholdingRate) : 0,
        notes: notes.trim(),
      };
      await contractingApi.certificates.create(payload);
      setContract("");
      setCertificateDate(today());
      setAmount("");
      setTaxRate("");
      setWithholdingRate("");
      setNotes("");
      await refresh();
      navigate("/contracting/sub-certificates");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "تعذّر إنشاء الشهادة");
    } finally {
      setSaving(false);
    }
  };

  const approve = async (certificate: SubcontractorCertificate) => {
    if (
      !window.confirm(
        `اعتماد الشهادة ${certificate.number || certificate.id} بمبلغ ${fmtMoney(Number(certificate.amount))}؟ ` +
          "الاعتماد يرحّل قيد استحقاق (مدين 6300 / دائن 2000) ولا يمكن التراجع عنه بالحذف.",
      )
    )
      return;
    setActionError(null);
    setBusyId(certificate.id);
    try {
      await contractingApi.certificates.approve(certificate.id);
      await refresh();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "تعذّر اعتماد الشهادة");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div>
      <PageHeader
        title={isNew ? "شهادة أعمال جديدة" : "شهادات مقاولي الباطن"}
        subtitle={
          isNew
            ? "املأ البيانات واحفظ — ترجع للقائمة تلقائيًا"
            : "شهادة أعمال معتمدة لمقاول باطن — الاعتماد يرحّل استحقاق التكلفة على المشروع"
        }
      />
      {isNew && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Link className="btn btn-outline-secondary" to="/contracting/sub-certificates">
            ← رجوع للقائمة
          </Link>
        </div>
      )}

      {isNew && canCreate && (
        <Card title="بيانات الشهادة">
          <form className="form-col" onSubmit={submit}>
            <div className="form-grid">
              <label className="field">
                <span>عقد مقاول الباطن *</span>
                <select value={contract} onChange={(e) => setContract(e.target.value)} required>
                  <option value="">— اختر العقد الساري —</option>
                  {activeContracts.map((c) => (
                    <option key={c.id} value={String(c.id)}>
                      {c.display_number ?? c.number} — {c.subcontractor_name ?? ""} ({fmtMoney(Number(c.amount))})
                    </option>
                  ))}
                </select>
                {activeContracts.length === 0 && (
                  <small className="muted">لا يوجد عقد مقاول باطن ساري — أنشئ العقد واعتمده أولًا.</small>
                )}
              </label>
              <label className="field">
                <span>تاريخ الشهادة *</span>
                <DateInput value={certificateDate} onChange={(v) => setCertificateDate(v)} required />
              </label>
              <label className="field">
                <span>قيمة الأعمال المعتمدة *</span>
                <input
                  type="number"
                  min="0"
                  step="0.01"
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                  required
                />
                {selectedContract && (
                  <small className="muted">
                    قيمة العقد: {fmtMoney(Number(selectedContract.amount))} — محجوز الضمان{" "}
                    {selectedContract.retention_rate}%
                  </small>
                )}
              </label>
              <label className="field">
                <span>نسبة ضريبة القيمة المضافة %</span>
                <input type="number" min="0" max="100" step="0.01" value={taxRate} onChange={(e) => setTaxRate(e.target.value)} />
              </label>
              <label className="field">
                <span>نسبة الخصم من المنبع %</span>
                <input type="number" min="0" max="100" step="0.01" value={withholdingRate} onChange={(e) => setWithholdingRate(e.target.value)} />
              </label>
            </div>
            <label className="field">
              <span>ملاحظات</span>
              <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
            </label>
            <p className="muted small">
              الاعتماد يرحّل قيد استحقاق (مدين 6300 / دائن 2000) ويحتجز محجوز الضمان بنسبة العقد.
            </p>
            <ErrorBox message={formError} />
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={saving}>
                {saving ? "جارٍ الحفظ…" : "حفظ الشهادة"}
              </Button>
              <Link className="btn btn-outline-secondary" to="/contracting/sub-certificates">
                رجوع للقائمة
              </Link>
            </div>
          </form>
        </Card>
      )}

      {!isNew && (
        <Card title="الشهادات">
          <div style={{ marginBottom: "0.75rem" }}>
            <CreateLink className="btn btn-primary" to="/contracting/sub-certificates/new">
              + شهادة جديدة
            </CreateLink>
          </div>
          <ErrorBox message={actionError} />
          <ListFilters
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="ابحث برقم الشهادة…"
          count={filtered.length}
          onClear={() => setSearch("")}
        />
        {list.loading ? (
            <Loading />
          ) : list.error ? (
            <ErrorBox message={list.error} />
          ) : filtered.length === 0 ? (
            <EmptyState
              title={search.trim() ? "لا نتائج مطابقة للبحث." : "لا توجد شهادات بعد."}
            />
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>الرقم</th>
                    <th>التاريخ</th>
                    <th>العقد</th>
                    <th>القيمة</th>
                    <th>محجوز الضمان</th>
                    <th>الحالة</th>
                    <th>إجراءات</th>
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((c) => (
                    <tr key={c.id}>
                      <td>{c.number || c.id}</td>
                      <td className="nowrap">{fmtDateDMY(c.certificate_date)}</td>
                      <td>{c.contract_number ?? "—"}</td>
                      <td className="num nowrap">{fmtMoney(Number(c.amount))}</td>
                      <td className="num nowrap">{fmtMoney(Number(c.retention_amount ?? 0))}</td>
                      <td>
                        <StatusPill status={c.status} labels={CERT_STATUS_AR} />
                      </td>
                      <td className="row-actions">
                        <RowActions
                          primary={
                            canApprove && c.status === "DRAFT" ? (
                              <Button variant="outline-primary" size="sm" type="button" disabled={busyId === c.id} onClick={() => void approve(c)}
                              >
                                {busyId === c.id ? "جارٍ…" : "اعتماد"}
                              </Button>
                            ) : null
                          }
                        >
                          {/* المستخلص يُطبع في كل حالاته — كان الخادم يبني
                              مستند subcontractor_certificate بلا أي زر في الواجهة. */}
                          <PrintDocumentButton docType="subcontractor_certificate" id={c.id} />
                        </RowActions>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
