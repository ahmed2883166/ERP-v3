import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const loginMock = vi.fn();
const completeMfaMock = vi.fn();
const loginWithTokenMock = vi.fn();

vi.mock("../../auth", () => ({
  useAuth: () => ({
    login: loginMock,
    completeMfa: completeMfaMock,
    loginWithToken: loginWithTokenMock,
  }),
}));

vi.mock("../../api", async (importOriginal) => {
  const original = await importOriginal<typeof import("../../api")>();
  return { ...original, apiPost: vi.fn() };
});

import LoginPage from "../Login";
import { apiPost } from "../../api";

const user = { id: 1, username: "root", is_superuser: true };

function renderLogin() {
  return render(
    <MemoryRouter>
      <LoginPage />
    </MemoryRouter>,
  );
}

function submitCredentials() {
  fireEvent.change(screen.getByLabelText("اسم المستخدم"), { target: { value: "root" } });
  fireEvent.change(screen.getByLabelText("كلمة المرور"), { target: { value: "Pass-1234-x" } });
  fireEvent.click(screen.getByRole("button", { name: "دخول" }));
}

describe("MFA — صفحة الدخول", () => {
  beforeEach(() => {
    loginMock.mockReset();
    completeMfaMock.mockReset();
    loginWithTokenMock.mockReset();
    vi.mocked(apiPost).mockReset();
  });

  it("كلمة المرور وحدها لا تدخل: تظهر خطوة الكود ثم يكتمل الدخول", async () => {
    loginMock.mockResolvedValue({ kind: "mfa", challengeToken: "challenge-1" });
    completeMfaMock.mockResolvedValue(undefined);
    renderLogin();

    submitCredentials();
    await waitFor(() => expect(screen.getByText("التحقق بخطوتين")).toBeInTheDocument());
    expect(loginWithTokenMock).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText(/كود المصادقة/), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "تحقق ودخول" }));
    await waitFor(() => expect(completeMfaMock).toHaveBeenCalledWith("challenge-1", "123456", "totp"));
  });

  it("رمز الاسترجاع يمر بنفس الخطوة بوضع recovery", async () => {
    loginMock.mockResolvedValue({ kind: "mfa", challengeToken: "challenge-2" });
    completeMfaMock.mockResolvedValue(undefined);
    renderLogin();

    submitCredentials();
    await waitFor(() => expect(screen.getByText("التحقق بخطوتين")).toBeInTheDocument());
    fireEvent.click(screen.getByText("فقدت الجهاز؟ استخدم رمز استرجاع"));
    fireEvent.change(screen.getByLabelText(/رمز الاسترجاع/), { target: { value: "AAAAA-BBBBB" } });
    fireEvent.click(screen.getByRole("button", { name: "تحقق ودخول" }));
    await waitFor(() =>
      expect(completeMfaMock).toHaveBeenCalledWith("challenge-2", "AAAAA-BBBBB", "recovery"),
    );
  });

  it("كود خاطئ يعرض رسالة الخادم ويبقي المستخدم في خطوة الكود", async () => {
    loginMock.mockResolvedValue({ kind: "mfa", challengeToken: "challenge-3" });
    completeMfaMock.mockRejectedValue(new Error("الكود غير صحيح. أدخل الكود الحالي من تطبيق المصادقة."));
    renderLogin();

    submitCredentials();
    await waitFor(() => expect(screen.getByText("التحقق بخطوتين")).toBeInTheDocument());
    fireEvent.change(screen.getByLabelText(/كود المصادقة/), { target: { value: "000000" } });
    fireEvent.click(screen.getByRole("button", { name: "تحقق ودخول" }));
    await waitFor(() =>
      expect(screen.getByText(/الكود غير صحيح/)).toBeInTheDocument(),
    );
    expect(screen.getByText("التحقق بخطوتين")).toBeInTheDocument();
  });

  it("المشرف العام الملزَم: QR ثم كود ثم رموز استرجاع ثم جلسة", async () => {
    loginMock.mockResolvedValue({ kind: "enroll", enrollmentToken: "enroll-1", user });
    vi.mocked(apiPost).mockImplementation((path: string) => {
      if (path === "/auth/mfa/setup/") {
        return Promise.resolve({
          username: "root",
          issuer: "ERP-v3",
          secret: "JBSWY3DPEHPK3PXP",
          otpauth_uri: "otpauth://totp/ERP-v3:root?secret=JBSWY3DPEHPK3PXP",
          qr_svg: '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0h1v1z"/></svg>',
        });
      }
      if (path === "/auth/mfa/enable/") {
        return Promise.resolve({
          enrolled: true,
          recovery_codes: ["AAAAA-BBBBB", "CCCCC-DDDDD"],
          token: "session-2",
          user,
        });
      }
      return Promise.reject(new Error(`unexpected ${path}`));
    });

    renderLogin();
    submitCredentials();
    await waitFor(() => expect(screen.getByText("JBSWY3DPEHPK3PXP")).toBeInTheDocument());
    expect(apiPost).toHaveBeenCalledWith("/auth/mfa/setup/", { enrollment_token: "enroll-1" });

    fireEvent.change(screen.getByLabelText(/الكود من التطبيق/), { target: { value: "654321" } });
    fireEvent.click(screen.getByRole("button", { name: "تفعيل المصادقة الثنائية" }));
    await waitFor(() => expect(screen.getByText("AAAAA-BBBBB")).toBeInTheDocument());
    expect(apiPost).toHaveBeenCalledWith("/auth/mfa/enable/", {
      enrollment_token: "enroll-1",
      code: "654321",
    });

    fireEvent.click(screen.getByRole("button", { name: "حفظت الرموز — متابعة" }));
    await waitFor(() => expect(loginWithTokenMock).toHaveBeenCalledWith("session-2", user));
  });
});
