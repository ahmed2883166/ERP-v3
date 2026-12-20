// بند ٢٥٦: معاينة تسوية نهاية الخدمة — كانت معاينة الموظف السابق تبقى
// معروضة أثناء مهلة الطلب وزمنه بعد اختيار موظف آخر.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
  };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1 },
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));
vi.mock("../../permissions", () => ({
  usePermissions: () => ({ roles: [], permissions: [], loading: false, hasPerm: () => true }),
}));

import { apiGet } from "../../api";
import EndOfServicePage from "../hr/EndOfService";

const employees = [
  { id: 1, code: "E-1", full_name_ar: "أحمد علي" },
  { id: 2, code: "E-2", full_name_ar: "سارة محمد" },
];

beforeEach(() => {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.startsWith("/hr/employees/")) return Promise.resolve(employees as never);
    if (path.startsWith("/hr/eos-settlements/preview/")) {
      // معاينة الموظف الأول فورية، ومعاينة الثاني لا تصل أبدًا في هذا الاختبار:
      // المطلوب أن أرقام الأول تختفي بمجرد اختيار الثاني.
      if (path.includes("employee=1")) {
        return Promise.resolve({
          available_leave_days: 12,
          unused_leave_days: 12,
          warnings: [],
        } as never);
      }
      return new Promise(() => {}) as never;
    }
    return Promise.resolve([] as never);
  });
});

describe("معاينة تسوية نهاية الخدمة", () => {
  it("تمسح معاينة الموظف السابق فور تغيير الموظف", async () => {
    render(
      <MemoryRouter initialEntries={["/hr/end-of-service/new"]}>
        <EndOfServicePage />
      </MemoryRouter>,
    );
    const employeeSelect = (await screen.findByText("أحمد علي (E-1)")).closest("select")!;
    fireEvent.change(employeeSelect, { target: { value: "1" } });
    expect(await screen.findByText(/متاح للاستخدام/)).toBeTruthy();

    fireEvent.change(employeeSelect, { target: { value: "2" } });
    // الأرقام القديمة اختفت فورًا، ولم يظهر صفر أو خطأ مكانها.
    expect(screen.queryByText(/متاح للاستخدام/)).toBeNull();
    expect(screen.queryByText(/تعذّر حساب المعاينة/)).toBeNull();
  });
});
