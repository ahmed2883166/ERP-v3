// تابات «إعدادات المرتبات» — ثوابت في ملف مستقل بلا React ولا استيراد
// شاشات، فتُقرأ في الاختبارات وفي الشاشة بدون تحميل أي صفحة.
export const PAYROLL_SETTINGS_TABS = [
  { key: "items", label: "البنود" },
  { key: "apply", label: "تطبيق بند" },
  { key: "insurance", label: "التأمينات" },
  { key: "tax", label: "شرائح ضريبة المرتبات" },
  { key: "rules", label: "قواعد الحساب والحوافز" },
] as const;

export type PayrollSettingsTab = (typeof PAYROLL_SETTINGS_TABS)[number]["key"];

const TAB_KEYS = PAYROLL_SETTINGS_TABS.map((tab) => tab.key) as readonly string[];

export function isPayrollSettingsTab(value: string | null): value is PayrollSettingsTab {
  return value != null && TAB_KEYS.includes(value);
}
