"""حالة تشغيل محلية: آخر يوم عمل فيه البرنامج بترخيص سارٍ.

تُكتب في `BACKUP_DIR` (مجلد دائم في Docker) لأنها مساعدة لكشف رجوع ساعة
الجهاز، لا شرط تشغيل: أي فشل قراءة أو كتابة يُتجاهل بهدوء.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

STATE_NAME = ".licensing-state.json"


def state_path(base_dir) -> Path:
    return Path(base_dir or ".") / STATE_NAME


def read_last_seen(path: Path) -> date | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return date.fromisoformat(str(data.get("last_seen")))
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def write_last_seen(path: Path, today: date) -> None:
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps({"last_seen": today.isoformat()}), encoding="utf-8")
    except OSError:
        return
