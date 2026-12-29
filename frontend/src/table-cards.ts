/**
 * كروت الجداول على الشاشات الضيقة.
 *
 * المعيار المكتوب (`docs/ui-table-standard-ar.md`) بيقيس على سطح المكتب
 * (١٢٠٠px وأكتر). تحته — وعلى الموبايل خصوصًا — جدول بستة أعمدة أو أكتر
 * مستحيل يدخل الشاشة: إما أعمدة تنضغط فتنكسر الكلمة حرفًا تحت حرف، أو تمرير
 * أفقي، والاتنين ممنوعين.
 *
 * الحل: كل صف يتحول كارت، وكل خلية سطر «عنوان: قيمة». العنوان بيتنسخ من
 * `<th>` المقابل وقت الرسم، فمفيش عنوان مكتوب مرتين في كل شاشة، وأي جدول
 * جديد بياخد السلوك ده من غير أي كود إضافي.
 *
 * الشروط: الجدول `.table` وفيه ٦ أعمدة ظاهرة أو أكتر → ياخد `.table-cards`.
 * الشكل نفسه في `tables.css` داخل `@media (max-width: 700px)`.
 */

const CARD_MAX_WIDTH = 700;
const MIN_COLUMNS = 6;

/**
 * عناوين الأعمدة من كل صفوف الرأس، مع تفكيك rowSpan/colSpan.
 * ميزان المراجعة رأسه صفين: «رصيد آخر المدة» فوق «مدين/دائن»، فلازم يطلع
 * «رصيد آخر المدة — مدين»، وإلا الخلية تظهر في الكارت بلا عنوان.
 */
function headerLabels(table: HTMLTableElement): string[] {
  const rows = table.tHead ? Array.from(table.tHead.rows) : [];
  const parts: string[][] = [];
  const taken: boolean[][] = [];
  rows.forEach((row, rowIndex) => {
    let col = 0;
    for (const cell of Array.from(row.cells)) {
      taken[rowIndex] = taken[rowIndex] || [];
      while (taken[rowIndex][col]) col += 1;
      const text = (cell.textContent || "").trim();
      const rowSpan = cell.rowSpan || 1;
      const colSpan = cell.colSpan || 1;
      for (let dr = 0; dr < rowSpan; dr += 1) {
        const target = rowIndex + dr;
        taken[target] = taken[target] || [];
        for (let dc = 0; dc < colSpan; dc += 1) {
          const column = col + dc;
          taken[target][column] = true;
          parts[column] = parts[column] || [];
          if (text && !parts[column].includes(text)) parts[column].push(text);
        }
      }
      col += colSpan;
    }
  });
  return parts.map((list) => (list || []).join(" — "));
}

function labelTable(table: HTMLTableElement) {
  const heads = headerLabels(table);
  const visibleHeads = heads.filter(Boolean);
  // شاشة تطلب الكروت بنفسها (`tableClassName="table-cards"`) تُحترم حتى لو
  // أعمدتها أقل من ستة: حركات العملاء والموردين خمسة أعمدة، وعلى ٣٩٠ كان
  // عمودا «دائن» و«الرصيد بعد الحركة» يُقصّان خارج الحاوية — يعني المستخدم
  // مش شايف رصيده، وهو جوهر الشاشة. الكلاس اليدوي يبقى، والخلايا تتوسّم
  // بعناوينها زي أي جدول كروت.
  const forced = table.classList.contains("table-cards");
  const asCards = forced || visibleHeads.length >= MIN_COLUMNS;

  if (!forced) table.classList.toggle("table-cards", asCards);
  if (!asCards) return;

  for (const body of Array.from(table.tBodies)) {
    for (const row of Array.from(body.rows)) {
      Array.from(row.cells).forEach((cell, index) => {
        // خلية صف التفاصيل (colspan) مش عمود: كانت بتاخد ليبل أول عمود
        // فيظهر «الدفعة» فوق محتوى التفاصيل في وضع الكروت.
        if (cell.colSpan > 1) {
          delete cell.dataset.label;
          return;
        }
        // خلية تحمل عنوانها بنفسها (صفوف خاصة كسطر خصم الفاتورة): العنوان
        // المكتوب في الشاشة أدق من عنوان العمود المقابل.
        const explicit = cell.dataset.cardLabel;
        if (explicit) {
          cell.dataset.label = explicit;
          cell.dataset.mobileLabel = explicit;
          return;
        }
        const label = heads[index];
        if (label) {
          cell.dataset.label = label;
          // وضع «البطاقة» (.table--mobile-cards) بيقرأ data-mobile-label،
          // ووضع «الكروت» (.table-cards) بيقرأ data-label — نكتب الاتنين
          // من نفس العنوان عشان الجدولين ياخدوا التسمية.
          cell.dataset.mobileLabel = label;
        } else {
          delete cell.dataset.label;
          delete cell.dataset.mobileLabel;
        }
      });
    }
  }
}

function scan() {
  for (const table of Array.from(document.querySelectorAll("table.table"))) {
    if (table instanceof HTMLTableElement) labelTable(table);
  }
}

export function installTableCards() {
  if (typeof window === "undefined" || typeof MutationObserver === "undefined") return;

  let scheduled = false;
  const schedule = () => {
    if (scheduled) return;
    scheduled = true;
    window.requestAnimationFrame(() => {
      scheduled = false;
      scan();
    });
  };

  schedule();
  // الصفوف بتترسم بعد جلب البيانات، فالمراقبة مستمرة (childList فقط —
  // إحنا بنكتب data-label وكلاس، وده مش childList، فمفيش حلقة).
  new MutationObserver(schedule).observe(document.body, { childList: true, subtree: true });
  // تغيير المقاس لا يغيّر الكلاس (الحد في CSS)، لكن نعيد الوسم لو اتغير
  // عدد الأعمدة بعد الرسم.
  window.addEventListener("resize", schedule, { passive: true });
  void CARD_MAX_WIDTH;
}
