import { useNavigate } from "react-router-dom";
import MfaEnrollment, { type MfaEnableResult } from "../components/MfaEnrollment";
import { useAuth } from "../auth";
import { Card, PageHeader } from "../components/ui";

/**
 * شاشة إلزامية: المصادقة الثنائية إلزامية للمشرف العام، ولا يُفتح النظام
 * قبل تسجيل جهازه. تُعرض لجلسة قائمة (رمز صادر قبل الإلزام أو بعد تعطيل
 * الجهاز)؛ والدخول الجديد يصلها برمز تسجيل من صفحة الدخول بدلًا من هنا.
 */
export default function ForceMfaEnrollment() {
  const { refreshMe, logout } = useAuth();
  const navigate = useNavigate();

  const done = (result: MfaEnableResult) => {
    if (result.token && result.user) {
      // لا يحدث في هذا المسار (جلسة قائمة)، لكن لا نتركه بلا معالجة.
      void refreshMe().then(() => navigate("/", { replace: true }));
      return;
    }
    void refreshMe().then(() => navigate("/", { replace: true }));
  };

  return (
    <div className="auth-wrap">
      <Card>
        <PageHeader
          title="ERP-v3"
          subtitle="المصادقة الثنائية إلزامية للمشرف العام — سجّل جهازك للمتابعة"
        />
        <MfaEnrollment onDone={done} />
        <p className="muted center">
          <a
            href="/login"
            onClick={(e) => {
              e.preventDefault();
              logout();
            }}
          >
            تسجيل الخروج
          </a>
        </p>
      </Card>
    </div>
  );
}
