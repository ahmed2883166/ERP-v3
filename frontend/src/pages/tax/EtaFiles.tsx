// ملفات إقرار القيمة المضافة بصيغة مصلحة الضرائب (نموذج ١٠).
//
// الزرّان ينزّلان ملفي المصلحة الرسميين معبّئين بأرقام الإقرار، جاهزين
// للرفع على البوابة. الجدولان تحتهما مطابقة صريحة بين ضريبة الملف وضريبة
// الإقرار وسبب كل فرق: بنود الإقرار التي لا سطر فاتورة لها في الشيت
// (مستخلصات، زيارات طبية، مطعم، دفعات مقدمة) أو ضريبة مشتريات غير قابلة
// للاسترداد. المستخدم يرى الفرق بعينه قبل الرفع لا بعد الرفض.
import { useEffect, useState } from "react";
import { apiDownload, apiGet, companyIdOf } from "../../api";
import { useAuth } from "../../auth";
import { ErrorBox } from "../../components/ui";
import { Button } from "../../components/Button";

interface EtaComponent {
  name: string;
  tax: string;
  note: string;
}

interface EtaSide {
  rows: number;
  file_tax: string;
  file_net: string;
  return_tax: string;
  difference: string;
  components: EtaComponent[];
  notes: { level: string; text: string }[];
  file_name: string;
}

interface EtaCheck {
  period_key: string;
  sales: EtaSide;
  purchases: EtaSide;
  matched: boolean;
}

function money(value: string | number): string {
  const n = Number(value ?? 0);
  if (!Number.isFinite(n)) return "0.00";
  return n.toLocaleString("en-EG", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function DownloadButton({ vatReturnId, kind, label }: { vatReturnId: number; kind: "sales" | "purchase"; label: string }) {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const download = async () => {
    setBusy(true);
    setError(null);
    try {
      await apiDownload(
        `/tax/vat-returns/${vatReturnId}/eta-file/?kind=${kind}&company=${companyId}`,
        `ETA-VAT-${kind === "sales" ? "Sales" : "Purchases"}.xlsx`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر تنزيل الملف");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <Button variant="outline-secondary" type="button" disabled={busy || !companyId} onClick={download}>
        {label}
      </Button>
      {error && <span className="muted small">{error}</span>}
    </>
  );
}

function SideTable({ title, side }: { title: string; side: EtaSide }) {
  const difference = Number(side.difference ?? 0);
  return (
    <div>
      <h4>{title}</h4>
      <table className="table">
        <tbody>
          <tr>
            <td>عدد الصفوف في الملف</td>
            <td className="num">{side.rows}</td>
          </tr>
          <tr>
            <td>ضريبة الملف</td>
            <td className="num">{money(side.file_tax)}</td>
          </tr>
          <tr>
            <td>ضريبة الإقرار</td>
            <td className="num">{money(side.return_tax)}</td>
          </tr>
          <tr>
            <td>الفرق</td>
            <td className="num">{money(side.difference)}</td>
          </tr>
        </tbody>
      </table>
      {difference !== 0 && side.components.length > 0 && (
        <table className="table">
          <thead>
            <tr>
              <th>سبب الفرق</th>
              <th className="num">الضريبة</th>
              <th>ملاحظة</th>
            </tr>
          </thead>
          <tbody>
            {side.components.map((component) => (
              <tr key={component.name}>
                <td>{component.name}</td>
                <td className="num">{money(component.tax)}</td>
                <td className="muted small">{component.note}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {side.notes.length > 0 && (
        <ul className="muted small">
          {side.notes.map((note, index) => (
            <li key={index}>{note.text}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function EtaFilesPanel({ vatReturnId }: { vatReturnId: number }) {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  const [data, setData] = useState<EtaCheck | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!companyId || !vatReturnId) return;
    let alive = true;
    (async () => {
      try {
        const loaded = await apiGet<EtaCheck>(`/tax/vat-returns/${vatReturnId}/eta-check/?company=${companyId}`);
        if (alive) setData(loaded);
      } catch (err) {
        if (alive) setError(err instanceof Error ? err.message : "تعذّر حساب المطابقة");
      }
    })();
    return () => {
      alive = false;
    };
  }, [companyId, vatReturnId]);

  if (error) return <ErrorBox message={error} />;
  if (!data) return <p className="muted small">جارٍ تجهيز ملفات مصلحة الضرائب…</p>;

  return (
    <div className="eta-files">
      <p className="muted small">
        {`ملفان بالصيغة الرسمية (أعمدة المصلحة الـ24 كما هي) — يُرفعان على بوابة مصلحة الضرائب مع إقرار ${data.period_key}.`}
      </p>
      <div className="row-actions" style={{ marginBottom: "0.5rem" }}>
        <DownloadButton vatReturnId={vatReturnId} kind="sales" label="تنزيل شيت المبيعات" />
        <DownloadButton vatReturnId={vatReturnId} kind="purchase" label="تنزيل شيت المشتريات" />
      </div>
      <p className="small">
        {data.matched
          ? "ضريبة الملفين مطابقة لضريبة الإقرار بالقرش."
          : "في فرق بين ضريبة الملف والإقرار — الأسباب موضّحة بالأسفل."}
      </p>
      <SideTable title="المبيعات" side={data.sales} />
      <SideTable title="المشتريات" side={data.purchases} />
    </div>
  );
}
