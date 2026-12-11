// S2-01 / S2-02: تواريخ البداية الافتراضية تُبنى من سنة/شهر/يوم محلية،
// لا من toISOString، حتى لا تنزلق يومًا في توقيت القاهرة (UTC+2).
import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// العملية متاحة وقت التشغيل في vitest، ولا نريد سحب أنواع Node إلى بناء الواجهة.
declare const process: { env: Record<string, string | undefined> };

const ORIGINAL_TZ = process.env.TZ;
process.env.TZ = "Africa/Cairo";

import { isoLocalDate, monthStartISO, todayISO } from "../dates";
import { monthStart, today } from "../pages/commercial";

// لحظة بنفس توقيت القاهرة المطلوب اختباره (UTC+2 في الشتاء).
const cairo = (iso: string) => new Date(iso);

describe("S2-01: أول الشهر بتوقيت القاهرة", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });
  afterAll(() => {
    if (ORIGINAL_TZ === undefined) delete process.env.TZ;
    else process.env.TZ = ORIGINAL_TZ;
  });

  it("الساعة 00:00 يوم 1 ديسمبر تعطي 1 ديسمبر لا 30 نوفمبر", () => {
    vi.setSystemTime(cairo("2026-12-01T00:00:00+02:00"));
    expect(todayISO()).toBe("2026-12-01");
    expect(today()).toBe("2026-12-01");
    expect(monthStartISO()).toBe("2026-12-01");
    expect(monthStart()).toBe("2026-12-01");
  });

  it("بين منتصف الليل والساعة 2 صباحًا يوم 1 من الشهر", () => {
    for (const hhmm of ["00:00", "00:30", "01:00", "01:59", "02:00"]) {
      vi.setSystemTime(cairo(`2026-12-01T${hhmm}:00+02:00`));
      expect(todayISO(), hhmm).toBe("2026-12-01");
      expect(monthStartISO(), hhmm).toBe("2026-12-01");
    }
  });

  it("آخر يوم في الشهر يبقى آخر يوم ولا يقفز لأول الشهر التالي", () => {
    vi.setSystemTime(cairo("2026-11-30T23:30:00+02:00"));
    expect(todayISO()).toBe("2026-11-30");
    expect(monthStartISO()).toBe("2026-11-01");
  });

  it("يناير: أول الشهر لا يرجع 31 ديسمبر من السنة السابقة", () => {
    vi.setSystemTime(cairo("2027-01-01T00:15:00+02:00"));
    expect(todayISO()).toBe("2027-01-01");
    expect(monthStartISO()).toBe("2027-01-01");
  });

  it("فبراير في سنة كبيسة", () => {
    vi.setSystemTime(cairo("2028-02-29T23:59:00+02:00"));
    expect(todayISO()).toBe("2028-02-29");
    expect(monthStartISO()).toBe("2028-02-01");
  });

  it("التوقيت الصيفي المصري (UTC+3) لا يغيّر النتيجة", () => {
    vi.setSystemTime(cairo("2027-07-01T00:20:00+03:00"));
    expect(todayISO()).toBe("2027-07-01");
    expect(monthStartISO()).toBe("2027-07-01");
  });

  it("isoLocalDate تُبنى من مكوّنات التاريخ المحلي", () => {
    expect(isoLocalDate(cairo("2026-03-05T01:00:00+02:00"))).toBe("2026-03-05");
  });
});
