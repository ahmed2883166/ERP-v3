// بند ٦٦: الإرسال المزدوج يكرر المستندات. الحارس يمنع الدخول الثاني قبل أن
// يصل setState — الضغطتان تحدثان في نفس الدورة فالحالة وحدها لا تكفي.
import { describe, expect, it } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { useBusyGuard } from "../hooks/useBusyGuard";

describe("useBusyGuard — منع الإرسال المزدوج", () => {
  it("ضغطتان متتاليتان تُنفّذان العملية مرة واحدة", async () => {
    const { result } = renderHook(() => useBusyGuard());
    let calls = 0;
    let release!: () => void;
    const gate = new Promise<void>((r) => {
      release = r;
    });
    const work = async () => {
      calls += 1;
      await gate;
    };

    let first!: Promise<void>;
    act(() => {
      first = result.current.guard(work);
    });
    // الضغطة الثانية تصل والحارس مقفول
    await act(async () => {
      await result.current.guard(work);
    });
    expect(calls).toBe(1);
    expect(result.current.busy).toBe(true);

    await act(async () => {
      release();
      await first;
    });
    expect(result.current.busy).toBe(false);
  });

  it("بعد انتهاء العملية يُسمح بطلب جديد", async () => {
    const { result } = renderHook(() => useBusyGuard());
    let calls = 0;
    await act(async () => {
      await result.current.guard(async () => {
        calls += 1;
      });
    });
    await act(async () => {
      await result.current.guard(async () => {
        calls += 1;
      });
    });
    await waitFor(() => expect(calls).toBe(2));
  });

  it("الفشل لا يترك الحارس مقفولًا", async () => {
    const { result } = renderHook(() => useBusyGuard());
    await act(async () => {
      await result.current.guard(async () => {
        throw new Error("boom");
      }).catch(() => undefined);
    });
    expect(result.current.busy).toBe(false);
    let ran = false;
    await act(async () => {
      await result.current.guard(async () => {
        ran = true;
      });
    });
    expect(ran).toBe(true);
  });
});
