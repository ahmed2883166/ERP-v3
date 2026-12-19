"""مشغّل مصفوفة السيناريوهات على رأس معيّن.

    DATABASE_URL=postgres://... python tools/scenario-matrix/run.py [--sha SHA] [--only INV-0]

يشتغل داخل مجلد الريبو، ويضيف backend إلى مسار الاستيراد، ويشغّل كل
سيناريو داخل معاملة تُلغى، ويكتب:
    tools/scenario-matrix/out/<sha>/results.json
    tools/scenario-matrix/summary-<sha>.md
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent
BACKEND = REPO / "backend"

# فشل معروف ومقصود: بند مسجَّل عند أحمد ودفعته مش على main بعد.
# أي فشل برّه الجدول ده يخلّي الرن أحمر.
EXPECTED_FAILURES = {
    "INV-06": "M-092 — عكس التحويل لا يرجّع الطبقة بتاريخها الأصلي (الإصلاح مش على main)",
    "INV-09": "L-037 — تسوية زيادة بلا تكلفة معروفة تُقبل بدل ما تُرفض (الإصلاح مش على main)",
    "INV-10": "بند الرصيد الافتتاحي — طبقة الافتتاح بلا تاريخ افتتاح (الإصلاح مش على main)",
}


def git_sha():
    try:
        return subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], text=True).strip()
    except Exception:  # noqa: BLE001
        return "nogit"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sha", default=None, help="بصمة الرأس للتقرير (افتراضيًا HEAD الحالي)")
    parser.add_argument("--only", default=None, help="بادئة معرّفات تُشغَّل فقط")
    parser.add_argument("--out", default=None, help="مجلد المخرجات")
    args = parser.parse_args()

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "erp_v3.settings")
    sys.path.insert(0, str(BACKEND))
    sys.path.insert(0, str(HERE))

    import django

    django.setup()

    from harness import run_one
    from scenarios import SCENARIOS

    sha = args.sha or git_sha()
    out_dir = pathlib.Path(args.out) if args.out else HERE / "out" / sha
    out_dir.mkdir(parents=True, exist_ok=True)

    selected = [(sid, title, fn) for sid, title, fn in SCENARIOS if not args.only or sid.startswith(args.only)]
    results = []
    for sid, title, fn in selected:
        ck = run_one(fn, sid.replace("-", ""))
        checks = ck.checks
        failed = [c for c in checks if not c["ok"]]
        results.append(
            {
                "id": sid,
                "title": title,
                "ok": not failed,
                "expected_failure": sid in EXPECTED_FAILURES,
                "expected_reason": EXPECTED_FAILURES.get(sid),
                "checks": len(checks),
                "failed": len(failed),
                "details": checks,
            }
        )
        verdict = "PASS" if not failed else ("EXPECTED-FAIL" if sid in EXPECTED_FAILURES else "FAIL")
        print(f"== {sid} {verdict} {len(checks) - len(failed)}/{len(checks)} {title}")
        for bad in failed[:6]:
            print(f"   [FAIL] {bad['label']}: {bad['actual']} != {bad['expected']}")

    payload = {
        "sha": sha,
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "scenarios": len(results),
        "passed": sum(1 for r in results if r["ok"]),
        "failed": sum(1 for r in results if not r["ok"]),
        "checks": sum(r["checks"] for r in results),
        "checks_failed": sum(r["failed"] for r in results),
        "expected_failures": EXPECTED_FAILURES,
        "unexpected_failed": sum(1 for r in results if not r["ok"] and not r["expected_failure"]),
        "results": results,
    }
    (out_dir / "results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    import summary

    path = summary.write(payload, HERE / f"summary-{sha}.md")
    print(
        f"== TOTAL {payload['passed']}/{payload['scenarios']} سيناريو ناجح · "
        f"{payload['checks'] - payload['checks_failed']}/{payload['checks']} تحقق · {path}"
    )
    unexpected = [r for r in results if not r["ok"] and not r["expected_failure"]]
    if unexpected:
        print("== UNEXPECTED FAILURES: " + ", ".join(r["id"] for r in unexpected))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
