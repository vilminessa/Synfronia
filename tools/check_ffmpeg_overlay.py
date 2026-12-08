r"""Проверка ffmpeg-оверлея: жизненный цикл в Api и гарантии разметки.

Issue #2: «ffmpeg устанавливается, но в интерфейсе загрузки остаются
наложения оверлея». Оверлей - полноэкранный fixed-слой (z-index 999),
поэтому мало скрыть его «на глазок»: он обязан стать именно
display:none, иначе невидимый слой продолжит перехватывать клики.
Динамический сценарий (докачка -> успех -> слой исчез; сбой -> повтор)
гоняет зонд tools/ui_fonts_probe.js, а здесь:

  * разметка и стили: оверлей стартует скрытым, скрытие - display:none
    (!important), декор-дождь не ловит мышь, ветки init/успеха/сбоя и
    повтор в app.js на месте;
  * Api: уже установлен -> «already»; занято -> «busy»; воркер успеха
    поднимает ok и гасит downloading; сбой оставляет error и не врёт ok;
    прогресс доходит до poll().

    python tools\check_ffmpeg_overlay.py
"""

import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

import utf8_console  # локальный помощник tools/, доступен по sys.path[0] скрипта

utf8_console.force_utf8()

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# изолируем настройки и логи до импорта gui: он сам читает файл при загрузке
_ISO = Path(tempfile.mkdtemp(prefix="synf-check-ffmpeg-"))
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


def section(title: str) -> None:
    print(f"\n{title}")


def wait_worker(timeout: float = 5.0) -> None:
    """Дожидается потока докачки ffmpeg, который стартует Api."""
    end = time.time() + timeout
    while time.time() < end:
        threads = [t for t in threading.enumerate() if t.name == "ffmpeg-dl"]
        if not threads:
            return
        threads[0].join(0.05)
    raise AssertionError("поток ffmpeg-dl не завершился")


def main() -> int:
    # 1. разметка и стили: слой обязан быть скрыт по-настоящему
    section("1. разметка и стили")
    index = (ROOT / "ui_src" / "index.html").read_text(encoding="utf-8")
    main_css = (ROOT / "ui_src" / "main.css").read_text(encoding="utf-8")
    app_js = (ROOT / "ui_src" / "app.js").read_text(encoding="utf-8")
    ok('<div id="ffmpeg-overlay" class="ffmpeg-hidden">' in index,
       "оверлей стартует скрытым (при живом ffmpeg не перекрывает окно)")
    ok('id="ffmpeg-progress" class="ffmpeg-hidden"' in index,
       "прогресс стартует скрытым")
    ok(".ffmpeg-hidden { display: none !important; }" in main_css,
       "скрытие - display:none !important, а не прозрачность")
    ok("pointer-events: none" in main_css.split("#ffmpeg-rain")[1].split("}")[0],
       "дождь - декор: не перехватывает клики")
    ok("if (!initData.ffmpeg)" in app_js and
       'ffmpegOverlay.classList.remove("ffmpeg-hidden")' in app_js,
       "init: без ffmpeg оверлей показывается")
    ok('ffmpegOverlay.classList.add("ffmpeg-hidden")' in app_js and
       'document.getElementById("warn").style.display = "none"' in app_js,
       "успех: оверлей и плашка «нет ffmpeg» убираются вместе")
    ok('ffmpegRetry.style.display = "inline-block"' in app_js,
       "сбой: появляется кнопка повтора")
    retry_block = app_js.split('ffmpegRetry.addEventListener("click"')[1].split("});")[0]
    ok("doFfmpegDownload()" in retry_block, "повтор действительно перезапускает докачку")

    # 2. Api: машина состояний докачки
    section("2. Api: машина состояний")
    api = gui.Api()
    saved_find, saved_dl, saved_enc = gui.find_ffmpeg, gui.download_ffmpeg, gui.available_transcoders
    gui.available_transcoders = lambda: ["libx265"]
    try:
        gui.find_ffmpeg = lambda: True
        ok(api.start_ffmpeg_download() == "already",
           "ffmpeg уже есть: докачка не стартует")
        ok(api._ffmpeg["ok"] and not api._ffmpeg["downloading"],
           "ffmpeg уже есть: ok поднят, downloading пуст")

        # свежий Api: у прошлого ok=True после «already», а нам нужен
        # честный старт с нуля (ok ещё не поднят)
        api = gui.Api()
        seen = {}
        gate = threading.Event()

        def fake_ok(on_progress=None, on_log=None):
            on_progress(42.0)
            seen["pct"] = api.poll(0)["ffmpeg"]["pct"]
            gate.wait(5)   # держим воркер, пока проверяем состояние «качается»
            return str(_ISO / "bin" / "ffmpeg.exe")

        gui.download_ffmpeg = fake_ok
        gui.find_ffmpeg = lambda: False
        ok(api.start_ffmpeg_download() == "started",
           "нет ffmpeg: докачка стартует")
        ok(api._ffmpeg["downloading"] and not api._ffmpeg["ok"],
           "во время докачки downloading=True, ok ещё нет")
        ok(api.start_ffmpeg_download() == "busy",
           "повторный старт во время докачки - busy")
        gate.set()
        wait_worker()
        ok(api._ffmpeg["ok"] and not api._ffmpeg["downloading"] and not api._ffmpeg["error"],
           "успех: ok=True, downloading=False, error=None", str(api._ffmpeg))
        ok(seen.get("pct") == 42.0,
           "прогресс доходит до poll() во время докачки", str(seen.get("pct")))
        ok(api.poll(0)["ffmpeg"]["ok"], "poll отдаёт итог успеха")

        def fake_fail(on_progress=None, on_log=None):
            on_progress(7.0)
            raise RuntimeError("нет сети")

        gui.download_ffmpeg = fake_fail
        ok(api.start_ffmpeg_download() == "started", "докачка после сбоя стартует заново")
        wait_worker()
        ok(not api._ffmpeg["ok"] and not api._ffmpeg["downloading"] and api._ffmpeg["error"],
           "сбой: ok=False, downloading=False, error заполнен", str(api._ffmpeg))
        ok(bool(api.poll(0)["ffmpeg"]["error"]), "poll отдаёт текст ошибки")
    finally:
        gui.find_ffmpeg, gui.download_ffmpeg, gui.available_transcoders = (
            saved_find, saved_dl, saved_enc)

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
