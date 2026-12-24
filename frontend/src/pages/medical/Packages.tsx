import { useState, type FormEvent } from "react";
import { fmtMoney, medicalApi, type MedicalPackage } from "../../api";
import { usePermissions } from "../../permissions";
import { Card, DataTable, ErrorBox, Loading, PageHeader, useLoad } from "../../components/ui";
import { Button } from "../../components/Button";
import { useMedicalLookups } from "./shared";

/** تعريفات الباقات: عدد زيارات بسعر مقطوع — بلا قيد هنا، القيد عند البيع. */
export default function PackagesPage() {
  const { hasPerm } = usePermissions();
  const canWrite = hasPerm("medical:create");
  const { companyId } = useMedicalLookups();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<MedicalPackage | null>(null);
  const [name, setName] = useState("");
  const [visits, setVisits] = useState("10");
  const [price, setPrice] = useState("");
  const [validity, setValidity] = useState("90");
  const [description, setDescription] = useState("");

  const packages = useLoad<MedicalPackage[]>(
    () => medicalApi.packages.list(companyId ?? 0),
    [companyId],
  );

  const reset = () => {
    setEditing(null);
    setName("");
    setVisits("10");
    setPrice("");
    setValidity("90");
    setDescription("");
  };

  const refresh = async () => {
    packages.setData(await medicalApi.packages.list(companyId ?? 0));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canWrite) return;
    setError(null);
    setBusy(true);
    try {
      const body = {
        name,
        description: description || "",
        visits_included: Number(visits),
        price: Number(price || 0),
        validity_days: validity ? Number(validity) : null,
        is_active: true,
      };
      if (editing) await medicalApi.packages.update(editing.id, body);
      else await medicalApi.packages.create(body);
      reset();
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ الباقة");
    } finally {
      setBusy(false);
    }
  };

  const startEdit = (row: MedicalPackage) => {
    setEditing(row);
    setName(row.name);
    setVisits(String(row.visits_included));
    setPrice(String(row.price));
    setValidity(row.validity_days != null ? String(row.validity_days) : "");
    setDescription(row.description ?? "");
  };

  const remove = async (row: MedicalPackage) => {
    if (!window.confirm(`حذف الباقة ${row.name}؟`)) return;
    setError(null);
    try {
      await medicalApi.packages.remove(row.id);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حذف الباقة");
    }
  };

  return (
    <div>
      <PageHeader
        title="الباقات العلاجية"
        subtitle="باقة بعدد زيارات بسعر مقطوع — تُباع للمريض كإيراد مقدم، ويُعترف بالإيراد زيارة بزيارة"
      />
      {error && <ErrorBox message={error} />}
      {canWrite && (
        <Card title={editing ? `تعديل الباقة ${editing.name}` : "إضافة باقة"}>
          <form className="form-grid" onSubmit={submit}>
            <label className="field">
              <span>اسم الباقة *</span>
              <input value={name} onChange={(e) => setName(e.target.value)} required />
            </label>
            <label className="field">
              <span>عدد الزيارات *</span>
              <input type="number" min="1" value={visits} onChange={(e) => setVisits(e.target.value)} required />
            </label>
            <label className="field">
              <span>السعر *</span>
              <input type="number" step="0.01" min="0" value={price} onChange={(e) => setPrice(e.target.value)} required />
            </label>
            <label className="field">
              <span>الصلاحية (أيام)</span>
              <input type="number" min="0" value={validity} onChange={(e) => setValidity(e.target.value)} />
            </label>
            <label className="field">
              <span>الوصف</span>
              <input value={description} onChange={(e) => setDescription(e.target.value)} />
            </label>
            <div className="form-actions">
              <Button variant="primary" type="submit" disabled={busy}>
                {busy ? "جارٍ الحفظ…" : editing ? "حفظ التعديل" : "حفظ الباقة"}
              </Button>
              {editing && (
                <Button plain type="button" onClick={reset}>
                  إلغاء
                </Button>
              )}
            </div>
          </form>
        </Card>
      )}
      {packages.loading && <Loading />}
      {packages.error && <ErrorBox message={packages.error} />}
      <Card title="الباقات المعرفة">
        <DataTable
          rows={packages.data ?? []}
          rowKey={(row) => row.id}
          tableClassName="table--mobile-cards"
          emptyMessage="لا توجد باقات بعد."
          columns={[
            { key: "name", header: "الباقة", emphasis: "name", render: (row) => row.name },
            { key: "visits", header: "الزيارات", numeric: true, render: (row) => row.visits_included },
            { key: "price", header: "السعر", numeric: true, render: (row) => fmtMoney(row.price) },
            {
              key: "unit",
              header: "قيمة الزيارة",
              numeric: true,
              render: (row) => fmtMoney(Number(row.price) / Math.max(row.visits_included, 1)),
            },
            { key: "validity", header: "الصلاحية", render: (row) => (row.validity_days ? `${row.validity_days} يوم` : "بلا انتهاء") },
            { key: "active", header: "الحالة", render: (row) => (row.is_active ? "نشطة" : "موقوفة") },
            {
              key: "actions",
              header: "إجراءات",
              render: (row) =>
                canWrite ? (
                  <div className="row-actions">
                    <Button plain type="button" onClick={() => startEdit(row)}>
                      تعديل
                    </Button>
                    <Button plain type="button" onClick={() => remove(row)}>
                      حذف
                    </Button>
                  </div>
                ) : null,
            },
          ]}
        />
      </Card>
    </div>
  );
}
