import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { TaxCodesPage } from "./TaxCodes";

const mocks = vi.hoisted(() => ({ permissions: [] as string[], post: vi.fn() }));
vi.mock("../../auth", () => ({ useAuth: () => ({ user: { company: 42 } }) }));
vi.mock("../../permissions", () => ({
  usePermissions: () => ({ loading: false, hasPerm: (code: string) => mocks.permissions.includes(code) }),
}));
vi.mock("./api", async (importOriginal) => ({
  ...await importOriginal<typeof import("./api")>(),
  apiGet: vi.fn().mockResolvedValue([]),
  apiPost: mocks.post,
}));

function renderPage(permissions: string[], path = "/tax/tax-codes") {
  mocks.permissions = permissions;
  mocks.post.mockReset().mockResolvedValue({ id: 1 });
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/tax/tax-codes" element={<TaxCodesPage />} />
        <Route path="/tax/tax-codes/new" element={<TaxCodesPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("Tax code creation", () => {
  it("lets a company administrator open the form and submit a custom decimal rate", async () => {
    renderPage(["tax:view", "tax:manage", "core:branch_all"]);
    const link = screen.getByRole("link", { name: "+ كود ضريبي جديد" });
    expect(link).toHaveClass("btn", "btn-primary");
    fireEvent.click(link);
    fireEvent.change(screen.getByLabelText("الكود"), { target: { value: "CUSTOM-735" } });
    fireEvent.change(screen.getByLabelText("الاسم"), { target: { value: "ضريبة مخصصة" } });
    fireEvent.change(screen.getByLabelText("النسبة %"), { target: { value: "7.35" } });
    fireEvent.click(screen.getByRole("button", { name: "إضافة كود" }));
    await waitFor(() => expect(mocks.post).toHaveBeenCalledWith("/tax/tax-codes/", {
      company: 42,
      code: "CUSTOM-735",
      name: "ضريبة مخصصة",
      rate: "7.35",
      category: "GENERAL",
      is_recoverable: true,
      valid_from: null,
      valid_to: null,
    }));
    expect(await screen.findByRole("link", { name: "+ كود ضريبي جديد" })).toBeVisible();
  });

  it("hides the create link from a branch accountant who can manage tax only in their branch", async () => {
    renderPage(["tax:view", "tax:manage"]);
    await screen.findByText(/لا توجد أكواد بعد/);
    expect(screen.queryByRole("link", { name: "+ كود ضريبي جديد" })).not.toBeInTheDocument();
  });

  it("disables submission for that accountant even on a direct link to the form", async () => {
    renderPage(["tax:view", "tax:manage"], "/tax/tax-codes/new");
    expect(await screen.findByRole("button", { name: "إضافة كود" })).toBeDisabled();
    expect(mocks.post).not.toHaveBeenCalled();
  });
});
