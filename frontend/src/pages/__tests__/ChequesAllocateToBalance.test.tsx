// شيك بلا خطة فواتير كان يُرفض 400: الحقل `allocate_to_balance` ما كانش
// يُرسل أصلًا. الشاشة تبعت الآن قرارًا صريحًا: خطة ⇒ false، بلا خطة ⇒ true،
// ويمكن للمستخدم إلغاء الخانة فيُرسل false بلا خطة (رصيد حر).
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiGet: vi.fn(), apiPost: vi.fn() };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1, branch: 1 },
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

import { apiGet, apiPost } from "../../api";
import ChequesPage from "../cheques/Cheques";

beforeEach(() => {
  vi.mocked(apiGet).mockImplementation((path: string) => {
    if (path.startsWith("/cheques/cheques/due/")) {
      return Promise.resolve({
        due_today: [],
        overdue: [],
        due_soon: [],
        under_collection_overdue: [],
        under_collection: [],
        counts: {},
        has_next: {},
      } as never);
    }
    if (path.startsWith("/partners/customers/")) {
      return Promise.resolve([{ id: 5, name: "عميل الاختبار" }] as never);
    }
    if (path.startsWith("/partners/suppliers/")) return Promise.resolve([] as never);
    if (path.startsWith("/treasury/accounts/")) {
      return Promise.resolve([{ id: 3, name: "البنك", kind: "BANK" }] as never);
    }
    if (path.includes("/invoices/")) return Promise.resolve([] as never);
    return Promise.resolve([] as never);
  });
  vi.mocked(apiPost).mockResolvedValue({ id: 1 } as never);
});

async function fillCheque() {
  const number = (await screen.findByLabelText(/رقم الشيك/)) as HTMLInputElement;
  fireEvent.change(number, { target: { value: "CH-1" } });
  fireEvent.change(screen.getByLabelText(/البنك المسحوب عليه/), { target: { value: "بنك مصر" } });
  fireEvent.change(screen.getByLabelText(/^المبلغ/), { target: { value: "1000" } });
  fireEvent.change(screen.getByLabelText("النوع"), { target: { value: "RECEIVED" } });
  await waitFor(() => expect(screen.getByText("عميل الاختبار")).toBeTruthy());
  fireEvent.change(screen.getByLabelText("العميل"), { target: { value: "5" } });
  fireEvent.change(screen.getByLabelText(/حساب البنك/), { target: { value: "3" } });
  fireEvent.click(screen.getByRole("button", { name: /تسجيل الشيك/ }));
}

const bodyOf = (call: number) => vi.mocked(apiPost).mock.calls[call][1] as Record<string, unknown>;

describe("شيك وارد — قرار مكان المبلغ", () => {
  it("بلا خطة يبعت allocate_to_balance=true صريحًا", async () => {
    render(
      <MemoryRouter initialEntries={["/cheques/new"]}>
        <ChequesPage />
      </MemoryRouter>,
    );
    await fillCheque();
    await waitFor(() => expect(vi.mocked(apiPost)).toHaveBeenCalledTimes(1));
    expect(bodyOf(0).allocate_to_balance).toBe(true);
    expect(bodyOf(0).allocations).toBeUndefined();
  });

  it("إلغاء الخانة يبعت false بلا خطة (رصيد حر)", async () => {
    render(
      <MemoryRouter initialEntries={["/cheques/new"]}>
        <ChequesPage />
      </MemoryRouter>,
    );
    const box = (await screen.findByLabelText(/الشيك على حساب/)) as HTMLInputElement;
    expect(box.checked).toBe(true);
    fireEvent.click(box);
    await fillCheque();
    await waitFor(() => expect(vi.mocked(apiPost)).toHaveBeenCalledTimes(1));
    expect(bodyOf(0).allocate_to_balance).toBe(false);
  });
});
