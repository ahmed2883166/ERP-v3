// ══ نمط جداول الموظفين (طلب أحمد ٧:٢٠–٧:٢٢ م) ══
// عمود مسلسل ظاهر قبل الاسم، والاسم من غير كود، وتاريخ التعيين جنب الاسم،
// والصفوف مرتّبة بتاريخ التعيين (الأقدم الأول). الهيلبر هنا عشان الشاشات
// كلها تستخدم نفس الترتيب ونفس الترقيم بدل ما كل صفحة تكرر المنطق.
import type { Employee } from "../../api";

/** تاريخ التعيين من غير وقت: يقارن نصيًا YYYY-MM-DD فيطلع ترتيب صحيح. */
export function hireDateOf(employee?: Employee | null): string {
  return employee?.hire_date ? String(employee.hire_date).slice(0, 10) : "";
}

/** ترتيب الموظفين بتاريخ التعيين، الأقدم الأول. اللي مالوش تاريخ آخر الجدول. */
export function sortByHireDate<T>(rows: T[], dateOf: (row: T) => string): T[] {
  return [...rows].sort((a, b) => {
    const first = dateOf(a);
    const second = dateOf(b);
    if (!first && !second) return 0;
    if (!first) return 1;
    if (!second) return -1;
    return first.localeCompare(second);
  });
}

/** رقم المسلسل لكل صف ظاهر: ١..ن على ترتيب الجدول بعد الفلترة والترتيب. */
export function serialMap<T>(rows: T[], keyOf: (row: T) => string | number): Map<string | number, number> {
  const map = new Map<string | number, number>();
  rows.forEach((row, index) => map.set(keyOf(row), index + 1));
  return map;
}

/** خريطة الموظف بالمعرّف، عشان صفوف المستندات تلاقي تاريخ التعيين. */
export function employeeMap(employees: Employee[] | undefined): Map<number, Employee> {
  const map = new Map<number, Employee>();
  (employees ?? []).forEach((employee) => map.set(employee.id, employee));
  return map;
}

/** عرض عمود اسم الموظف: ثابت معقول، مش مفرود على عرض الصف. */
export const EMPLOYEE_NAME_WIDTH = "300px";
