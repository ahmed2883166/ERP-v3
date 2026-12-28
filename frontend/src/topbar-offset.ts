/**
 * ارتفاع الشريط العلوي كمتغير CSS (``--topbar-h``).
 *
 * من ٢٨/١٢ الشاشة الداخلية ``.main`` هي حاوية التمرير الوحيدة، والشريط
 * العلوي لاصق في أعلاها (``position: sticky; top: 0; z-index: 10``) — فرأس
 * الجدول اللاصق (``top: 0`` في tables.css) كان يلزق في نفس المكان ويختفي
 * تحته تمامًا: قياس ١٢٨٠ بعد تمرير ٨٠٠px = الشريط ٦٠px والرأس تحته بصفر
 * مسافة (الرأس بيتحرك من ٠ لـ٣٦ واللي بيبان منه صفر).
 *
 * الحل: نقيس ارتفاع الشريط وننشره متغيرًا، وCSS يخلي رأس الجدول يلزق
 * تحته بالظبط. القياس مش ثابت في CSS لأن الشريط بيلف سطرين تحت ٩٠٠px
 * (محدد الفرع بينزل سطر كامل) وارتفاعه بيتغير.
 */
export function installTopbarOffset() {
  if (typeof window === "undefined") return;

  const apply = () => {
    const topbar = document.querySelector<HTMLElement>(".topbar");
    // تحت ٩٠٠px الشريط `position: static` (يمرّ مع المحتوى) — مفيش حاجة
    // يلزق تحتها رأس الجدول، فالقيمة صفر وإلا بقى فوق الجدول فراغ ١٨٠px.
    const sticky = topbar ? getComputedStyle(topbar).position === "sticky" : false;
    const height = topbar && sticky ? Math.round(topbar.getBoundingClientRect().height) : 0;
    document.documentElement.style.setProperty("--topbar-h", `${height}px`);
  };

  let observed: HTMLElement | null = null;

  // الدالة بتتنادى قبل ما React يرسم الهيكل (زي installTableCards)، فالشريط
  // مش موجود في أول نداء — نلحق ظهوره بمراقبة الـDOM ونربط المراقب عليه.
  const attach = () => {
    const topbar = document.querySelector<HTMLElement>(".topbar");
    if (topbar === observed) return;
    observed = topbar;
    // الشريط نفسه بيتغيّر ارتفاعه (لفّ سطر / شاشة أضيق) — نراقبه لا النافذة وحدها.
    if (topbar && typeof ResizeObserver !== "undefined") {
      new ResizeObserver(apply).observe(topbar);
    }
    apply();
  };

  attach();
  if (typeof MutationObserver !== "undefined") {
    new MutationObserver(attach).observe(document.body, { childList: true, subtree: true });
  }
  window.addEventListener("resize", apply, { passive: true });
}
