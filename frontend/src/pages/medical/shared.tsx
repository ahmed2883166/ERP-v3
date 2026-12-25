// Shared helpers for the medical (Phase 6) pages: status labels,
// Bootstrap status pills, and the common lookups (patients, doctors,
// departments, branches, products, treasury).
import {
  apiGet,
  companyIdOf,
  hrApi,
  medicalApi,
  type Branch,
  type Department,
  type Employee,
  type MedicalAppointment,
  type MedicalPatient,
  type Product,
  type TreasuryAccount,
} from "../../api";
import { useAuth } from "../../auth";
import { useLoad } from "../../components/ui";
import { useLookups as useCommercialLookups } from "../commercial";
import { todayISO } from "../../dates";
import { labelOfStatus } from "../../labels";

export function today(): string {
  return todayISO();
}

export function todayTime(): string {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 16);
}

export const APPOINTMENT_STATUS_AR: Record<string, string> = {
  BOOKED: "محجوز",
  CONFIRMED: "مؤكد",
  COMPLETED: "تم",
  CANCELLED: "ملغي",
  NO_SHOW: "لم يحضر",
};

export const VISIT_STATUS_AR: Record<string, string> = {
  OPEN: "مفتوحة",
  BILLED: "تمت فوترتها",
  CANCELLED: "ملغاة",
};

// بند ٥١: حالات الباقات المشتراة وسلف المرضى.
export const PACKAGE_STATUS_AR: Record<string, string> = {
  ACTIVE: "نشطة",
  EXHAUSTED: "مستهلكة بالكامل",
  EXPIRED: "منتهية الصلاحية",
  REVERSED: "معكوسة",
};

export const ADVANCE_STATUS_AR: Record<string, string> = {
  OPEN: "مفتوحة",
  PARTIALLY_ALLOCATED: "مخصصة جزئيًا",
  ALLOCATED: "مخصصة بالكامل",
  PARTIALLY_REFUNDED: "مردود منها جزئيًا",
  REFUNDED: "مردودة بالكامل",
  REVERSED: "معكوسة",
};

export const RX_STATUS_AR: Record<string, string> = {
  DRAFT: "مسودة",
  DISPENSED: "تم الصرف",
  PARTIAL: "صرف جزئي (أصناف خارجية فقط)",
};

export const LAB_STATUS_AR: Record<string, string> = {
  ORDERED: "مطلوب",
  RESULT_READY: "النتيجة جاهزة",
  CANCELLED: "ملغي",
};

export const LAB_KIND_AR: Record<string, string> = {
  LAB: "تحليل",
  RADIOLOGY: "أشعة",
};

export const INVOICE_STATUS_AR: Record<string, string> = {
  DRAFT: "مسودة",
  POSTED: "مرحّلة",
  REVERSED: "معكوسة",
};

export const INVOICE_LINE_KIND_AR: Record<string, string> = {
  EXAMINATION: "كشف",
  LAB: "تحليل",
  RADIOLOGY: "أشعة",
  MEDICINE: "دواء",
};

export const CLAIM_STATUS_AR: Record<string, string> = {
  DRAFT: "مسودة",
  SUBMITTED: "مقدَّمة",
  APPROVED: "معتمَدة",
  PARTIALLY_APPROVED: "معتمَدة جزئيًا",
  REJECTED: "مرفوضة",
  // حالتان في InsuranceClaim.Status كانتا تسقطان إلى نص إنجليزي خام في
  // القائمة (الشريحة تعرض المفتاح إن غاب عن الخريطة).
  DISPUTED: "معترَض عليها",
  SETTLED: "مسوَّاة",
};

export const PAYMENT_KIND_AR: Record<string, string> = {
  PATIENT: "من المريض",
  INSURANCE: "من التأمين",
};

export const BLOOD_TYPES = ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"];

const PILL_CLASS: Record<string, string> = {
  BOOKED: "bg-info text-dark",
  CONFIRMED: "bg-primary",
  COMPLETED: "bg-success",
  CANCELLED: "bg-danger",
  NO_SHOW: "bg-warning text-dark",
  OPEN: "bg-info text-dark",
  BILLED: "bg-success",
  DRAFT: "bg-secondary",
  DISPENSED: "bg-success",
  PARTIAL: "bg-warning text-dark",
  ORDERED: "bg-info text-dark",
  RESULT_READY: "bg-success",
  POSTED: "bg-success",
  REVERSED: "bg-danger",
  SUBMITTED: "bg-info text-dark",
  APPROVED: "bg-success",
  PARTIALLY_APPROVED: "bg-warning text-dark",
  REJECTED: "bg-danger",
  ACTIVE: "bg-success",
  EXHAUSTED: "bg-secondary",
  EXPIRED: "bg-warning text-dark",
  PARTIALLY_ALLOCATED: "bg-warning text-dark",
  ALLOCATED: "bg-success",
  PARTIALLY_REFUNDED: "bg-warning text-dark",
  REFUNDED: "bg-secondary",
};

export function StatusPill({
  status,
  labels,
}: {
  status?: string | null;
  labels: Record<string, string>;
}) {
  if (!status) return <>—</>;
  return (
    <span className={`badge ${PILL_CLASS[status] ?? "bg-secondary"}`}>
      {labelOfStatus(labels, status)}
    </span>
  );
}

export interface LoadState<T> {
  data: T | null;
  loading: boolean;
  error: string | null;
  setData: (d: T | null) => void;
}

export interface MedicalLookups {
  companyId: number | null;
  patients: LoadState<MedicalPatient[]>;
  appointments: LoadState<MedicalAppointment[]>;
  doctors: LoadState<Employee[]>;
  departments: LoadState<Department[]>;
  branches: LoadState<Branch[]>;
  products: LoadState<Product[]>;
  treasury: LoadState<TreasuryAccount[]>;
}

/** Company id + every lookup the medical pages share. */
export function useMedicalLookups(): MedicalLookups {
  const { user } = useAuth();
  const companyId = companyIdOf(user);
  // بند ٢٧: شركة طبية بلا وحدة تجارة وتجزئة كانت كل شاشاتها تطلب أصناف
  // التجزئة فترد 403 «الوحدة غير مفعّلة» فيظهر شريط خطأ أحمر دائم.
  // الطلب يُوجَّه فقط عند تفعيل الوحدة؛ وأي فشل في قراءة الوحدات يعيد
  // السلوك القديم (طلب الأصناف) حتى لا يختفي الصنف بسبب خطأ آخر.
  const modules = useLoad<{ code: string; is_active: boolean }[]>(
    () => apiGet<{ code: string; is_active: boolean }[]>(`/modules/available/?company=${companyId}`),
    [companyId],
  );
  const retailActive =
    modules.error != null || (modules.data ?? []).some((m) => m.code === "retail" && m.is_active);
  const commercial = useCommercialLookups(companyId, { products: retailActive });
  const patients = useLoad<MedicalPatient[]>(
    () => medicalApi.patients.list(companyId ?? 0),
    [companyId],
  );
  const appointments = useLoad<MedicalAppointment[]>(
    () => medicalApi.appointments.list(companyId ?? 0),
    [companyId],
  );
  // ب39: قائمة اختيار الطبيب تقرا الأطباء وحدهم (`/medical/doctors` = is_doctor)،
  // لا كل الموظفين النشطين — ممرض كان يظهر كطبيب في الموعد والزيارة. العرض
  // المحفوظ لا يتأثر: اسم الطبيب ييجي من الـserializer نفسه لا من هذه القائمة.
  const doctors = useLoad<Employee[]>(
    () => apiGet<Employee[]>(`/medical/doctors/?company=${companyId ?? 0}`),
    [companyId],
  );
  const departments = useLoad<Department[]>(
    () => hrApi.departments.list(companyId ?? 0),
    [companyId],
  );
  return {
    companyId,
    patients,
    appointments,
    doctors,
    departments,
    branches: commercial.branches,
    products: commercial.products,
    treasury: commercial.treasury,
  };
}
