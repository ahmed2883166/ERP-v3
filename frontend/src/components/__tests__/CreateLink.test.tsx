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
