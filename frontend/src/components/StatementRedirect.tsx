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
