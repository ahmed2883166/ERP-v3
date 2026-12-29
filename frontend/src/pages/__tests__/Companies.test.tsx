import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const authState = { user: { id: 1, username: "admin", role: "admin", company: 1, is_superuser: false } };

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPatch: vi.fn(),
    apiPost: vi.fn(),
  };
});
const permState = vi.hoisted(() => ({ canManage: true, companyScope: true }));
vi.mock("../../permissions", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../permissions")>();
  return {
    ...actual,
    usePermissions: () => ({
      roles: [],
      permissions: [],
      loading: false,
      hasPerm: (code: string) => code === "core:manage" && permState.canManage,
      hasCompanyPerm: (code: string) => code === "core:manage" && permState.canManage && permState.companyScope,
    }),
  };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: authState.user,
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));

import { apiGet, apiPatch, apiPost } from "../../api";
import CompaniesPage from "../Companies";
import { PermissionsProvider } from "../../permissions";

const company = {
  id: 1,
  name: "شركة الاختبار",
  tax_number: "",
  phone: "",
  email: "",
  currency_code: "EGP",
  country: "EG",
  address: "",
  prevent_self_approval: true,
};

const mockedGet = vi.mocked(apiGet);

beforeEach(() => {
  permState.companyScope = true;
  mockedGet.mockReset();
  vi.mocked(apiPatch).mockReset();
  vi.mocked(apiPost).mockReset();
  mockedGet.mockImplementation((path: string) => {
    if (path.startsWith("/core/companies/eligible-managers")) return Promise.resolve([]);
    if (path.startsWith("/core/companies")) return Promise.resolve([company]);
    return Promise.resolve([]);
  });
});

describe("شركة: إعداد منع الاعتماد الذاتي", () => {
  it("لا يعرض مفتاح التغيير لمن لا يملك إدارة الشركة", async () => {
    authState.user = { ...authState.user, is_superuser: false };
    permState.canManage = false;
    render(
      <MemoryRouter>
        <PermissionsProvider>
          <CompaniesPage />
        </PermissionsProvider>
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText(/منع اعتماد المنشئ لمستنده:/)).toBeTruthy());
    expect(screen.queryByRole("checkbox")).toBeNull();
  });

  it("does not offer company policy changes to a branch-only manager", async () => {
    authState.user = { ...authState.user, is_superuser: false };
    permState.canManage = true;
    permState.companyScope = false;
    render(<MemoryRouter><CompaniesPage /></MemoryRouter>);
    await screen.findByText(/منع اعتماد المنشئ لمستنده:/);
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  });

  it("يعرض المفتاح لمدير الشركة", async () => {
    authState.user = { ...authState.user, is_superuser: false };
    permState.canManage = true;
    render(
      <MemoryRouter>
        <CompaniesPage />
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByLabelText(/منع اعتماد المنشئ لمستنده/)).toBeTruthy());
    expect(screen.getByLabelText(/فاتورة البيع تحتاج إرسال واعتماد/)).toBeTruthy();
  });

  it("يعرض مفتاح الشيكات المؤجلة ويرسل post_dated_cheques_enabled", async () => {
    // بند ٣٢: المفتاح كان في الموديل وبلا واجهة.
    authState.user = { ...authState.user, is_superuser: false };
    permState.canManage = true;
    render(
      <MemoryRouter>
        <CompaniesPage />
      </MemoryRouter>,
    );
    // بند ٣٢: المفتاح كان في الموديل وبلا واجهة. النص الحالي يغطي
    // الاتجاهين (fix3-5: الصادر والوارد)، فالتست القديم كان يبحث عن
    // «الصادرة» وحدها فيفشل على الاسم الصحيح.
    const toggle = (await screen.findByLabelText(
      /ترحيل الشيكات المؤجلة عند الإصدار\/الاستلام/,
    )) as HTMLInputElement;
    expect(toggle.checked).toBe(false);
    fireEvent.click(toggle);
    await waitFor(() => expect(vi.mocked(apiPatch)).toHaveBeenCalledTimes(1));
    expect(vi.mocked(apiPatch).mock.calls[0][1]).toEqual({ post_dated_cheques_enabled: true });
  });

  it("يعرض المفتاح للمشرف العام", async () => {
    authState.user = { ...authState.user, is_superuser: true };
    render(
      <MemoryRouter>
        <PermissionsProvider>
          <CompaniesPage />
        </PermissionsProvider>
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByLabelText(/منع اعتماد المنشئ لمستنده/)).toBeTruthy());
  });
});

describe("جدول الشركات والفروع", () => {
  it("يعرض الدولة والعملة بالعربي ويخفي الأعمدة الفارغة", async () => {
    authState.user = { ...authState.user, is_superuser: false };
    permState.canManage = false;
    mockedGet.mockImplementation((path: string) => {
      if (path.startsWith("/core/companies/eligible-managers")) return Promise.resolve([]);
      if (path.startsWith("/core/companies")) return Promise.resolve([company]);
      if (path.startsWith("/core/branches"))
        return Promise.resolve([{ id: 3, name: "الفرع الرئيسي", is_main: true }]);
      return Promise.resolve([]);
    });
    render(
      <MemoryRouter>
        <PermissionsProvider>
          <CompaniesPage />
        </PermissionsProvider>
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("مصر")).toBeTruthy());
    expect(screen.getByText("جنيه مصري")).toBeTruthy();
    expect(screen.queryByText("EGP")).toBeNull();
    // عمود الهاتف كله فارغ في الجدولين → لا رأس عمود له. الفحص على رؤوس
    // الأعمدة وحدها: «الهاتف» صار اسم حقل في كارت بيانات المطبوعات، وفحص
    // نص الصفحة كلها كان يلتقط الحقل المشروع بدل رأس العمود.
    expect(screen.queryAllByRole("columnheader", { name: "الهاتف" })).toHaveLength(0);
  });
});

describe("شاشة إضافة شركة جديدة", () => {
  it("زر الإضافة للمشرف العام وحده", async () => {
    authState.user = { ...authState.user, is_superuser: false };
    render(
      <MemoryRouter>
        <PermissionsProvider>
          <CompaniesPage />
        </PermissionsProvider>
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText("الشركات والفروع")).toBeTruthy());
    expect(screen.queryByText("+ شركة جديدة")).toBeNull();
  });

  it("المشرف العام يفتح النموذج ويرسل الإعداد الكامل للخادم", async () => {
    authState.user = { ...authState.user, is_superuser: true };
    vi.mocked(apiPost).mockResolvedValue({
      company: { id: 2, name: "شركة ثانية", currency_code: "EGP", country: "EG" },
      branch: { id: 9, name: "الفرع الرئيسي", is_main: true },
      manager: { id: 7, username: "mgr", created: true },
      fiscal_year: { id: 4, name: "2026", periods: 12 },
      accounts: 54,
      modules: ["core", "retail"],
      warnings: [],
    });
    render(
      <MemoryRouter>
        <PermissionsProvider>
          <CompaniesPage />
        </PermissionsProvider>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByText("+ شركة جديدة"));

    const nameInput = await screen.findByLabelText("اسم الشركة *");
    fireEvent.change(nameInput, { target: { value: "شركة ثانية" } });
    fireEvent.change(screen.getByLabelText("اسم المستخدم *"), { target: { value: "mgr" } });
    fireEvent.change(screen.getByLabelText("كلمة المرور *"), { target: { value: "Pass-1234-x" } });
    fireEvent.click(screen.getByText("إنشاء الشركة كاملة"));

    await waitFor(() => expect(apiPost).toHaveBeenCalledTimes(1));
    const [path, body] = vi.mocked(apiPost).mock.calls[0];
    expect(path).toBe("/core/companies/create-with-setup/");
    expect(body).toMatchObject({
      name: "شركة ثانية",
      currency_code: "EGP",
      country: "EG",
      manager_data: { username: "mgr", password: "Pass-1234-x" },
    });

    await waitFor(() => expect(screen.getByText(/بإعدادها الكامل/)).toBeTruthy());
    expect(screen.getByText(/دليل الحسابات: 54 حسابًا/)).toBeTruthy();
    expect(screen.getByText(/المدير: mgr/)).toBeTruthy();
  });

  it("يرسل شهر بداية السنة المالية المختار مع الإعداد الكامل", async () => {
    authState.user = { ...authState.user, is_superuser: true };
    vi.mocked(apiPost).mockResolvedValue({
      company: { id: 3, name: "شركة يوليو", currency_code: "EGP", country: "EG" },
      branch: { id: 10, name: "الفرع الرئيسي", is_main: true },
      manager: { id: 8, username: "mgr2", created: true },
      fiscal_year: { id: 5, name: "2026/2027", periods: 12 },
      accounts: 54,
      modules: ["core"],
      warnings: [],
    });
    render(
      <MemoryRouter>
        <PermissionsProvider>
          <CompaniesPage />
        </PermissionsProvider>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByText("+ شركة جديدة"));

    fireEvent.change(await screen.findByLabelText("اسم الشركة *"), { target: { value: "شركة يوليو" } });
    fireEvent.change(screen.getByLabelText("شهر بداية السنة المالية *"), { target: { value: "7" } });
    fireEvent.change(screen.getByLabelText("اسم المستخدم *"), { target: { value: "mgr2" } });
    fireEvent.change(screen.getByLabelText("كلمة المرور *"), { target: { value: "Pass-1234-x" } });
    fireEvent.click(screen.getByText("إنشاء الشركة كاملة"));

    await waitFor(() => expect(apiPost).toHaveBeenCalledTimes(1));
    const [path, body] = vi.mocked(apiPost).mock.calls[0];
    expect(path).toBe("/core/companies/create-with-setup/");
    expect(body).toMatchObject({ name: "شركة يوليو", fiscal_year_start_month: 7 });
  });

  it("أسماء الأنشطة عربية بلا إنجليزي", async () => {
    authState.user = { ...authState.user, is_superuser: true };
    mockedGet.mockImplementation((path: string) => {
      if (path.startsWith("/core/companies/eligible-managers")) return Promise.resolve([]);
      if (path.startsWith("/core/companies")) return Promise.resolve([company]);
      if (path.startsWith("/modules/activities"))
        return Promise.resolve([
          { code: "retail", name_ar: "تجارة وتجزئة", name_en: "Retail & Trade" },
        ]);
      return Promise.resolve([]);
    });
    render(
      <MemoryRouter>
        <PermissionsProvider>
          <CompaniesPage />
        </PermissionsProvider>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByText("+ شركة جديدة"));
    await waitFor(() => expect(screen.getByText("تجارة وتجزئة")).toBeTruthy());
    expect(screen.queryByText(/Retail/)).toBeNull();
  });

  it("يعرض رسالة الخادم عند رفض الإنشاء", async () => {
    authState.user = { ...authState.user, is_superuser: true };
    vi.mocked(apiPost).mockRejectedValue(new Error("توجد شركة بهذا الاسم بالفعل"));
    render(
      <MemoryRouter>
        <PermissionsProvider>
          <CompaniesPage />
        </PermissionsProvider>
      </MemoryRouter>,
    );
    fireEvent.click(await screen.findByText("+ شركة جديدة"));
    fireEvent.change(await screen.findByLabelText("اسم الشركة *"), {
      target: { value: "شركة الاختبار" },
    });
    fireEvent.change(screen.getByLabelText("اسم المستخدم *"), { target: { value: "mgr2" } });
    fireEvent.change(screen.getByLabelText("كلمة المرور *"), { target: { value: "Pass-1234-x" } });
    fireEvent.click(screen.getByText("إنشاء الشركة كاملة"));

    await waitFor(() => expect(screen.getByText("توجد شركة بهذا الاسم بالفعل")).toBeTruthy());
  });
});

describe("شركة: طريقة تقييم المخزون الافتراضية", () => {
  // الحقل كان في الموديل والـserializer وبلا شاشة، فما كانش في سبيل
  // لتغيير الافتراضي غير صنف صنف.
  it("يعرض الطريقة الحالية ويرسل التغيير إلى الخادم", async () => {
    authState.user = { ...authState.user, is_superuser: false };
    permState.canManage = true;
    render(
      <MemoryRouter>
        <CompaniesPage />
      </MemoryRouter>,
    );
    const select = (await screen.findByLabelText(/طريقة تقييم المخزون الافتراضية/)) as HTMLSelectElement;
    // الشركة في الاختبار بلا طريقة مخزّنة ⇒ الافتراضي FIFO.
    expect(select.value).toBe("FIFO");
    expect(screen.getByRole("option", { name: /المتوسط المرجح المتحرك/ })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: /التكلفة المعيارية/ })).toBeInTheDocument();

    fireEvent.change(select, { target: { value: "STD" } });

    await waitFor(() =>
      expect(vi.mocked(apiPatch)).toHaveBeenCalledWith("/core/companies/1/", {
        default_cost_method: "STD",
      }),
    );
  });

  it("يعرض رسالة رفض الخادم كما هي (أصناف وارثة لها مخزون)", async () => {
    authState.user = { ...authState.user, is_superuser: false };
    permState.canManage = true;
    vi.mocked(apiPatch).mockRejectedValueOnce(
      new Error(
        "لا يمكن تغيير طريقة التقييم الافتراضية وأمامها أصناف بلا طريقة خاصة لها مخزون قائم — اضبط طريقة الصنف صراحةً أو صفّر مخزونه أولًا.",
      ),
    );
    render(
      <MemoryRouter>
        <CompaniesPage />
      </MemoryRouter>,
    );
    fireEvent.change(await screen.findByLabelText(/طريقة تقييم المخزون الافتراضية/), {
      target: { value: "AVG" },
    });

    await waitFor(() =>
      expect(screen.getByText(/لا يمكن تغيير طريقة التقييم الافتراضية/)).toBeInTheDocument(),
    );
  });
});
