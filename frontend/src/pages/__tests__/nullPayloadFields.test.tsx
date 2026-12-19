// إثبات: الواجهة لا ترسل null صريحًا لحقل رقمي في الخادم default=0 وnull=False.
//
// شاشة العربيات كانت تبني الحمولة بـ`vehicle.capacity_kg || null` لأربعة
// حقول أرقام في الموديل `default=0` و`null=False`، فيرفضها المسلسل 400
// («لا يمكن لهذا الحقل أن يكون فارغاً null») ويتعذّر حفظ العربية إلا لو
// ملأ المستخدم الحمولة والعداد ودورية الصيانة وعداد آخر صيانة.
// الإصلاح: undefined يُسقط المفتاح من JSON فيطبق الخادم الافتراضي 0.
import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn(),
    apiPost: vi.fn(),
    apiPatch: vi.fn(),
    apiDelete: vi.fn(),
  };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1, is_superuser: true },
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

import { apiGet, apiPost } from "../../api";
import { VehiclesDriversPage } from "../logistics/index";

const get = vi.mocked(apiGet);
const post = vi.mocked(apiPost);

/** ما يصل الخادم فعلًا: JSON.stringify يُسقط المفاتيح التي قيمتها undefined. */
function sentBody(payload: unknown): Record<string, unknown> {
  return JSON.parse(JSON.stringify(payload)) as Record<string, unknown>;
}

beforeEach(() => {
  vi.clearAllMocks();
  get.mockResolvedValue([] as never);
  post.mockResolvedValue({} as never);
});

describe("حقول عربية رقمية اختيارية: لا null صريح في الحمولة", () => {
  it("حفظ عربية بلا حمولة ولا عدادات لا يرسل null للحقول الرقمية", async () => {
    render(
      <MemoryRouter>
        <VehiclesDriversPage />
      </MemoryRouter>,
    );

    fireEvent.change(await screen.findByLabelText("رقم اللوحة"), {
      target: { value: "أ ب ج 123" },
    });
    fireEvent.click(screen.getByRole("button", { name: /حفظ العربية/ }));

    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    const [url, payload] = post.mock.calls[0] as [string, Record<string, unknown>];
    expect(url).toBe("/logistics/vehicles/");
    const sent = sentBody(payload);
    for (const field of [
      "capacity_kg",
      "odometer_km",
      "maintenance_interval_km",
      "last_maintenance_km",
    ]) {
      expect(field in sent).toBe(false);
      expect(payload[field]).toBeUndefined();
    }
  });

  it("حفظ عربية بقراءة عداد يرسل الرقم كما هو", async () => {
    render(
      <MemoryRouter>
        <VehiclesDriversPage />
      </MemoryRouter>,
    );

    fireEvent.change(await screen.findByLabelText("رقم اللوحة"), {
      target: { value: "س ص ع 456" },
    });
    fireEvent.change(screen.getByLabelText(/قراءة العداد/), {
      target: { value: "1500" },
    });
    fireEvent.click(screen.getByRole("button", { name: /حفظ العربية/ }));

    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    const [, payload] = post.mock.calls[0] as [string, Record<string, unknown>];
    expect(payload.odometer_km).toBe("1500");
    expect("capacity_kg" in sentBody(payload)).toBe(false);
  });
});
