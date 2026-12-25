import { useEffect, useState } from "react";
import { apiGet, apiPost, apiPut } from "../../api";
import { Button } from "../../components/Button";
import { Card, ErrorBox } from "../../components/ui";

/**
 * إعدادات النسخ خارج الشاشة: وجهة خارجية (Drive / S3 / WebDAV / SFTP)
 * وإشعارات (SMTP + webhook).
 *
 * القاعدة: كل شيء معطّل افتراضيًا، والأسرار لا تعود من الخادم أبدًا —
 * تُعرض كـ«مضبوطة» فقط، وترك الحقل فارغًا يعني «اترك السر كما هو».
 */

type Backend = { value: string; label: string };

type RemoteInfo = {
  enabled: boolean;
  backend: string;
  backend_display: string;
  config?: Record<string, unknown>;
  last_status: string;
  last_error: string;
  last_at: string | null;
  backends?: Backend[];
};

type NotifyInfo = {
  enabled: boolean;
  smtp_enabled: boolean;
  smtp_host: string;
  smtp_port: number | null;
  smtp_user: string;
  smtp_password_set: boolean;
  smtp_use_tls: boolean;
  smtp_from: string;
  to: string;
  webhook_enabled: boolean;
  webhook_url: string;
  webhook_secret_set: boolean;
  last_status: string;
  last_error: string;
  last_at: string | null;
};

type SettingsPayload = {
  remote?: RemoteInfo;
  notify?: NotifyInfo;
  detail?: string;
};

const FIELD_LABELS: Record<string, Record<string, string>> = {
  gdrive: {
    client_id: "معرّف عميل OAuth (client_id)",
    client_secret: "سر عميل OAuth (client_secret)",
    refresh_token: "Refresh token",
    folder_id: "مجلد Drive (folder_id) — اختياري",
    credentials_file: "مسار ملف حساب الخدمة (JSON) على السيرفر",
    mode: "الوضع: refresh_token أو service_account",
  },
  s3: {
    endpoint_url: "عنوان الخدمة (endpoint)",
    bucket: "اسم الحاوية (bucket)",
    region: "المنطقة (region)",
    prefix: "مجلد داخل الحاوية (اختياري)",
    access_key: "مفتاح الوصول (access key)",
    secret_key: "المفتاح السري (secret key)",
  },
  webdav: {
    url: "عنوان WebDAV",
    username: "اسم المستخدم",
    password: "كلمة السر",
    prefix: "مجلد داخل الخادم (اختياري)",
  },
  sftp: {
    host: "اسم الخادم",
    port: "المنفذ (افتراضي 22)",
    username: "اسم المستخدم",
    password: "كلمة السر",
    remote_dir: "المجلد على الخادم",
  },
};

const SECRET_KEYS = new Set(["secret_key", "password", "client_secret", "refresh_token"]);

function secretPlaceholder(key: string, remote: RemoteInfo | null): string {
  if (!remote?.config) return "";
  const value = remote.config[key];
  if (!SECRET_KEYS.has(key)) return typeof value === "string" ? value : value == null ? "" : String(value);
  return value ? "********" : "";
}

export default function BackupExternalSettings() {
  const [remote, setRemote] = useState<RemoteInfo | null>(null);
  const [notify, setNotify] = useState<NotifyInfo | null>(null);
  const [backend, setBackend] = useState("gdrive");
  const [remoteEnabled, setRemoteEnabled] = useState(false);
  const [config, setConfig] = useState<Record<string, string>>({});
  const [form, setForm] = useState({
    enabled: false,
    smtp_enabled: false,
    smtp_host: "",
    smtp_port: "",
    smtp_user: "",
    smtp_password: "",
    smtp_use_tls: true,
    smtp_from: "",
    to: "",
    webhook_enabled: false,
    webhook_url: "",
    webhook_secret: "",
  });
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    apiGet<SettingsPayload>("/backup/settings/")
      .then((data) => {
        if (cancelled) return;
        const remoteInfo = data.remote ?? null;
        setRemote(remoteInfo);
        setRemoteEnabled(Boolean(remoteInfo?.enabled));
        setBackend(remoteInfo?.backend || "gdrive");
        const nextConfig: Record<string, string> = {};
        for (const [key, value] of Object.entries(remoteInfo?.config ?? {})) {
          nextConfig[key] = SECRET_KEYS.has(key) ? (value ? "********" : "") : String(value ?? "");
        }
        setConfig(nextConfig);
        const notifyInfo = data.notify ?? null;
        setNotify(notifyInfo);
        setForm({
          enabled: Boolean(notifyInfo?.enabled),
          smtp_enabled: Boolean(notifyInfo?.smtp_enabled),
          smtp_host: notifyInfo?.smtp_host ?? "",
          smtp_port: notifyInfo?.smtp_port ? String(notifyInfo.smtp_port) : "",
          smtp_user: notifyInfo?.smtp_user ?? "",
          smtp_password: "",
          smtp_use_tls: notifyInfo?.smtp_use_tls ?? true,
          smtp_from: notifyInfo?.smtp_from ?? "",
          to: notifyInfo?.to ?? "",
          webhook_enabled: Boolean(notifyInfo?.webhook_enabled),
          webhook_url: notifyInfo?.webhook_url ?? "",
          webhook_secret: "",
        });
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "تعذّر تحميل الإعدادات.");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const save = async () => {
    setBusy(true);
    setMessage(null);
    setError(null);
    try {
      const data = await apiPut<SettingsPayload>("/backup/settings/", {
        remote: { enabled: remoteEnabled, backend, config },
        notify: { ...form, smtp_port: form.smtp_port ? Number(form.smtp_port) : null },
      });
      setRemote(data.remote ?? null);
      setNotify(data.notify ?? null);
      setMessage(data.detail ?? "تم حفظ الإعدادات.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر حفظ الإعدادات.");
    } finally {
      setBusy(false);
    }
  };

  const test = async (path: string) => {
    setBusy(true);
    setMessage(null);
    setError(null);
    try {
      const data = await apiPost<{ detail: string }>(path, {});
      setMessage(data.detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "تعذّر إرسال الاختبار.");
    } finally {
      setBusy(false);
    }
  };

  const fields = FIELD_LABELS[backend] ?? {};

  return (
    <Card title="نسخة خارج الجهاز (Drive / S3 / WebDAV / SFTP)">
      <p className="muted">
        النسخة المحلية والوجهة الثانية على جهاز واحد تضيعان معًا لو ضاع الجهاز. هنا تُرفع
        النسخة المشفرة إلى مكان خارج الجهاز — والمفتاح يبقى معك على جهازك ولا يُرفع أبدًا.
        الرفع معطّل حتى تختار وجهة وتحفظ. فشل الرفع لا يفشل النسخة المحلية، ويظهر تنبيهًا.
      </p>
      <div className="form-grid">
        <label className="field">
          <span>
            <input
              type="checkbox"
              checked={remoteEnabled}
              onChange={(e) => setRemoteEnabled(e.target.checked)}
            />{" "}
            تفعيل الرفع إلى وجهة خارجية
          </span>
        </label>
        <label className="field">
          <span>نوع الوجهة</span>
          <select value={backend} onChange={(e) => setBackend(e.target.value)}>
            {(remote?.backends ?? [{ value: "gdrive", label: "Google Drive" }]).map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
              </option>
            ))}
          </select>
        </label>
        {Object.entries(fields).map(([key, label]) => (
          <label className="field" key={key}>
            <span>{label}</span>
            <input
              dir={SECRET_KEYS.has(key) || key === "endpoint_url" || key === "url" ? "ltr" : undefined}
              value={config[key] ?? secretPlaceholder(key, remote)}
              placeholder={SECRET_KEYS.has(key) && remote?.config?.[key] ? "********" : ""}
              onChange={(e) => setConfig((current) => ({ ...current, [key]: e.target.value }))}
            />
          </label>
        ))}
      </div>
      {remote?.last_status ? (
        <p className="muted small">
          آخر رفع: {remote.last_status === "OK" ? "ناجح" : "فشل"}
          {remote.last_error ? ` — ${remote.last_error}` : ""}
        </p>
      ) : (
        <p className="muted small">لم يُرفع أي نسخة إلى وجهة خارجية بعد.</p>
      )}
      <div className="form-actions">
        <Button variant="outline-secondary" type="button" disabled={busy} onClick={() => void test("/backup/settings/test-remote/")}>
          جرّب الاتصال بالوجهة
        </Button>
      </div>

      <h3 style={{ marginTop: "1.25rem" }}>تنبيهات خارج الشاشة (بريد / webhook)</h3>
      <p className="muted">
        تُرسل عند فشل النسخة، أو فشل الوجهة الثانية، أو فشل الرفع الخارجي، أو تأخر المجدول،
        أو مرور ٧ أيام بلا نسخة ناجحة. نفس التنبيه لا يتكرر كل ساعة (منع تكرار ٢٤ ساعة)،
        وفشل الإرسال يُسجَّل ويُعاد تلقائيًا ولا يكسر النسخة.
      </p>
      <div className="form-grid">
        <label className="field">
          <span>
            <input
              type="checkbox"
              checked={form.enabled}
              onChange={(e) => setForm({ ...form, enabled: e.target.checked })}
            />{" "}
            تفعيل التنبيهات خارج الشاشة
          </span>
        </label>
        <label className="field">
          <span>
            <input
              type="checkbox"
              checked={form.smtp_enabled}
              onChange={(e) => setForm({ ...form, smtp_enabled: e.target.checked })}
            />{" "}
            إرسال بالبريد (SMTP)
          </span>
        </label>
        <label className="field">
          <span>خادم SMTP</span>
          <input dir="ltr" value={form.smtp_host} onChange={(e) => setForm({ ...form, smtp_host: e.target.value })} />
        </label>
        <label className="field">
          <span>المنفذ</span>
          <input
            dir="ltr"
            value={form.smtp_port}
            onChange={(e) => setForm({ ...form, smtp_port: e.target.value })}
            placeholder="587"
          />
        </label>
        <label className="field">
          <span>مستخدم SMTP</span>
          <input dir="ltr" value={form.smtp_user} onChange={(e) => setForm({ ...form, smtp_user: e.target.value })} />
        </label>
        <label className="field">
          <span>كلمة سر SMTP {notify?.smtp_password_set ? "(محفوظة — اتركها فارغة للإبقاء)" : ""}</span>
          <input
            dir="ltr"
            type="password"
            value={form.smtp_password}
            onChange={(e) => setForm({ ...form, smtp_password: e.target.value })}
          />
        </label>
        <label className="field">
          <span>المرسل (From)</span>
          <input dir="ltr" value={form.smtp_from} onChange={(e) => setForm({ ...form, smtp_from: e.target.value })} />
        </label>
        <label className="field field-wide">
          <span>البريد المستلم (عنوان أو أكثر مفصولة بفاصلة)</span>
          <input dir="ltr" value={form.to} onChange={(e) => setForm({ ...form, to: e.target.value })} />
        </label>
        <label className="field">
          <span>
            <input
              type="checkbox"
              checked={form.webhook_enabled}
              onChange={(e) => setForm({ ...form, webhook_enabled: e.target.checked })}
            />{" "}
            إرسال إلى webhook
          </span>
        </label>
        <label className="field field-wide">
          <span>عنوان webhook</span>
          <input
            dir="ltr"
            value={form.webhook_url}
            onChange={(e) => setForm({ ...form, webhook_url: e.target.value })}
            placeholder="https://..."
          />
        </label>
        <label className="field">
          <span>سر التوقيع (اختياري)</span>
          <input
            dir="ltr"
            type="password"
            value={form.webhook_secret}
            onChange={(e) => setForm({ ...form, webhook_secret: e.target.value })}
            placeholder={notify?.webhook_secret_set ? "********" : ""}
          />
        </label>
      </div>
      {notify?.last_status ? (
        <p className="muted small">
          آخر إشعار: {notify.last_status === "OK" ? "أُرسل" : "فشل"}
          {notify.last_error ? ` — ${notify.last_error}` : ""}
        </p>
      ) : null}
      <div className="form-actions">
        <Button variant="primary" type="button" disabled={busy} onClick={() => void save()}>
          {busy ? "جارٍ الحفظ…" : "حفظ إعدادات النسخ الخارجية"}
        </Button>
        <Button
          variant="outline-secondary"
          type="button"
          disabled={busy}
          onClick={() => void test("/backup/settings/test-notification/")}
        >
          جرّب الإشعار
        </Button>
      </div>
      {message ? <div className="success-box">{message}</div> : null}
      <ErrorBox message={error} />
    </Card>
  );
}
