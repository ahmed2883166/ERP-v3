"""يكتب summary-<sha>.md من نتائج تشغيل المصفوفة."""

from __future__ import annotations

import pathlib


def write(payload: dict, path: pathlib.Path) -> pathlib.Path:
    lines = [
        f"# مصفوفة السيناريوهات — {payload['sha']}",
        "",
        f"- وقت التشغيل: {payload['generated_at']}",
        f"- سيناريوهات: {payload['scenarios']} · ناجح: {payload['passed']} · فاشل: {payload['failed']}",
        f"- تحققات: {payload['checks']} · فاشلة: {payload['checks_failed']}",
        "",
        "| المعرّف | السيناريو | النتيجة | تحققات | فاشل |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in payload["results"]:
        lines.append(
            f"| {row['id']} | {row['title']} | {'ناجح' if row['ok'] else 'فاشل'} | {row['checks']} | {row['failed']} |"
        )

    failures = [row for row in payload["results"] if not row["ok"]]
    if failures:
        lines += ["", "## تفصيل الفشل", ""]
        for row in failures:
            lines.append(f"### {row['id']} — {row['title']}")
            for check in row["details"]:
                if not check["ok"]:
                    lines.append(f"- {check['label']}: الفعلي `{check['actual']}` · المتوقع `{check['expected']}`")
            lines.append("")

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
