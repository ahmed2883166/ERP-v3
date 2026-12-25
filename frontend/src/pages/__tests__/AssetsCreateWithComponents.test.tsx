// بند ١٩: إنشاء أصل بمكوّناته من نموذج الإنشاء — كان الخادم يدعم المكوّنات
// والشاشة تعرض الاستبدال فقط، فلا سبيل لتعريف أصل بمكوّناته من البداية.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  const categoriesList = vi.fn(() =>
    Promise.resolve([{ id: 1, code: "100", name_ar: "سيارات", parent: null }]),
  );
  const assetsCreate = vi.fn(() => Promise.resolve({ id: 9, code: "100-0001" }));
  const componentsCreate = vi.fn(() => Promise.resolve({ id: 41 }));
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    assetsApi: {
      ...original.assetsApi,
      categories: { list: categoriesList },
      assets: { ...original.assetsApi.assets, create: assetsCreate },
      components: { ...original.assetsApi.components, create: componentsCreate },
      counts: { list: vi.fn(() => Promise.resolve([])) },
    },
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

import { apiGet, assetsApi } from "../../api";
import RegisterPage from "../assets/Assets";

beforeEach(() => {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.startsWith("/core/branches/")) {
      return Promise.resolve([{ id: 1, name: "الفرع الرئيسي" }] as never);
    }
    return Promise.resolve([] as never);
  });
});

describe("إنشاء أصل ثابت بمكوّناته", () => {
  it("ينشئ الأصل ثم يسجّل كل مكوّن على معرّفه", async () => {
    render(
      <MemoryRouter initialEntries={["/assets/register/new"]}>
        <RegisterPage />
      </MemoryRouter>,
    );

    fireEvent.change(await screen.findByLabelText("الفرع"), { target: { value: "1" } });
    fireEvent.change(await screen.findByLabelText("الفئة (من شجرة التصنيفات)"), {
      target: { value: "1" },
    });
    fireEvent.change(screen.getByLabelText("التكلفة الأصلية"), { target: { value: "1000" } });

    fireEvent.click(screen.getByRole("button", { name: "+ إضافة مكوّن" }));
    fireEvent.change(screen.getByLabelText("كود المكوّن 1"), { target: { value: "M-1" } });
    fireEvent.change(screen.getByLabelText("اسم المكوّن 1"), { target: { value: "محرك" } });
    fireEvent.change(screen.getByLabelText("تكلفة المكوّن 1"), { target: { value: "300" } });
    fireEvent.change(screen.getByLabelText("عمر المكوّن 1"), { target: { value: "24" } });
    // التكلفة الكلية 1000 والموزّع 300 — الباقي للجزء الأساسي.
    expect(screen.getByText(/الموزّع على المكونات: 300\.00/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "إنشاء الأصل" }));

    // طلب واحد: المكوّنات تُنشأ مع الأصل (components_data) لا بطلبات تالية،
    // فلا توجد حالة «أصل اتخلق ومكوّناته لأ».
    await waitFor(() => expect(vi.mocked(assetsApi.assets.create)).toHaveBeenCalledTimes(1));
    const body = vi.mocked(assetsApi.assets.create).mock.calls[0][0] as {
      components_data?: unknown[];
    };
    expect(body.components_data).toEqual([
      { code: "M-1", name_ar: "محرك", original_cost: 300, useful_life_months: 24 },
    ]);
    expect(vi.mocked(assetsApi.components.create)).not.toHaveBeenCalled();
  });

  it("يرفض مكوّنات مجموعها أكبر من تكلفة الأصل بلا إرسال", async () => {
    render(
      <MemoryRouter initialEntries={["/assets/register/new"]}>
        <RegisterPage />
      </MemoryRouter>,
    );
    fireEvent.change(await screen.findByLabelText("الفرع"), { target: { value: "1" } });
    fireEvent.change(await screen.findByLabelText("الفئة (من شجرة التصنيفات)"), {
      target: { value: "1" },
    });
    fireEvent.change(screen.getByLabelText("التكلفة الأصلية"), { target: { value: "100" } });
    fireEvent.click(screen.getByRole("button", { name: "+ إضافة مكوّن" }));
    fireEvent.change(screen.getByLabelText("كود المكوّن 1"), { target: { value: "M-2" } });
    fireEvent.change(screen.getByLabelText("اسم المكوّن 1"), { target: { value: "صندوق" } });
    fireEvent.change(screen.getByLabelText("تكلفة المكوّن 1"), { target: { value: "150" } });
    fireEvent.click(screen.getByRole("button", { name: "إنشاء الأصل" }));

    expect(await screen.findByText(/أكبر من تكلفة الأصل/)).toBeTruthy();
    // الزيادة تُعرض صريحة لا «الباقي (٥٠٠٫٠٠)» بين قوسين.
    expect(screen.getByText(/المكونات تزيد 50\.00 عن تكلفة الأصل/)).toBeTruthy();
    expect(screen.queryByText(/الباقي للجزء الأساسي/)).toBeNull();
    expect(vi.mocked(assetsApi.assets.create)).not.toHaveBeenCalled();
  });
});
