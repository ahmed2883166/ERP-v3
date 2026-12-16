// لا رفض قبل وصول الصلاحيات: بين اكتمال الدخول ووصول /permissions/me/ كانت
// القائمة فارغة وloading=false، فتومض «ليس لديك صلاحية» للمدير.
import { describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";

vi.mock("../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../api")>();
  return { ...original, apiGet: vi.fn() };
});
vi.mock("../auth", () => ({
  useAuth: () => ({ authed: true, loading: false }),
}));

import { apiGet } from "../api";
import { PermissionsProvider, usePermissions } from "../permissions";

function Probe() {
  const { loading, hasPerm } = usePermissions();
  if (loading) return <div>جارٍ التحقق</div>;
  return <div>{hasPerm("hr:view") ? "مسموح" : "ممنوع"}</div>;
}

describe("PermissionsProvider — حالة التحميل", () => {
  it("يعرض التحميل حتى تصل الصلاحيات ثم يسمح", async () => {
    let resolve!: (v: unknown) => void;
    vi.mocked(apiGet).mockReturnValue(new Promise((r) => { resolve = r; }) as never);
    render(
      <PermissionsProvider>
        <Probe />
      </PermissionsProvider>,
    );
    expect(screen.getByText("جارٍ التحقق")).toBeInTheDocument();
    expect(screen.queryByText("ممنوع")).not.toBeInTheDocument();
    resolve({ roles: ["admin"], permissions: ["hr:view"], company_permissions: [] });
    await waitFor(() => expect(screen.getByText("مسموح")).toBeInTheDocument());
  });

  it("بعد التحميل يرفض الصلاحية غير الممنوحة", async () => {
    vi.mocked(apiGet).mockResolvedValue({
      roles: ["sales"],
      permissions: ["retail:view"],
      company_permissions: [],
    } as never);
    render(
      <PermissionsProvider>
        <Probe />
      </PermissionsProvider>,
    );
    await waitFor(() => expect(screen.getByText("ممنوع")).toBeInTheDocument());
  });
});
