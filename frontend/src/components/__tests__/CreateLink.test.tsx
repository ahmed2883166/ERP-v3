import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

// الصلاحيات تأتي من السياق — نستبدلها بحالة ثابتة لكل اختبار.
const perms = { roles: [] as string[], permissions: [] as string[], loading: false, hasPerm: (_code: string) => false };
vi.mock("../../permissions", () => ({
  usePermissions: () => perms,
}));

const { CreateLink } = await import("../ui");

function renderLink(permsList: string[], to = "/retail/products/new") {
  perms.permissions = permsList;
  perms.hasPerm = (code: string) => permsList.includes(code);
  return render(
    <MemoryRouter>
      <CreateLink className="btn btn-primary" to={to}>
        + جديد
      </CreateLink>
    </MemoryRouter>,
  );
}

describe("CreateLink — بوابة زر «+ جديد» (بند 52)", () => {
  it("يظهر لمن يملك صلاحية إنشاء الموديول", () => {
    renderLink(["retail:create"]);
    expect(screen.getByText("+ جديد")).toBeInTheDocument();
  });

  it("يختفي لمن لا يملك صلاحية الإنشاء", () => {
    renderLink(["retail:view"]);
    expect(screen.queryByText("+ جديد")).toBeNull();
  });

  it("صلاحية موديول آخر لا تفتح الرابط", () => {
    renderLink(["purchasing:create"]);
    expect(screen.queryByText("+ جديد")).toBeNull();
  });

  it.each([
    ["/tax/vat-return/new", "tax:manage"],
    ["/currency/new", "currency:manage"],
    ["/price-lists/new", "price_lists:create"],
    ["/cost-centers/new", "cost_centers:create"],
    ["/cash_commitments/new", "cash_commitments:create"],
  ])("requires %s's management permission and company-wide scope", (to, manage) => {
    const { unmount } = renderLink([manage], to);
    expect(screen.queryByRole("link", { name: "+ جديد" })).toBeNull();
    unmount();
    renderLink([manage, "core:branch_all"], to);
    expect(screen.getByRole("link", { name: "+ جديد" })).toBeVisible();
  });

  it("uses the Zakat API's tax permission, not an integrations permission", () => {
    const { unmount } = renderLink(["integrations:manage", "core:branch_all"], "/integrations/zakat/new");
    expect(screen.queryByRole("link", { name: "+ جديد" })).toBeNull();
    unmount();
    renderLink(["tax:manage"], "/integrations/zakat/new");
    expect(screen.getByRole("link", { name: "+ جديد" })).toBeVisible();
  });

  it.each([
    ["/treasury/movements/new", "treasury"],
    ["/treasury/transfers/new", "treasury"],
    ["/treasury/fx/new", "treasury"],
    ["/purchasing/payments/new", "purchasing"],
    ["/purchasing/supplier-advances/new", "purchasing"],
    ["/contracting/retention-releases/new", "contracting"],
  ])("requires the posting permission for %s", (to, module) => {
    const { unmount } = renderLink([`${module}:create`], to);
    expect(screen.queryByRole("link", { name: "+ جديد" })).toBeNull();
    unmount();
    renderLink([`${module}:post`], to);
    expect(screen.getByRole("link", { name: "+ جديد" })).toBeVisible();
  });

  it("يختفي أثناء تحميل الصلاحيات بدل أن يومض ثم يختفي", () => {
    perms.loading = true;
    render(
      <MemoryRouter>
        <CreateLink to="/hr/employees/new">+ جديد</CreateLink>
      </MemoryRouter>,
    );
    expect(screen.queryByText("+ جديد")).toBeNull();
    perms.loading = false;
  });
});
