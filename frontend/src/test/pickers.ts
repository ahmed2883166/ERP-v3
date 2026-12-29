import { fireEvent, screen, within } from "@testing-library/react";

/**
 * يختار من منتقي البحث (SearchSelect) بنفس طريقة المستخدم:
 * يكتب في الخانة، ثم ينقر الخيار اللي فيه النص المطلوب.
 *
 * بديل `fireEvent.change(select, { target: { value } })` القديم بعد ما
 * قوايم الاختيار بقت بحث بالكتابة (٢٩/١٢).
 */
export function pickSearchOption(input: HTMLElement, text: string): HTMLElement {
  fireEvent.focus(input);
  // الشرطة والفواصل مش جزء من نص البحث داخل المكوّن، فنكتب الكلمات وحدها.
  const query = text.replace(/[—–\-،,]+/g, " ").replace(/\s+/g, " ").trim();
  fireEvent.change(input, { target: { value: query } });
  const listId = input.getAttribute("aria-controls");
  const list = listId ? document.getElementById(listId) : null;
  if (!list) {
    throw new Error(`قائمة منتقي البحث لم تُفتح عند البحث بـ«${text}»`);
  }
  const options = within(list).getAllByRole("option");
  const chosen = options.find((option) => (option.textContent ?? "").includes(text));
  if (!chosen) {
    throw new Error(
      `لا يوجد خيار فيه «${text}» — المتاح: ${options
        .map((option) => option.textContent)
        .join(" | ")}`,
    );
  }
  fireEvent.click(chosen);
  return chosen;
}

/** نفس الاختيار، والخانة تُجاب من نص الـlabel بتاعها. */
export function pickSearchByLabel(label: RegExp | string, text: string): HTMLElement {
  // القايمة المفتوحة نفسها عليها aria-label فيه اسم الحانة، فنختار
  // الخانة (combobox) لو النص طابق أكتر من عنصر.
  const candidates = screen.getAllByLabelText(label);
  const input =
    candidates.find((element) => element.getAttribute("role") === "combobox") ??
    candidates[0];
  return pickSearchOption(input as HTMLElement, text);
}
