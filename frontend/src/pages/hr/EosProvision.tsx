import { useEffect, useState } from "react";
import { apiGet, apiPost, companyIdOf } from "../../api";
import { useAuth } from "../../auth";
import { Card, ErrorBox, Loading, PageHeader,
  DataTable,
} from "../../components/ui";
import { Button } from "../../components/Button";
import { JournalEntryCard } from "../../components/JournalEntryCard";
import { usePermissions } from "../../permissions";
import { DateInput } from "../../components/DateInput";

// مخصص نهاية الخدمة: التزام تقديري (مكافأة كل موظف عامل حتى تاريخ) مقابل ما
// رُحّل. الترحيل قرار صريح — لا ترحيل تلقائي — والشاشة تعرض الفرق أولًا.

type EosRow = { employee_id: number; employee_code: string; employee_name?: string; amount: string };

type EosProvisionPreview = {
  as_of: string;
  target: string;
  posted: string;
  delta: string;
  rows: EosRow[];
  accounts_linked?: boolean;
  accounts_message?: string;
};

type EosProvisionPostResult = {
  as_of: string;
  entry_id: number | null;
  target?: string;
  delta?: string;
};

function todayIso(): string {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${now.getFullYear()}-${month}-${day}`;
}

export function EosProvisionPage() {
  const { hasPerm } = usePermissions();
  const canPost = hasPerm("hr:post");
  const { user } = useAuth();
  const companyId = companyIdOf(user);

  const [asOf, setAsOf] = useState(todayIso());
  const [data, setData] = useState<EosProvisionPreview | null>(null);
  const [loading, setLoading] = useState(true);
  const [posting, setPosting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  // القيد المرحَّل يُفتح بسطوره من نفس الشاشة بدل رسالة برقم لا يُنقر.
  const [journalFor, setJournalFor] = useState<number | null>(null);

  const load = async () => {
    setLoading(true);
    try {
      const result = await apiGet<EosProvisionPreview>(
        `/hr/employees/eos-provision/?company=${companyId}&as_of=${asOf}`,
      );
      setData(result);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تحميل مخصص نهاية الخدمة");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyId, asOf]);

  const post = async () => {
    if (!canPost) return;
    setPosting(true);
    setError(null);
    setFlash(null);
    try {
      const result = await apiPost<EosProvisionPostResult>(
        `/hr/employees/eos-provision/?company=${companyId}`,
        { as_of: asOf },
      );
      setJournalFor(result.entry_id ?? null);
      setFlash(
        result.entry_id
          ? `تم ترحيل فرق مخصص نهاية الخدمة حتى ${result.as_of} — قيد رقم ${result.entry_id}.`
          : `لا يوجد فرق حتى ${result.as_of}؛ المخصص مطابق بالفعل.`,
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر ترحيل مخصص نهاية الخدمة");
    } finally {
      setPosting(false);
    }
  };

  const rows = data?.rows ?? [];

  return (
    <div>
      <PageHeader
        title="مخصص نهاية الخدمة"
        subtitle="مكافأة الموظفين العاملين مقابل ما رُحّل"
      />
      <ErrorBox message={error} />
      {flash ? (
        <div className="alert alert-success" role="status">
          {flash}
        </div>
      ) : null}

      <Card title="حتى تاريخ">
        <div className="form-row">
          <label htmlFor="eos-provision-as-of">التاريخ</label>
          <DateInput
            id="eos-provision-as-of"
            value={asOf}
            onChange={setAsOf}
            ariaLabel="التاريخ"
          />
          <Button type="button" onClick={() => void load()} disabled={loading}>
            تحديث
          </Button>
          {canPost ? (
            <Button
              type="button"
              onClick={() => void post()}
              disabled={posting || loading || !data || data.delta === "0.00" || data.accounts_linked === false}
            >
              {posting ? "جارٍ الترحيل…" : "ترحيل فرق المخصص"}
            </Button>
          ) : null}
        </div>
        {data && data.accounts_linked === false ? (
          <div className="alert alert-warning" role="alert">
            {data.accounts_message || "حسابات المخصص غير مربوطة — الترحيل مرفوض حتى تربطها."}
          </div>
        ) : null}
        {data ? (
          <p className="muted">
            الالتزام حتى {data.as_of}: <strong>{data.target}</strong> · المرحَّل:{" "}
            <strong>{data.posted}</strong> · الفرق: <strong>{data.delta}</strong>
          </p>
        ) : null}
      </Card>

      {loading ? (
        <Loading />
      ) : rows.length === 0 ? (
        <Card title="لا مخصص مستحق">
          <p>لا يوجد موظف عامل له مكافأة مستحقة تقديريًا حتى هذا التاريخ.</p>
        </Card>
      ) : (
        <Card title="الالتزام لكل موظف">
          <DataTable
            columns={[
              { key: "c1", header: "الكود", render: (row) => row.employee_code },
              { key: "c2", header: "الموظف", render: (row) => row.employee_name ?? "—" },
              { key: "c3", header: "المكافأة التقديرية", render: (row) => row.amount },
            ]}
            rows={rows}
            rowKey={(row) => row.employee_id}
  tableClassName="table--mobile-cards"
/>
          <p className="muted">
            الترحيل يقيد الفرق بين الهدف والمرحَّل على حسابي المخصص المرتبطين في إعدادات المحاسبة؛ غياب أي
            ربط يوقف العملية برسالة تسمّي الربط الناقص.
          </p>
        </Card>
      )}
      {journalFor && (
        <JournalEntryCard entryId={journalFor} title="قيد مخصص نهاية الخدمة" onClose={() => setJournalFor(null)} />
      )}
    </div>
  );
}

export default EosProvisionPage;
