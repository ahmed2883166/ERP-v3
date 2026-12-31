import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { DateTimeInput } from "../DateTimeInput";
import { TimeInput } from "../TimeInput";

const field = () => screen.getByPlaceholderText("يوم/شهر/سنة ساعة:دقيقة") as HTMLInputElement;
const timeField = () => screen.getByPlaceholderText("ساعة:دقيقة") as HTMLInputElement;

describe("DateTimeInput — خانة تاريخ ووقت موحّدة", () => {
  it("يعرض قيمة الـAPI بصيغة يوم/شهر/سنة ساعة:دقيقة", () => {
    render(<DateTimeInput value="2026-12-29T14:30" onChange={() => {}} />);
    expect(field().value).toBe("29/12/2026 14:30");
  });

  it("يرسل نفس صيغة datetime-local اللي الباك إند بيستقبلها", () => {
    const onChange = vi.fn();
    render(<DateTimeInput value="" onChange={onChange} />);
    fireEvent.change(field(), { target: { value: "29/12/2026 14:30" } });
    expect(onChange).toHaveBeenLastCalledWith("2026-12-29T14:30");
  });

  it("يقبل الكتابة بلا فاصل للوقت (1430) وبأرقام هندية", () => {
    const onChange = vi.fn();
    render(<DateTimeInput value="" onChange={onChange} />);
    fireEvent.change(field(), { target: { value: "٢٩/١٢/٢٠٢٦ 1430" } });
    expect(onChange).toHaveBeenLastCalledWith("2026-12-29T14:30");
  });

  it("تاريخ بلا وقت يُحسب منتصف الليل، والوقت غير الحقيقي يُرفض", () => {
    const onChange = vi.fn();
    render(<DateTimeInput value="" onChange={onChange} />);
    fireEvent.change(field(), { target: { value: "29/12/2026" } });
    expect(onChange).toHaveBeenLastCalledWith("2026-12-29T00:00");
    fireEvent.change(field(), { target: { value: "29/12/2026 25:00" } });
    expect(onChange).toHaveBeenLastCalledWith("");
    expect(field().getAttribute("aria-invalid")).toBe("true");
  });

  it("يوحّد العرض عند الخروج، ولا يبعت حاجة لو الخانة اتفضّت", () => {
    const onChange = vi.fn();
    render(<DateTimeInput value="2026-12-29T09:05" onChange={onChange} />);
    fireEvent.blur(field());
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.change(field(), { target: { value: "" } });
    expect(onChange).toHaveBeenLastCalledWith("");
  });
});

describe("TimeInput — خانة وقت 24 ساعة", () => {
  it("يعرض الوقت كما هو ويكتبه بصيغة ساعة:دقيقة", () => {
    render(<TimeInput value="14:30" onChange={() => {}} />);
    expect(timeField().value).toBe("14:30");
  });

  it("يقبل 1430 ويحوّلها 14:30، ويرفض 25:00", () => {
    const onChange = vi.fn();
    render(<TimeInput value="" onChange={onChange} />);
    fireEvent.change(timeField(), { target: { value: "1430" } });
    expect(onChange).toHaveBeenLastCalledWith("14:30");
    fireEvent.change(timeField(), { target: { value: "25:00" } });
    expect(onChange).toHaveBeenLastCalledWith("");
  });
});
