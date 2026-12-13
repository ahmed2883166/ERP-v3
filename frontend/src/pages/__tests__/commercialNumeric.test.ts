import { describe, expect, it } from "vitest";
import {
  draftLineError,
  inputValue,
  pricedLineTotal,
  readInput,
} from "../commercial";

describe("حقول رقمية: الفراغ لا يصبح صفرًا", () => {
  it("readInput: الفراغ يعطي NaN لا صفرًا", () => {
    expect(Number.isNaN(readInput(""))).toBe(true);
    expect(Number.isNaN(readInput("   "))).toBe(true);
    expect(readInput("0")).toBe(0);
    expect(readInput("12.5")).toBe(12.5);
  });

  it("inputValue: NaN يُعرض فراغًا، والصفر الصريح يبقى صفرًا", () => {
    expect(inputValue(NaN)).toBe("");
    expect(inputValue(undefined)).toBe("");
    expect(inputValue(null)).toBe("");
    expect(inputValue(0)).toBe(0);
    expect(inputValue(7)).toBe(7);
  });

  it("pricedLineTotal: السطر الفارغ لا يُحسب صفرًا صامتًا ولا يعطي NaN", () => {
    expect(pricedLineTotal({ product: "p1", quantity: 2, unit_price: 10, tax_rate: 0, discount_amount: 0 })).toBe(20);
    expect(
      pricedLineTotal({ product: "p1", quantity: NaN, unit_price: 10, tax_rate: 0, discount_amount: 0 }),
    ).toBe(0);
  });
});

describe("draftLineError: بند بمنتج بلا كمية/سعر صحيح يُسمّى بالسطر", () => {
  const line = (o: Partial<{ product: string; quantity: number; unit_price: number; tax_rate: number }>) => ({
    product: "1",
    quantity: 1,
    unit_price: 5,
    tax_rate: 0,
    ...o,
  });

  it("السطر السليم بلا خطأ", () => {
    expect(draftLineError([line({})], { price: true, tax: true })).toBeNull();
  });

  it("كمية فارغة (NaN) تُرفض بالاسم والرقم", () => {
    expect(draftLineError([line({ quantity: NaN })], { price: true })).toBe("السطر 1: أدخل كمية أكبر من صفر.");
    expect(draftLineError([line({}), line({ quantity: NaN })], { price: true })).toBe(
      "السطر 2: أدخل كمية أكبر من صفر.",
    );
  });

  it("كمية صفر أو سالبة تُرفض", () => {
    expect(draftLineError([line({ quantity: 0 })])).toBe("السطر 1: أدخل كمية أكبر من صفر.");
    expect(draftLineError([line({ quantity: -3 })])).toBe("السطر 1: أدخل كمية أكبر من صفر.");
  });

  it("سعر فارغ (NaN) يُرفض عند تفعيل فحص السعر، والصفر الصريح مقبول", () => {
    expect(draftLineError([line({ unit_price: NaN })], { price: true })).toBe("السطر 1: أدخل سعرًا صحيحًا.");
    expect(draftLineError([line({ unit_price: 0 })], { price: true })).toBeNull();
  });

  it("نسبة ضريبة فارغة تُرفض عند تفعيل الفحص", () => {
    expect(draftLineError([line({ tax_rate: NaN })], { tax: true })).toBe("السطر 1: نسبة الضريبة بين 0 و100.");
  });

  it("سطر بلا منتج لا يُفحص (يُسقَط أصلًا)", () => {
    expect(draftLineError([line({ product: "", quantity: NaN })], { price: true })).toBeNull();
  });
});
