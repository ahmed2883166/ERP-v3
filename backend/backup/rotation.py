"""تدوير مفتاح تشفير النسخ الاحتياطي — بلا فقدان نسخة واحدة.

المشكلة قبل هذا الملف: تغيير المفتاح يعني أن كل نسخة قديمة تحتاج المفتاح
القديم في `BACKUP_ENCRYPTION_KEY_PREVIOUS` **إلى الأبد**، وإلا صارت غير
قابلة للاستعادة. هذا الأمر يقلب المعادلة:

  1. يولّد مفتاحًا جديدًا ويحفظه في ملف حالة (0600) **قبل** أي عمل،
     فالتدوير يبدأ من حالة معروفة ويمكن استكماله بعد انقطاع.
  2. يعيد تشفير النسخ القديمة واحدة واحدة: فك بالقديم ← تشفير بالجديد ←
     تحقق من المحتوى والبصمة ← استبدال ذري (الملف الأصلي لا يُمسّ حتى
     ينجح البديل كاملًا).
  3. أثناء العملية يستمر `restore` بالقديم والجديد معًا: `crypto.load_keys`
     يقرأ مفتاح التدوير ومفاتيحه القديمة من ملف الحالة، فأي نسخة تُفتح
     بمفتاحها أيًّا كان وقت التدوير.
  4. لا يُمسح القديم من الاستخدام إلا بعد أن تتأكد كل النسخ أنها تُفك
     بالجديد؛ أي فشل يوقف الإنهاء ويترك الحالة كما هي (القديم يبقى
     صالحًا) ويعيد تقريرًا بما فشل.
  5. بعد النجاح يُكتب المفتاح الجديد في مكان المفتاح، والقديم يُسجَّل في
     ملف المفاتيح السابقة (للقراءة فقط) — تبقى النسخ التي لم تُدوَّر
     (وجهة خارجية قديمة مثلًا) قابلة للاستعادة.

الأمر الإداري: `python manage.py rotate_backup_key`
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import secrets
import shutil
import tempfile
import time
from pathlib import Path

from django.conf import settings

from . import crypto

logger = logging.getLogger(__name__)

ROTATION_FILE = "backup_key_rotation.json"
PHASE_ROTATING = "rotating"
PHASE_ENV_PENDING = "env_pending"
PHASE_DONE = "done"


class RotationError(Exception):
    """خطأ تدوير — الرسالة بالعربية وتُعرض كما هي."""


# ---------------------------------------------------------------------------
# ملف الحالة
# ---------------------------------------------------------------------------


def state_path() -> Path:
    return crypto.key_file_path().parent / ROTATION_FILE


def previous_key_file() -> Path:
    return crypto.key_file_path().parent / "backup_encryption.previous"


def read_state() -> dict | None:
    path = state_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or not data.get("new_key"):
        return None
    return data


def write_state(state: dict) -> Path:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    temp = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
    descriptor = os.open(temp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)
    return path


def clear_state() -> None:
    try:
        state_path().unlink()
    except OSError:
        pass


def _key_text_matches(text: str, key: bytes) -> bool:
    """هل نص مفتاح (base64) يساوي المفتاح المعطى؟ غير الصالح = لا."""
    try:
        return crypto._decode_key(text, "BACKUP_ENCRYPTION_KEY") == key
    except crypto.BackupCryptoError:
        return False


def rotation_key_pair() -> tuple[bytes, list[bytes]] | None:
    """(المفتاح الجديد, المفاتيح القديمة) من ملف الحالة، أو None بلا تدوير.

    يقرأها `crypto.load_keys` فيعمل الفك بالمفتاحين أثناء التدوير — وهذا
    معنى أن `restore` يظل شغالًا في منتصف العملية وبعد انقطاعها.
    """
    state = read_state()
    if not state:
        return None
    try:
        new_key = crypto._decode_key(state["new_key"], "مفتاح التدوير الجديد")
    except crypto.BackupCryptoError:
        logger.error("ملف حالة التدوير يحمل مفتاحًا جديدًا غير صالح — تم تجاهله")
        return None
    old_keys = []
    for index, text in enumerate(state.get("old_keys") or []):
        try:
            old_keys.append(crypto._decode_key(text, f"مفتاح تدوير قديم #{index + 1}"))
        except crypto.BackupCryptoError:
            logger.warning("مفتاح قديم غير صالح في ملف حالة التدوير — تم تجاهله")
    return new_key, old_keys


# ---------------------------------------------------------------------------
# جرد النسخ
# ---------------------------------------------------------------------------


def backup_files() -> list[Path]:
    """كل ملفات النسخ المشفرة على الجهاز: الأساسي والوجهات الثانية.

    مجلدات الشركات (backup_dir()/companies/c<id>/) تُمسح أيضًا: نسخة
    الشركة الواحدة ملف نسخة كامل، ولا معنى لتدوير يتخطاها.
    """
    from . import services

    roots = [services.backup_dir()]
    from .models import BackupSettings

    for secondary in BackupSettings.objects.exclude(secondary_dir="").values_list("secondary_dir", flat=True):
        if secondary.strip():
            roots.append(Path(secondary.strip()))
    files: list[Path] = []
    seen = set()
    for root in roots:
        try:
            if not Path(root).is_dir():
                continue
        except OSError:
            continue
        for path in Path(root).rglob("*.dump"):
            try:
                resolved = path.resolve()
            except OSError:
                continue
            if resolved in seen:
                continue
            seen.add(resolved)
            files.append(path)
    return sorted(files)


# ---------------------------------------------------------------------------
# إعادة تشفير ملف واحد
# ---------------------------------------------------------------------------


def _sidecar_extra_lines(path: Path) -> list[str]:
    """سطور ملخص الحزمة من ملف البصمة القديم (تُحفظ كما هي بعد التدوير)."""
    sidecar = Path(str(path) + ".sha256")
    try:
        lines = sidecar.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [line for line in lines[1:] if line.strip()]


def _write_sidecar(path: Path, *, extra_lines: list[str]) -> str:
    from . import services

    digest = services._sha256_file(path)
    sidecar = Path(str(path) + ".sha256")
    temp = sidecar.with_name(f".{sidecar.name}.{secrets.token_hex(4)}")
    text = "\n".join([digest, *extra_lines]) + "\n"
    descriptor = os.open(temp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, sidecar)
    return digest


def reencrypt_file(path: Path, *, old_keys: list[bytes], new_key: bytes) -> dict:
    """يعيد تشفير ملف واحد بذرّية كاملة.

    الترتيب: فك إلى نص صريح مؤقت (0600، يُحذف دائمًا) ← تشفير إلى ملف
    مؤقت ← التحقق من فك الملف الجديد ومطابقة بصمة النص الصريح ← استبدال
    ذري ← بصمة جديدة. أي فشل يترك الملف الأصلي كما هو تمامًا.
    """
    path = Path(path)
    started = time.time()
    result = {"file": path.name, "path": str(path), "status": "ok", "error": "", "seconds": 0.0}
    work = Path(tempfile.mkdtemp(prefix=".erp-v3-rotate-", dir=path.parent))
    try:
        plain = work / "plain.dump"
        crypto.decrypt_file(path, plain, keys=old_keys)
        plain_digest = _sha256_from_file(plain)
        candidate = work / "new.dump"
        crypto.encrypt_file(plain, candidate, new_key)
        # التحقق: الملف الجديد يُفك بالمفتاح الجديد وحده، وبصمة ما فُك
        # تطابق بصمة الأصل — لا نستبدل شيئًا قبل هذا.
        check = work / "check.dump"
        crypto.decrypt_file(candidate, check, keys=[new_key])
        if _sha256_from_file(check) != plain_digest:
            raise RotationError("محتوى النسخة بعد إعادة التشفير لا يطابق الأصل — أُلغيت العملية لهذا الملف.")
        crypto.verify_encrypted_file(candidate, [new_key])
        extra = _sidecar_extra_lines(path)
        # صلاحية الملف الجديد مثل القديم قبل الاستبدال.
        try:
            os.chmod(candidate, path.stat().st_mode & 0o777)
        except OSError:
            pass
        os.replace(candidate, path)
        _write_sidecar(path, extra_lines=extra)
        result["seconds"] = round(time.time() - started, 2)
        return result
    except (crypto.BackupCryptoError, RotationError, OSError) as exc:
        result.update(status="failed", error=str(exc), seconds=round(time.time() - started, 2))
        return result
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _sha256_from_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# التدوير
# ---------------------------------------------------------------------------


def rotate(*, keep: bool = True, report_dir: Path | None = None, limit: int | None = None) -> dict:
    """يدوّر مفتاح النسخ. يعيد تقريرًا كاملًا (يُطبع ويُحفظ ملفًا).

    قابل للاستكمال: إعادة تشغيله بعد انقطاع تكمل من حيث توقفت (كل ملف
    يُفحص بمفتاحه المسجّل في رأسه، والمدوَّر يُتخطى).
    """
    started_at = time.time()
    state = read_state()
    env_key_text = (getattr(settings, "BACKUP_ENCRYPTION_KEY", "") or "").strip()
    if state is not None and state.get("phase") == PHASE_ENV_PENDING:
        # .env صار بالمفتاح الجديد بعد التعليمات: التدوير السابق اكتمل فعلًا،
        # وملف الحالة كان يبقى للأبد فيعطّل كل تدوير تالٍ (كل تشغيل يعيد
        # المفتاح نفسه ويقول «منتظر .env» أبدًا). هنا يُغلق ويُبلَّغ بالاكتماف،
        # بلا توليد مفتاح جديد في نفس التشغيل — المستخدم جاء ليُنهي تدويرًا
        # قائمًا لا ليبدأ واحدًا آخر.
        pending = rotation_key_pair()
        if pending is not None and env_key_text and _key_text_matches(env_key_text, pending[0]):
            files = state.get("files") or {}
            done = sum(1 for record in files.values() if record.get("status") == "ok")
            report = {
                "started_at": state.get("started_at"),
                "finished_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "seconds": round(time.time() - started_at, 2),
                "rotated": 0,
                "skipped": done,
                "failed": 0,
                "total": len(files),
                "new_key_id": crypto.key_id(pending[0]).hex(),
                "new_key": state["new_key"],
                "files": list(files.values()),
                "finalized": True,
                "phase": PHASE_DONE,
                "instructions": [
                    "التدوير السابق اكتمل: BACKUP_ENCRYPTION_KEY في البيئة صار المفتاح الجديد، "
                    "وملف الحالة أُغلق. شغّل الأمر مرة أخرى إن أردت بدء تدوير جديد."
                ],
            }
            clear_state()
            _write_report(report, report_dir)
            return report
    current_key, accepted_keys = crypto.load_keys()
    if state is None:
        new_key_text = crypto.generate_key_text()
        new_key = crypto._decode_key(new_key_text, "المفتاح الجديد")
        old_key_texts = []
        for key in accepted_keys:
            text = crypto.key_text(key)
            if text not in old_key_texts:
                old_key_texts.append(text)
        state = {
            "version": 1,
            "phase": PHASE_ROTATING,
            "new_key": new_key_text,
            "old_keys": old_key_texts,
            "started_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "files": {},
        }
        write_state(state)
        logger.warning("بدأ تدوير مفتاح النسخ الاحتياطي — المفاتيح القديمة محفوظة في ملف الحالة")
    else:
        pair = rotation_key_pair()
        if pair is None:
            raise RotationError("ملف حالة التدوير تالف — لا يمكن المتابعة بأمان. راجع ملف الحالة قبل أي محاولة.")
        new_key, _old = pair
        new_key_text = state["new_key"]
        old_key_texts = state.get("old_keys") or []

    old_keys = []
    for text in old_key_texts:
        try:
            key = crypto._decode_key(text, "مفتاح قديم")
        except crypto.BackupCryptoError:
            continue
        if key != new_key and key not in old_keys:
            old_keys.append(key)
    if not old_keys:
        # لا مفاتيح قديمة: كل النسخ بالجديد أصلًا (تدوير سابق اكتمل).
        old_keys = [current_key] if current_key != new_key else []

    files = backup_files()
    if limit:
        files = files[:limit]
    new_key_id = crypto.key_id(new_key)
    results = []
    rotated = skipped = failed = 0
    for path in files:
        record = state.setdefault("files", {}).get(str(path)) or {}
        if record.get("status") == "ok":
            skipped += 1
            results.append({**record, "status": "ok", "note": "دُوّر في تشغيل سابق"})
            continue
        try:
            file_id = crypto.file_key_id(path)
        except (crypto.BackupCryptoError, OSError) as exc:
            failed += 1
            record = {"file": path.name, "path": str(path), "status": "failed", "error": str(exc)}
            results.append(record)
            state["files"][str(path)] = record
            write_state(state)
            continue
        if file_id == new_key_id:
            skipped += 1
            record = {"file": path.name, "path": str(path), "status": "ok", "note": "مشفر بالجديد بالفعل"}
            results.append(record)
            state["files"][str(path)] = record
            write_state(state)
            continue
        if old_keys and file_id not in {crypto.key_id(key) for key in old_keys}:
            failed += 1
            record = {
                "file": path.name,
                "path": str(path),
                "status": "failed",
                "error": "الملف مشفر بمفتاح غير معروف لهذا التدوير — لم يُمسّ.",
            }
            results.append(record)
            state["files"][str(path)] = record
            write_state(state)
            continue
        outcome = reencrypt_file(path, old_keys=old_keys, new_key=new_key)
        results.append(outcome)
        state["files"][str(path)] = outcome
        write_state(state)
        if outcome["status"] == "ok":
            rotated += 1
        else:
            failed += 1

    report = {
        "started_at": state.get("started_at"),
        "finished_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "seconds": round(time.time() - started_at, 2),
        "rotated": rotated,
        "skipped": skipped,
        "failed": failed,
        "total": len(files),
        "new_key_id": new_key_id.hex(),
        "new_key": new_key_text,
        "files": results,
        "finalized": False,
        "instructions": [],
    }

    if failed:
        # القديم يبقى صالحًا (load_keys يقرأه من ملف الحالة)، والملفات
        # الفاشلة لم تُمسّ. لا إنهاء ولا مسح لأي مفتاح.
        report["phase"] = PHASE_ROTATING
        report["instructions"].append(
            "لم يكتمل التدوير: الملفات الفاشلة لم تُمسّ والمفتاح القديم ما زال مقبولًا. "
            "أصلح سبب الفشل ثم أعد تشغيل rotate_backup_key لإكماله."
        )
        _write_report(report, report_dir)
        return report

    # -- الإنهاء: كل النسخ تُفك بالجديد --
    crypto.write_key_file(new_key_text)
    crypto.append_previous_key_texts(old_key_texts)
    env_key = env_key_text
    # هل البيئة تحمل المفتاح الجديد فعلًا؟ المقارنة بالمفتاح لا بالنص: النص
    # قد يكون بصيغة base64 مختلفة عن ملف المفاتيح ومعناه واحد.
    env_matches_new = bool(env_key) and _key_text_matches(env_key, new_key)
    report["finalized"] = True
    if env_key and not env_matches_new:
        # المفتاح في البيئة يتقدّم على الملف: نُبقي ملف الحالة حتى يُحدَّث
        # .env، فيظل البرنامج يستخدم الجديد ويفك القديم بلا توقف.
        state["phase"] = PHASE_ENV_PENDING
        state["finalized_at"] = report["finished_at"]
        write_state(state)
        report["phase"] = PHASE_ENV_PENDING
        report["instructions"].append(
            "المفتاح الجديد كُتب في ملف المفاتيح، لكن BACKUP_ENCRYPTION_KEY مضبوط في البيئة: "
            f'ضع BACKUP_ENCRYPTION_KEY="{new_key_text}" في .env وأعد تشغيل البرنامج، '
            "واحتفظ بالمفتاح القديم في BACKUP_ENCRYPTION_KEY_PREVIOUS. ملف الحالة يبقى حتى يتم ذلك."
        )
    else:
        state["phase"] = PHASE_DONE
        state["finalized_at"] = report["finished_at"]
        write_state(state)
        clear_state()
        report["phase"] = PHASE_DONE
        report["instructions"].append(
            "اكتمل التدوير: كل النسخ مشفرة بالمفتاح الجديد، والقديم محفوظ للقراءة في "
            f"{previous_key_file()} (وفي BACKUP_ENCRYPTION_KEY_PREVIOUS إن كان مضبوطًا)."
        )
        if env_key:
            report["instructions"].append(
                "BACKUP_ENCRYPTION_KEY في البيئة يحمل المفتاح الجديد فعلًا — ملف الحالة أُغلق، وتدوير تالٍ ممكن في أي وقت."
            )
    _write_report(report, report_dir)
    return report


def _write_report(report: dict, report_dir: Path | None) -> Path:
    directory = Path(report_dir) if report_dir else crypto.key_file_path().parent / "rotation-reports"
    directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = directory / f"rotate-backup-key-{stamp}.json"
    descriptor = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    return path
