// بند ٧/٨: /permissions/me/ كان يُطلب مرتين عند الدخول — مرة قبل حسم الفرع
// النشط ومرة بعد أن يحسمه App من قائمة الفروع. الفرع يُحسم الآن مع الجلسة.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ post: vi.fn() }));

vi.mock("../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../api")>();
  return { ...original, apiPost: mocks.post, ensureCsrfCookie: vi.fn().mockResolvedValue(undefined) };
});

import { AuthProvider, useAuth } from "../auth";

function Probe() {
  const { login } = useAuth();
  return <button onClick={() => void login("ahmed", "pw")}>دخول</button>;
}

describe("بدء الجلسة", () => {
  beforeEach(() => {
    localStorage.clear();
    mocks.post.mockReset();
  });

  it("يحفظ فرع المستخدم كفرع نشط فور الدخول", async () => {
    mocks.post.mockResolvedValue({
      user: { id: 1, company: 42, branch: 7, username: "ahmed" },
      auth_mode: "session",
    });
    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "دخول" }));
    await waitFor(() => expect(localStorage.getItem("erp_branch")).toBe("7"));
  });

  it("لا يغيّر فرعًا اختاره المستخدم من قبل", async () => {
    localStorage.setItem("erp_branch", "3");
    mocks.post.mockResolvedValue({
      user: { id: 1, company: 42, branch: 7, username: "ahmed" },
      auth_mode: "session",
    });
    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "دخول" }));
    await waitFor(() => expect(mocks.post).toHaveBeenCalled());
    expect(localStorage.getItem("erp_branch")).toBe("3");
  });
});
