r"""Проверка правил массовой вкладки: gui._parse_bulk по общему корпусу.

Правила живут в двух местах - _parse_bulk в gui.py (источник истины для
старта) и parseBulk в app.js (счётчик на фронте). Чтобы зеркала не
разъехались, случаи лежат в tools/bulk_corpus.json ОДНИМ списком: здесь
гоняется Python-сторона, секция «массовая: правила» в ui_fonts_probe.js -
JS-сторона по тому же файлу. Кто поменяет правило в одном месте, упадёт
на корпусе, пока не сойдутся обе стороны.

    python tools\check_bulk_parse.py
"""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import utf8_console  # локальный помощник tools/, доступен по sys.path[0] скрипта

utf8_console.force_utf8()

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# изолируем настройки и логи до импорта gui
_ISO = Path(tempfile.mkdtemp(prefix="synf-check-bulk-"))
os.environ["LOCALAPPDATA"] = str(_ISO)

import gui  # noqa: E402

_checks = 0
_fails: list[str] = []


def ok(cond: bool, label: str, detail: str = "") -> bool:
    global _checks
    _checks += 1
    mark = "ok " if cond else "FAIL"
    print(f"  [{mark}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        _fails.append(label)
    return cond


def main() -> int:
    corpus = json.loads((ROOT / "tools" / "bulk_corpus.json").read_text(encoding="utf-8"))
    cases = [c for c in corpus if "input" in c]
    ok(len(cases) >= 8, "корпус разобран", str(len(cases)))
    for case in cases:
        urls, skipped = gui._parse_bulk(case["input"])
        ok(urls == case["urls"] and skipped == case["skipped"],
           f'разбор: {case["why"]}', f"{urls} / skipped {skipped}")

    # отдельно: дедуп не теряет последнюю введённую ссылку и порядок
    urls, _ = gui._parse_bulk("https://b\nhttps://a\nhttps://b")
    ok(urls == ["https://b", "https://a"], "дедуп сохраняет порядок первого входа", str(urls))

    print(f"\nитог: {_checks - len(_fails)}/{_checks} ok")
    if _fails:
        print("провалено: " + ", ".join(_fails))
        return 1
    return 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(_ISO, ignore_errors=True)
    raise SystemExit(code)
