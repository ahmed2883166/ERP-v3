/**
 * مفاتيح البحث العام — تُقرأ بموضع المفتاح على اللوحة (`event.code`) لا بحرفه.
 *
 * السبب: لوحة المفاتيح العربية على ويندوز تعطي «ن» مكان K، فمقارنة
 * `event.key === "k"` تفشل، ويبقى Ctrl+K للمتصفح فيفتح هو بحثه.
 * الموضع (KeyK) واحد في كل اللوحات.
 */

/** هل المؤشر في خانة كتابة؟ «/» لا يُختطف من الكتابة. */
export function isTypingTarget(target: EventTarget | null): boolean {
  const element = target as HTMLElement | null;
  if (!element || typeof element.tagName !== "string") return false;
  const tag = element.tagName;
  return (
    tag === "INPUT" ||
    tag === "TEXTAREA" ||
    tag === "SELECT" ||
    element.isContentEditable === true
  );
}

/** Ctrl+K / Cmd+K، ومعه Ctrl+Shift+K (الاختصار البديل). */
export function isSearchShortcut(event: KeyboardEvent): boolean {
  if (!(event.ctrlKey || event.metaKey) || event.altKey) return false;
  if (event.code === "KeyK") return true;
  return typeof event.key === "string" && event.key.toLowerCase() === "k";
}

/** «/» اختصار بديل بلا مُعدِّل. */
export function isSlashShortcut(event: KeyboardEvent): boolean {
  if (event.ctrlKey || event.metaKey || event.altKey) return false;
  if (event.code === "Slash") return true;
  return event.key === "/";
}

/**
 * شاشات الفواتير تُعلّم حقولها بـdata-kbd وقارئ الباركود يلتقط الحروف فيها؛
 * فلا نأخذ «/» منها حتى لا ينقطع مسح باركود. Ctrl+K يعمل فيها كالمعتاد.
 */
export function keyboardScreenActive(): boolean {
  return !!document.querySelector("[data-kbd]");
}
