// تسميات أنواع بنود المرتب وطرق حسابها، وتمييز البنود المرتبطة بالنظام.
// المصدر: PayrollComponent.Kind / PayrollComponent.Method في الخادم.
import type { PayrollComponent } from "../../api";

export const COMPONENT_KIND_LABELS: Record<string, string> = {
  earning: "استحقاق",
  deduction: "استقطاع موظف",
  employer_share: "حصة صاحب العمل",
};

export const COMPONENT_METHOD_LABELS: Record<string, string> = {
  fixed: "مبلغ ثابت",
  percent_basic: "نسبة من الأساسي",
  per_day: "حسب الأيام",
  per_hour: "حسب الساعات",
  friday_double_day: "عمل الجمعة بضعف اليومية",
  employee_insurance: "تأمينات الموظف حسب القواعد",
  employer_insurance: "تأمينات صاحب العمل حسب القواعد",
  progressive_tax: "ضريبة شرائح حسب القواعد",
  manual: "إدخال يدوي",
  formula: "معادلة بمتغيّرات",
};

/** الطرق التي يحسبها النظام آليًا من قواعد التأمينات والضرائب.
 *  بنودها لا يتغير نوعها ولا طريقة حسابها من الشاشة حتى لا يتغير
 *  حساب المرتب بصمت. */
export const SYSTEM_METHODS: ReadonlySet<string> = new Set([
  "employee_insurance",
  "employer_insurance",
  "progressive_tax",
]);

/** بند مرتبط بالنظام (يُحسب من القواعد) وليس بندًا يدويًا. */
export function isSystemComponent(
  component: Pick<PayrollComponent, "method">,
): boolean {
  return SYSTEM_METHODS.has(component.method);
}

/** أساسات الاحتساب المتاحة للنسبة والمعادلة. */
export const COMPONENT_BASE_LABELS: Record<string, string> = {
  basic: "الراتب الأساسي",
  insurance_wage: "الأجر التأميني (بعد الحد الأدنى والأقصى)",
  basic_plus_allowances: "الأساسي + البدلات المحسوبة",
  gross: "إجمالي الاستحقاقات حتى الآن",
};

/** متغيّرات المعادلة كما يعرّفها الخادم. */
export const FORMULA_VARIABLES: { key: string; label: string }[] = [
  { key: "basic", label: "الراتب الأساسي" },
  { key: "insurance_wage", label: "الأجر التأميني" },
  { key: "base", label: "أساس الاحتساب" },
  { key: "allowances", label: "البدلات المحسوبة" },
  { key: "gross", label: "إجمالي الاستحقاقات" },
  { key: "days", label: "أيام الاستحقاق" },
  { key: "hours", label: "ساعات الإضافي" },
  { key: "daily_rate", label: "قيمة اليوم" },
  { key: "friday_days", label: "أيام الجمعة" },
  { key: "value", label: "قيمة البند" },
  { key: "percent", label: "قيمة البند %" },
];

export function kindLabel(value?: string | null): string {
  if (!value) return "—";
  return COMPONENT_KIND_LABELS[value] ?? value;
}

export function methodLabel(value?: string | null): string {
  if (!value) return "—";
  return COMPONENT_METHOD_LABELS[value] ?? value;
}

/** نص مساعد أسفل حقل القيمة: المعنى يختلف حسب طريقة الحساب. */
export function valueHint(method: string): string {
  if (method === "percent_basic") return "النسبة المئوية من أساس الاحتساب المختار (مثال: 10 تعني 10%).";
  if (method === "formula") return "المعادلة تُحسب على الخادم؛ القيمة هنا تُتاح للمعادلة كمتغيّر value.";
  if (method === "per_day" || method === "per_hour") return "قيمة اليوم أو الساعة الواحدة.";
  if (method === "fixed") return "المبلغ الثابت الذي يُضاف أو يُخصم كل شهر.";
  if (SYSTEM_METHODS.has(method)) return "يحسبه النظام من قواعد التأمينات والضرائب — القيمة الافتراضية لا تُستخدم.";
  return "القيمة الافتراضية للبند.";
}
