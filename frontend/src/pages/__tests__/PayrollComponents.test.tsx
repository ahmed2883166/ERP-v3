// شاشة بنود المرتب: القائمة (بحث/فلتر/الحساب المحاسبي) وشاشة الإضافة
// والتعديل ورسالة النجاح والرجوع للقائمة، وقفل البنود المرتبطة بالنظام،
// وإجبار الحساب المحاسبي بحسب النوع.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";

vi.mock("../../api", () => ({
  companyIdOf: () => 1,
  fmtMoney: (n: number | string | null | undefined) => String(n ?? "0.00"),
  apiGet: vi.fn(),
  hrApi: {
    payrollComponents: {
      list: vi.fn(),
      get: vi.fn(),
      create: vi.fn(),
      update: vi.fn(),
      remove: vi.fn(),
    },
  },
}));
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
  usePermissions: () => ({
    roles: [],
    permissions: [],
    loading: false,
    hasPerm: () => true,
    hasCompanyPerm: () => true,
  }),
}));

import { apiGet, hrApi } from "../../api";
import {
  accountPathLabel,
  buildAccountTree,
} from "../../components/AccountPicker";
import PayrollComponentsPage from "../hr/PayrollComponents";
import PayrollComponentFormPage from "../hr/PayrollComponentForm";

// دليل حسابات مصغّر: فرعان تحت الأصول + حسابات مرتبات.
const chart = [
  { id: 1, code: "1", name_ar: "الأصول", kind: "asset", parent: null },
  { id: 2, code: "1200", name_ar: "المخزون", kind: "asset", parent: 1 },
  { id: 3, code: "1210", name_ar: "بضاعة مسلّمة", kind: "asset", parent: 2 },
  { id: 5, code: "6200", name_ar: "مصروفات المرتبات والأجور", kind: "expense", parent: null },
  { id: 6, code: "6210", name_ar: "حصة صاحب العمل في التأمينات", kind: "expense", parent: null },
  { id: 7, code: "2200", name_ar: "مستحقات المرتبات", kind: "liability", parent: null },
  { id: 8, code: "2210", name_ar: "اشتراكات تأمينات مستحقة", kind: "liability", parent: null },
  { id: 9, code: "2110", name_ar: "ضريبة كسب العمل المستحقة", kind: "liability", parent: null },
];

const taxComponent = {
  id: 1,
  code: "TAX",
  name_ar: "ضريبة كسب العمل",
  kind: "deduction",
  method: "progressive_tax",
  default_value: 0,
  is_active: true,
  expense_account: null,
  payable_account: 9,
};

const employeeInsurance = {
  id: 2,
  code: "INS-EMP",
  name_ar: "اشتراكات التأمينات — الموظف",
  kind: "deduction",
  method: "employee_insurance",
  default_value: 0,
  is_active: true,
  expense_account: null,
  payable_account: 8,
};

const transport = {
  id: 3,
  code: "TRANSPORT",
  name_ar: "بدل انتقال",
  kind: "earning",
  method: "fixed",
  default_value: 750,
  is_active: true,
  expense_account: 5,
  payable_account: null,
};

const suspended = {
  id: 4,
  code: "MEAL",
  name_ar: "بدل وجبة",
  kind: "earning",
  method: "fixed",
  default_value: 300,
  is_active: false,
  expense_account: null,
  payable_account: null,
};

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route
          path="/hr/payroll-components"
          element={<PayrollComponentsPage />}
        />
        <Route
          path="/hr/payroll-components/new"
          element={<PayrollComponentFormPage mode="new" />}
        />
        <Route
          path="/hr/payroll-components/:id/edit"
          element={<PayrollComponentFormPage mode="edit" />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

describe("buildAccountTree — شجرة دليل الحسابات", () => {
  it("ترتب الحسابات بمستوياتها ومسارها الكامل", () => {
    const nodes = buildAccountTree(chart as never);
    const byCode = new Map(nodes.map((node) => [node.account.code, node]));
    expect(byCode.get("1")?.level).toBe(0);
    expect(byCode.get("1200")?.level).toBe(1);
    expect(byCode.get("1210")?.level).toBe(2);
    expect(accountPathLabel(byCode.get("1210")!)).toBe(
      "1 الأصول ← 1200 المخزون ← 1210 بضاعة مسلّمة",
    );
    expect(byCode.get("6200")?.level).toBe(0);
  });

  it("تعامل الدليل المسطّح كشجرة كل حساب فيها مستوى واحد", () => {
    const flat = [
      { id: 1, code: "1000", name_ar: "نقدية", kind: "asset", parent: null },
      { id: 2, code: "6200", name_ar: "مصروفات", kind: "expense", parent: null },
    ];
    const nodes = buildAccountTree(flat as never);
    expect(nodes.map((node) => node.level)).toEqual([0, 0]);
    expect(nodes.map((node) => node.account.code)).toEqual(["1000", "6200"]);
  });
});

describe("PayrollComponentsPage — القائمة", () => {
  beforeEach(() => {
    vi.mocked(hrApi.payrollComponents.list).mockReset();
    vi.mocked(hrApi.payrollComponents.list).mockResolvedValue([
      taxComponent,
      employeeInsurance,
      transport,
      suspended,
    ] as never);
    vi.mocked(apiGet).mockReset();
    vi.mocked(apiGet).mockResolvedValue(chart as never);
  });

  it("تعرض البنود بأنواعها وطرق حسابها وحسابها المحاسبي وحالتها", async () => {
    renderAt("/hr/payroll-components");

    // تاب «استحقاقات» افتراضيًا: البدلان اليديان وحسابهما وحالتهما.
    expect(await screen.findByText("بدل انتقال")).toBeInTheDocument();
    const earningTable = within(screen.getByRole("table"));
    expect(earningTable.getAllByText("يدوي")).toHaveLength(2);
    expect(earningTable.getByText("6200 — مصروفات المرتبات والأجور")).toBeInTheDocument();
    expect(earningTable.getByText("بلا حساب")).toBeInTheDocument();
    expect(earningTable.getByText("موقوف")).toBeInTheDocument();
    expect(screen.getByText("عدد النتائج: 2")).toBeInTheDocument();

    // تاب «استقطاعات»: الضريبة والتأمينات، وكلاهما مرتبط بالنظام بحسابه.
    fireEvent.click(screen.getByRole("tab", { name: "استقطاعات" }));
    expect(await screen.findByText("ضريبة كسب العمل")).toBeInTheDocument();
    const deductionTable = within(screen.getByRole("table"));
    expect(deductionTable.getAllByText("مرتبط بالنظام")).toHaveLength(2);
    expect(
      await deductionTable.findByText("2110 — ضريبة كسب العمل المستحقة"),
    ).toBeInTheDocument();
    expect(screen.getByText("عدد النتائج: 2")).toBeInTheDocument();

    expect(
      screen.getByRole("link", { name: "+ بند جديد" }),
    ).toHaveAttribute("href", "/hr/payroll-components/new");
    expect(
      deductionTable.getAllByRole("link", { name: "تعديل" })[0],
    ).toHaveAttribute("href", "/hr/payroll-components/1/edit");
  }, 30000);

  it("تبحث بالكود أو الاسم وتفلتر بالارتباط والحالة داخل كل تاب", async () => {
    renderAt("/hr/payroll-components");
    await screen.findByText("بدل انتقال");

    // البحث داخل تاب الاستحقاقات.
    fireEvent.change(screen.getByPlaceholderText("ابحث بالكود أو الاسم…"), {
      target: { value: "وجبة" },
    });
    await waitFor(() => expect(screen.queryByText("بدل انتقال")).toBeNull());
    expect(screen.getByText("بدل وجبة")).toBeInTheDocument();
    expect(screen.getByText("عدد النتائج: 1 من 2")).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText("ابحث بالكود أو الاسم…"), {
      target: { value: "" },
    });
    fireEvent.change(screen.getByLabelText("الحالة"), {
      target: { value: "inactive" },
    });
    await waitFor(() =>
      expect(screen.queryByText("بدل انتقال")).toBeNull(),
    );
    expect(screen.getByText("بدل وجبة")).toBeInTheDocument();

    // البحث يخص التاب الحالي: التأمينات في تاب الاستقطاعات.
    fireEvent.change(screen.getByLabelText("الحالة"), {
      target: { value: "all" },
    });
    fireEvent.click(screen.getByRole("tab", { name: "استقطاعات" }));
    await screen.findByText("ضريبة كسب العمل");
    fireEvent.change(screen.getByPlaceholderText("ابحث بالكود أو الاسم…"), {
      target: { value: "تأمينات" },
    });
    await waitFor(() => expect(screen.queryByText("ضريبة كسب العمل")).toBeNull());
    expect(screen.getByText("اشتراكات التأمينات — الموظف")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "مسح الفلاتر" }));
    await waitFor(() => expect(screen.getByText("ضريبة كسب العمل")).toBeInTheDocument());
  }, 30000);
});
describe("PayrollComponentFormPage — إضافة وتعديل", () => {
  beforeEach(() => {
    vi.mocked(hrApi.payrollComponents.list).mockReset();
    vi.mocked(hrApi.payrollComponents.list).mockResolvedValue([
      transport,
    ] as never);
    vi.mocked(hrApi.payrollComponents.create).mockReset();
    vi.mocked(hrApi.payrollComponents.update).mockReset();
    vi.mocked(hrApi.payrollComponents.get).mockReset();
    vi.mocked(apiGet).mockReset();
    vi.mocked(apiGet).mockResolvedValue(chart as never);
  });

  it("تضيف بندًا جديدًا وتختار له حسابًا من الشجرة وترجع للقائمة برسالة نجاح", async () => {
    vi.mocked(hrApi.payrollComponents.create).mockResolvedValue({
      ...transport,
      id: 9,
      code: "OVERTIME",
      name_ar: "بدل عمل إضافي",
    } as never);

    renderAt("/hr/payroll-components/new");

    fireEvent.change(await screen.findByLabelText("الكود *"), {
      target: { value: "OVERTIME" },
    });
    fireEvent.change(screen.getByLabelText("الاسم *"), {
      target: { value: "بدل عمل إضافي" },
    });
    fireEvent.change(screen.getByLabelText(/القيمة الافتراضية/), {
      target: { value: "500" },
    });

    // الاقتراح الافتراضي للاستحقاق: حساب المصروفات 6200.
    expect(
      await screen.findByRole("button", { name: "مسح الحساب المحاسبي (مصروف مدين)" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/المسار:/)).toHaveTextContent(
      "المسار: 6200 مصروفات المرتبات والأجور",
    );

    fireEvent.click(screen.getByRole("button", { name: "حفظ البند" }));

    await waitFor(() =>
      expect(hrApi.payrollComponents.create).toHaveBeenCalledTimes(1),
    );
    expect(hrApi.payrollComponents.create).toHaveBeenCalledWith(
      expect.objectContaining({
        code: "OVERTIME",
        name_ar: "بدل عمل إضافي",
        kind: "earning",
        method: "fixed",
        default_value: 500,
        is_active: true,
        expense_account: 5,
        payable_account: null,
      }),
    );
    expect(
      await screen.findByText("تمت إضافة البند بدل عمل إضافي."),
    ).toBeInTheDocument();
  }, 30000);

  it("تمنع الحفظ قبل اختيار الحساب المحاسبي للاستقطاع", async () => {
    renderAt("/hr/payroll-components/new");

    fireEvent.change(await screen.findByLabelText("الكود *"), {
      target: { value: "LATE" },
    });
    fireEvent.change(screen.getByLabelText("الاسم *"), {
      target: { value: "خصم تأخير" },
    });
    fireEvent.change(screen.getByLabelText("النوع *"), {
      target: { value: "deduction" },
    });

    // الاستقطاع لا يأخذ اقتراحًا تلقائيًا — المستخدم يختار حسابه.
    expect(
      screen.getByRole("listbox", { name: "الحساب المحاسبي (التزام دائن)" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/لم تختر حسابًا بعد/)).toBeInTheDocument();
    // حسابات الالتزام تظهر أولًا كاقتراح.
    expect(
      screen.getByText("مقترح — حسابات الالتزام (الخصوم)"),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "حفظ البند" }));
    expect(
      await screen.findByText(
        "اختر الحساب المحاسبي للبند (حساب التزام) من دليل الحسابات.",
      ),
    ).toBeInTheDocument();
    expect(hrApi.payrollComponents.create).not.toHaveBeenCalled();

    fireEvent.click(
      screen.getByRole("button", { name: /2110 — ضريبة كسب العمل المستحقة/ }),
    );
    vi.mocked(hrApi.payrollComponents.create).mockResolvedValue({
      ...taxComponent,
      id: 12,
      code: "LATE",
      name_ar: "خصم تأخير",
      method: "fixed",
    } as never);
    fireEvent.click(screen.getByRole("button", { name: "حفظ البند" }));

    await waitFor(() =>
      expect(hrApi.payrollComponents.create).toHaveBeenCalledWith(
        expect.objectContaining({
          kind: "deduction",
          expense_account: null,
          payable_account: 9,
        }),
      ),
    );
  }, 30000);

  it("تعرض خطأ الخادم عند رفض الحفظ ولا ترجع للقائمة", async () => {
    vi.mocked(hrApi.payrollComponents.create).mockRejectedValue(
      new Error("code: يوجد بند مرتبط بهذا الكود بالفعل."),
    );

    renderAt("/hr/payroll-components/new");
    fireEvent.change(await screen.findByLabelText("الكود *"), {
      target: { value: "TAX" },
    });
    fireEvent.change(screen.getByLabelText("الاسم *"), {
      target: { value: "ضريبة مكررة" },
    });
    fireEvent.click(screen.getByRole("button", { name: "حفظ البند" }));

    expect(
      await screen.findByText("code: يوجد بند مرتبط بهذا الكود بالفعل."),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("الكود *")).toBeInTheDocument();
  }, 30000);

  it("تقفل النوع وطريقة الحساب في البند المرتبط بالنظام وتسمح بتغيير حسابه", async () => {
    vi.mocked(hrApi.payrollComponents.get).mockResolvedValue(
      employeeInsurance as never,
    );

    renderAt("/hr/payroll-components/2/edit");

    const kind = (await screen.findByLabelText("النوع *")) as HTMLSelectElement;
    // الليبل اتغيّر من «طريقة الحساب *» إلى «طريقة حساب البند * (عند إسناده
    // لموظف)» عشان مايتلخبطش مع «طريقة تطبيق القاعدة» بتاعة الخصم التلقائي
    // في نفس النموذج. التست لسه بيقيس نفس السلوك: القفل في بند النظام، والفتح
    // في البند اليدوي.
    const method = screen.getByLabelText(
      "طريقة حساب البند * (عند إسناده لموظف)",
    ) as HTMLSelectElement;
    expect(kind).toBeDisabled();
    expect(method).toBeDisabled();
    expect(
      screen.getByText(/بند مرتبط بالنظام/, { selector: "p.muted" }),
    ).toBeInTheDocument();

    // حساب الاستقطاع قابل للتعديل في أي وقت.
    expect(
      await screen.findByRole("button", { name: "مسح الحساب المحاسبي (التزام دائن)" }),
    ).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole("button", { name: /2110 — ضريبة كسب العمل المستحقة/ }),
    );
    fireEvent.change(screen.getByLabelText("الاسم *"), {
      target: { value: "تأمينات اجتماعية — حصة الموظف" },
    });
    vi.mocked(hrApi.payrollComponents.update).mockResolvedValue({
      ...employeeInsurance,
      name_ar: "تأمينات اجتماعية — حصة الموظف",
      payable_account: 9,
    } as never);
    fireEvent.click(screen.getByRole("button", { name: "حفظ التعديل" }));

    await waitFor(() =>
      expect(hrApi.payrollComponents.update).toHaveBeenCalledTimes(1),
    );
    expect(hrApi.payrollComponents.update).toHaveBeenCalledWith(
      2,
      expect.objectContaining({
        name_ar: "تأمينات اجتماعية — حصة الموظف",
        kind: "deduction",
        method: "employee_insurance",
        payable_account: 9,
      }),
    );
    expect(
      await screen.findByText("تم حفظ تعديل البند تأمينات اجتماعية — حصة الموظف."),
    ).toBeInTheDocument();
  }, 30000);

  it("تسمح بتعديل النوع وطريقة الحساب في البند اليدوي", async () => {
    vi.mocked(hrApi.payrollComponents.get).mockResolvedValue(transport as never);

    renderAt("/hr/payroll-components/3/edit");

    const kind = (await screen.findByLabelText("النوع *")) as HTMLSelectElement;
    // الليبل اتغيّر من «طريقة الحساب *» إلى «طريقة حساب البند * (عند إسناده
    // لموظف)» عشان مايتلخبطش مع «طريقة تطبيق القاعدة» بتاعة الخصم التلقائي
    // في نفس النموذج. التست لسه بيقيس نفس السلوك: القفل في بند النظام، والفتح
    // في البند اليدوي.
    const method = screen.getByLabelText(
      "طريقة حساب البند * (عند إسناده لموظف)",
    ) as HTMLSelectElement;
    expect(kind).not.toBeDisabled();
    expect(method).not.toBeDisabled();
    expect(screen.getByDisplayValue("بدل انتقال")).toBeInTheDocument();
    expect(screen.getByDisplayValue("750")).toBeInTheDocument();
  }, 30000);
});
