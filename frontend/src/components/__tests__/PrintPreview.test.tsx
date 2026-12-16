import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { PrintPreview } from "../PrintPreview";
import { apiPost } from "../../api";

vi.mock("../../permissions", () => ({
  usePermissions: () => ({ hasPerm: () => false }),
}));
vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return {
    ...original,
    apiGet: vi.fn().mockResolvedValue({ templates: [], settings: {} }),
    apiPost: vi.fn().mockResolvedValue({}),
  };
});
vi.mock("../../auth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "admin", role: "admin", company: 1 },
    token: "t",
    loading: false,
    login: vi.fn(),
    loginWithToken: vi.fn(),
    logout: vi.fn(),
    refreshMe: vi.fn(),
  }),
}));

describe("fixes19a — معاينة الطباعة", async () => {
  it("lets a reader change their preview without saving a company template", async () => {
    render(<PrintPreview docType="trial_balance" title="ميزان المراجعة" onClose={vi.fn()}>محتوى</PrintPreview>);
    const option = await screen.findByRole("radio", { name: /عصري/ });
    fireEvent.click(option);
    expect(option).toHaveAttribute("aria-checked", "true");
    expect(apiPost).not.toHaveBeenCalled();
  });

  it("تستخدم erp-modal (لا modal الخاصة بـ Bootstrap) وزر «طباعة / حفظ PDF»", async () => {
    const { container } = render(
      <PrintPreview docType="trial_balance" title="ميزان المراجعة" onClose={vi.fn()}>
        <table>
          <thead>
            <tr>
              <th>الحساب</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>الصندوق</td>
            </tr>
          </tbody>
        </table>
      </PrintPreview>,
    );
    expect(container.querySelector(".erp-modal")).not.toBeNull();
    expect(container.querySelector(".erp-modal-backdrop")).not.toBeNull();
    expect(container.querySelector(".modal")).toBeNull();
    expect(container.querySelector(".modal-backdrop")).toBeNull();
    expect(container.querySelector(".modal-body")).toBeNull();
    expect(screen.getByRole("button", { name: "طباعة / حفظ PDF" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "تحميل PDF" })).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("radio", { name: /كلاسيكي/ })).toBeInTheDocument());
  });
});
