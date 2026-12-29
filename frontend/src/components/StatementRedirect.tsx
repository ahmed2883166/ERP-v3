// تحويل مسارات الكشوف القديمة إلى الشاشة الموحّدة `/reports/statement` (٢٧/١٢).
//
// لما اتوحّدت كشوف الحساب فى شاشة واحدة، المسارات القديمة (كشف عميل/مورد ·
// كشف مريض · كشف مقاول باطن) سابت روابط خارج البرنامج وإشارات مرجعية بتوصل
// لصفحة فاضية. الحل المعتاد فى أى برنامج بيعيد تسمية شاشة: المسار القديم
// يفضل حى ويحوّل للجديد.
//
// - كل مسار بيحوّل لنوع طرفه، فالرابط القديم بيفتح على نفس الكشف.
// - أى بارامترات فى الرابط الأصلى (بحث/فرع/تاريخ) بتتحفظ زى ما هى.
// - `replace` عشان زرار الرجوع مايرجعش للمسار القديم تانى.
import { Navigate, useLocation } from "react-router-dom";

export function StatementRedirect({ party }: { party: string }) {
  const location = useLocation();
  const params = new URLSearchParams(location.search);
  if (!params.has("party")) params.set("party", party);
  const search = params.toString();
  return <Navigate to={`/reports/statement${search ? `?${search}` : ""}`} replace />;
}

/**
 * تحويل مسار قديم لأى شاشة جديدة مع الحفاظ على بارامترات الرابط.
 *
 * القاعدة اللى اتّبعت فى كل شاشة اتشالت أو اتوحّدت (٢٧/١٢): المسار القديم
 * يفضل حى ويحوّل للبديل — الإشارات المرجعية والروابط اللى بره البرنامج
 * (واتساب/إيميل/تقارير مطبوعة) ما توصلش لصفحة فاضية.
 * `params` بتتضاف بس لو مش موجودة أصلًا، فلو الرابط فيه قيمة للمستخدم
 * بتتحترم زى ما هى.
 */
export function LegacyRedirect({
  to,
  params,
}: {
  to: string;
  params?: Record<string, string>;
}) {
  const location = useLocation();
  const search = new URLSearchParams(location.search);
  for (const [key, value] of Object.entries(params ?? {})) {
    if (!search.has(key)) search.set(key, value);
  }
  const query = search.toString();
  return <Navigate to={`${to}${query ? `?${query}` : ""}`} replace />;
}
