// يضيف type صريح لكل <button> من غير type، بنفس سلوك المتصفح الحالي:
// جوه <form> = submit، برّه = button. ميكانيكي وقابل للتحقق.
import fs from "node:fs";

const files = process.argv.slice(2);
let changed = 0, tags = 0;
for (const file of files) {
  const src = fs.readFileSync(file, "utf8");
  const out = [];
  let i = 0, depth = 0;
  const formRanges = [];
  const formRe = /<form\b[\s\S]*?<\/form>/g;
  let m;
  while ((m = formRe.exec(src))) formRanges.push([m.index, m.index + m[0].length]);
  const inForm = (pos) => formRanges.some(([a, b]) => pos >= a && pos < b);
  const tagRe = /<button\b[^>]*?>/g;
  let last = 0;
  while ((m = tagRe.exec(src))) {
    const tag = m[0];
    if (/\btype=/.test(tag)) continue;
    const type = inForm(m.index) ? "submit" : "button";
    const fixed = tag.replace(/<button\b/, `<button type="${type}"`);
    out.push(src.slice(last, m.index), fixed);
    last = m.index + tag.length;
    tags += 1;
  }
  if (!out.length) continue;
  out.push(src.slice(last));
  fs.writeFileSync(file, out.join(""));
  changed += 1;
}
console.log(`ملفات: ${changed} — أزرار اتضاف لها type: ${tags}`);
