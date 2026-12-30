import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { DateInput } from "../DateInput";

const field = () => screen.getByPlaceholderText("يوم/شهر/سنة");

describe("DateInput — خانة التاريخ الموحّدة dd/mm/yyyy", () => {
  it("يعرض قيمة ISO القادمة من الـAPI بصيغة dd/mm/yyyy", () => {
    render(<DateInput value="2026-12-05" onChange={() => {}} />);
    expect(screen.getByDisplayValue("05/12/2026")).toBeInTheDocument();
  });

  it("يرسل ISO عند الكتابة بالسلاش", () => {
    const onChange = vi.fn();
    render(<DateInput value="" onChange={onChange} />);
    fireEvent.change(field(), { target: { value: "15/12/2026" } });
    expect(onChange).toHaveBeenLastCalledWith("2026-12-15");
  });

  it("يقبل الشرطة والنقطة وبلا فاصل وبيوم أو شهر بخانة واحدة", () => {
    const onChange = vi.fn();
    render(<DateInput value="" onChange={onChange} />);
    fireEvent.change(field(), { target: { value: "15-12-2026" } });
    expect(onChange).toHaveBeenLastCalledWith("2026-12-15");
    fireEvent.change(field(), { target: { value: "5.1.2027" } });
    expect(onChange).toHaveBeenLastCalledWith("2027-01-05");
    fireEvent.change(field(), { target: { value: "15122026" } });
    expect(onChange).toHaveBeenLastCalledWith("2026-12-15");
    fireEvent.change(field(), { target: { value: "15/12/26" } });
    expect(onChange).toHaveBeenLastCalledWith("2026-12-15");
  });

  it("يقبل الأرقام الهندية ويكتبها لاتينية", () => {
    const onChange = vi.fn();
    render(<DateInput value="" onChange={onChange} />);
    fireEvent.change(field(), { target: { value: "١٥/١٢/٢٠٢٦" } });
    expect(onChange).toHaveBeenLastCalledWith("2026-12-15");
    expect(screen.getByDisplayValue("15/12/2026")).toBeInTheDocument();
  });

  it("يقبل لصق تاريخ ISO ويعرضه dd/mm/yyyy", () => {
    const onChange = vi.fn();
    render(<DateInput value="" onChange={onChange} />);
    fireEvent.change(field(), { target: { value: "2026-02-01" } });
    expect(onChange).toHaveBeenLastCalledWith("2026-02-01");
    expect(screen.getByDisplayValue("01/02/2026")).toBeInTheDocument();
  });

  it("لا يرسل شيئًا للكتابة الناقصة", () => {
    const onChange = vi.fn();
    render(<DateInput value="" onChange={onChange} />);
    fireEvent.change(field(), { target: { value: "15/1" } });
    expect(onChange).not.toHaveBeenCalled();
  });

  it("يرفض التاريخ غير الحقيقي ويعلّم الخانة", () => {
    const onChange = vi.fn();
    render(<DateInput value="" onChange={onChange} />);
    fireEvent.change(field(), { target: { value: "31/02/2026" } });
    expect(onChange).not.toHaveBeenCalled();
    expect(field()).toHaveAttribute("aria-invalid", "true");
  });

  it("يوحّد العرض عند الخروج من الخانة", () => {
    const onChange = vi.fn();
    render(<DateInput value="" onChange={onChange} />);
    fireEvent.change(field(), { target: { value: "5/1/2026" } });
    fireEvent.blur(field());
    expect(screen.getByDisplayValue("05/01/2026")).toBeInTheDocument();
    expect(onChange).toHaveBeenLastCalledWith("2026-01-05");
  });

  it("يمسح القيمة حين تُفرَّغ الخانة", () => {
    const onChange = vi.fn();
    render(<DateInput value="2026-12-05" onChange={onChange} />);
    fireEvent.change(field(), { target: { value: "" } });
    expect(onChange).toHaveBeenLastCalledWith("");
  });

  it("يتزامن مع تغيّر القيمة من الخارج (تحميل مستند أو تصفير الفورم)", () => {
    const { rerender } = render(<DateInput value="2026-12-05" onChange={() => {}} />);
    rerender(<DateInput value="2027-03-09" onChange={() => {}} />);
    expect(screen.getByDisplayValue("09/03/2027")).toBeInTheDocument();
    rerender(<DateInput value="" onChange={() => {}} />);
    expect(field()).toHaveValue("");
  });

  it("الخانة لاتجاه LTR داخل نموذج RTL", () => {
    render(<DateInput value="2026-12-05" onChange={() => {}} />);
    expect(field()).toHaveAttribute("dir", "ltr");
    expect(field()).toHaveAttribute("inputmode", "numeric");
  });

  it("القيمة اللي بتتحفظ تفضل ISO زي ما جت — العرض يوم/شهر/سنة مش بيتحفظ", () => {
    const onChange = vi.fn();
    render(<DateInput value="2026-12-29" onChange={onChange} />);
    const field = screen.getByRole("textbox") as HTMLInputElement;
    // العرض مصري.
    expect(field.value).toBe("29/12/2026");
    // الخروج من الخانة من غير تعديل لا يغيّر القيمة ولا يبعت نص العرض.
    fireEvent.blur(field);
    expect(onChange).not.toHaveBeenCalled();
    // الكتابة بالصيغة المصرية تُرجع ISO نفسه للـAPI.
    fireEvent.change(field, { target: { value: "05/01/2027" } });
    expect(onChange).toHaveBeenLastCalledWith("2027-01-05");
  });
});
