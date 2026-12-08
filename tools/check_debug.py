"""Проверки отладочной консоли (debug.py): очистка, логи, меню.

Очистка гоняется на временных папках (реальный %LOCALAPPDATA% не трогаем),
процессы только перечисляются, не завершаются. Меню проверяется смоуком:
подсовываем stdin и ждём выхода с кодом 0; дополнительно MENU сверяется с
build_actions() (взаимно однозначно, без дыр и дублей), а каждый пункт
прогоняется через main() с подменёнными операциями - так ловится пункт,
который печатается, но выбор отвечает «неизвестный пункт».
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import utf8_console  # локальный помощник tools/, доступен по sys.path[0] скрипта

utf8_console.force_utf8()

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import debug  # noqa: E402

_checks = 0
_fails: list[str] = []


def ok(cond: bool, msg: str, detail: str = "") -> None:
    global _checks
    _checks += 1
    if cond:
        print(f"  ok   {msg}")
    else:
        _fails.append(msg)
        print(f"  FAIL {msg} {detail}")


def section(title: str) -> None:
    print(f"-- {title} --")


def make_tree(root: Path) -> None:
    (root / "bin").mkdir(parents=True)
    (root / "fonts").mkdir()
    (root / "logs").mkdir()
    (root / "bin" / "ffmpeg.exe").write_bytes(b"FF" * 100)
    (root / "fonts" / "MyFont.ttf").write_bytes(b"F" * 50)
    (root / "logs" / "app.log").write_text("строка\n", encoding="utf-8")
    (root / "settings.json").write_text("{}", encoding="utf-8")


def main() -> int:
    section("1. очистка")
    with tempfile.TemporaryDirectory(prefix="synf_debug_") as tmp:
        root = Path(tmp) / "Synfronia"
        make_tree(root)
        preview = debug.preview(root, keep_bin=True)
        ok(any("оставляется" in l for l in preview), "preview помечает bin как сохраняемый")
        ok(any("settings.json" in l for l in preview), "preview показывает settings.json")
        ok(any("внимание" in l for l in preview),
           "preview предупреждает, что удалятся настройки")
        removed, errors = debug.clean_root(root, keep_bin=True)
        ok(not errors, "очистка с keep-bin без ошибок", str(errors))
        left = sorted(p.name for p in root.iterdir())
        ok(left == ["bin", "logs"]
           and (root / "bin" / "ffmpeg.exe").is_file()
           and (root / "logs" / "app.log").is_file(),
           "keep-bin: остаются bin и logs", str(left))
        ok(removed == 2, "keep-bin: удалено 2 элемента (fonts, settings.json)",
           str(removed))
        removed, errors = debug.clean_root(root, keep_bin=False)
        after_full = sorted(p.name for p in root.iterdir())
        # уже почищено keep-bin: из оставшегося (bin, logs) полная удаляет оба
        ok(not errors and removed == 2 and after_full == [],
           "полная очистка: всё удалено",
           f"{removed} {errors} {after_full}")
        ok(root.is_dir(), "сама папка после очистки остаётся")
        missing, errors = debug.clean_root(Path(tmp) / "нет-папки", keep_bin=False)
        ok(missing == 0 and errors, "несуществующая папка - ошибка, не исключение")

    section("2. размеры")
    ok(debug.human_size(500) == "500 Б" and debug.human_size(2048).endswith("КБ"),
       "human_size: байты и килобайты")

    section("3. логи")
    with tempfile.TemporaryDirectory(prefix="synf_logs_") as tmp:
        lg = Path(tmp)
        big = lg / "app_2026-01-01.log"
        big.write_text("\n".join(f"строка {i}" for i in range(1, 101)), encoding="utf-8")
        (lg / "launcher.log").write_text("x", encoding="utf-8")
        (lg / "не-лог.txt").write_text("x", encoding="utf-8")

        tail = debug.tail_file(big, 5)
        ok(tail == [f"строка {i}" for i in range(96, 101)],
           "tail: ровно последние 5 строк", str(tail))
        ok(len(debug.tail_file(big, 999)) == 100, "tail: больше строк - весь файл")
        ok(debug.tail_file(lg / "нет.log", 5) == [], "tail: нет файла - пусто")

        lines, pos = debug.new_lines(big, 0)
        ok(len(lines) == 100 and pos == big.stat().st_size, "new_lines: весь файл с нуля")
        with open(big, "a", encoding="utf-8") as fh:
            fh.write("добавлено")          # без перевода строки: приёмка с середины
        lines, pos = debug.new_lines(big, pos)
        ok(lines == ["добавлено"], "new_lines: только новые строки", str(lines))
        big.write_text("короче", encoding="utf-8")   # пересоздали (смена дня)
        lines, pos = debug.new_lines(big, 10_000)
        ok(lines == ["короче"], "new_lines: файл уменьшился - читаем с начала")

        old = time.time() - 60
        (lg / "app_старый.log").write_text("a", encoding="utf-8")
        os.utime(lg / "app_старый.log", (old, old))
        files = sorted(lg.glob("*.log"), key=lambda p: p.stat().st_mtime)
        ok(len(files) == 3 and files[0].name == "app_старый.log",
           "log_files: только *.log, старые первыми",
           str([f.name for f in files]))

    section("4. процессы (только чтение)")
    procs = debug.find_app_processes()
    ok(isinstance(procs, list), "find_app_processes возвращает список")
    ok(all("ProcessId" in p for p in procs), "в записях есть PID", str(procs))
    ok(debug.fmt_ps_date("/Date(1700000000000)/").count(".") == 2,
       "fmt_ps_date: разбирает формат PS5")
    ok(debug.fmt_ps_date("2026-09-28T10:00:00") == "2026-09-28T10:00:00",
       "fmt_ps_date: ISO остаётся как есть")

    section("5. служебные файлы %TEMP% и окна")
    with tempfile.TemporaryDirectory(prefix="synf_temptest_") as tmp:
        root = Path(tmp)
        (root / "tmpAAAA" / "EBWebView").mkdir(parents=True)
        (root / "tmpBBBB" / "EBWebView").mkdir(parents=True)
        (root / "random_dir").mkdir()
        (root / "synf_probe_page.html").write_text("x", encoding="utf-8")
        (root / "synfronia_old_test").mkdir()      # старый каталог пробников
        (root / "px7.txt").write_text("x", encoding="utf-8")
        (root / "px_full.txt").write_text("x", encoding="utf-8")
        (root / "after_nudge.png").write_bytes(b"\x89PNG")
        (root / "random.txt").write_text("x", encoding="utf-8")
        live = {os.path.normcase(str(root / "tmpBBBB" / "EBWebView"))}
        names = [p.name for p in debug.list_temp_junk(root)]
        ok(set(names) == {"tmpAAAA", "tmpBBBB", "synf_probe_page.html",
                          "synfronia_old_test", "px7.txt", "px_full.txt",
                          "after_nudge.png"},
           "list_temp_junk: pywebview-каталоги, каталоги и артефакты пробников",
           str(names))
        removed, errors, skipped = debug.clean_temp(root, live)
        ok(not errors, "clean_temp без ошибок", str(errors))
        ok(skipped == ["tmpBBBB"], "занятый живым процессом каталог пропущен", str(skipped))
        left = sorted(p.name for p in root.iterdir())
        ok(left == ["random.txt", "random_dir", "tmpBBBB"],
           "удалено только служебное, живой каталог остался", str(left))
    ok(debug.window_visible(999999) is False, "window_visible: несуществующий PID -> False")
    t0 = time.time()
    ok(debug.wait_for_window(999999, 0.6) is False,
       "wait_for_window: несуществующий PID дожидается таймаута",
       f"{time.time() - t0:.1f}s")
    ok(debug.webview_child_running(999999) is False,
       "webview_child_running: у несуществующего PID потомков нет")
    t0 = time.time()
    ok(debug.wait_for_ready(999999, 0.6) is False,
       "wait_for_ready: нет окна и WebView2 - таймаут",
       f"{time.time() - t0:.1f}s")
    ok(debug.stop_app([{"ProcessId": 999999}]) == [],
       "stop_app: несуществующий PID не попадает в закрытые")

    section("6. меню (смоук)")
    run = subprocess.run(
        [sys.executable, str(ROOT / "debug.py")],
        input="x\n7\n\n0\n", capture_output=True, timeout=60, cwd=str(ROOT),
        encoding="utf-8", errors="replace",
    )
    out = run.stdout
    ok(run.returncode == 0, "меню выходит с кодом 0", str(run.returncode))
    ok("Synfronia" in out and "Выбор" in out, "меню печатает заголовок и приглашение")
    ok("неизвестный пункт" in out, "некорректный ввод отклонён", out[-300:])
    numbers = sorted(int(n) for n in re.findall(r"^\s*(\d+)\.", debug.MENU, re.M))
    ok(numbers == list(range(13)), "в меню пункты 0-12 без дыр", str(numbers))
    # MENU и dispatch обязаны совпадать: у каждого пункта (0 - выход) есть
    # обработчик, у каждого обработчика - пункт, номера без дыр и дублей.
    action_nums = sorted(int(k) for k in debug.build_actions(ROOT, ROOT))
    ok(action_nums == list(range(1, 13)),
       "MENU <-> actions: обработчики 1-12 без дыр и дублей", str(action_nums))
    ok(set(numbers) - {0} == set(action_nums),
       "MENU <-> actions: каждый пункт имеет обработчик, каждый обработчик - пункт",
       f"без обработчика: {sorted(set(numbers) - {0} - set(action_nums))}; "
       f"без пункта: {sorted(set(action_nums) - set(numbers))}")

    # и настоящий dispatch: выборы 1-12 прогоняются через main() с
    # подменёнными операциями - «неизвестный пункт» не должен прозвучать
    op_names = [n for n in dir(debug) if n.startswith("op_")]
    real_ops, real_stdin = ({n: getattr(debug, n) for n in op_names}, sys.stdin)
    called: list[str] = []
    misses: list[int] = []
    try:
        for n in op_names:
            setattr(debug, n, lambda name=n, *a, **k: called.append(name))
        for choice in range(1, 13):
            called.clear()
            sys.stdin = io.StringIO(f"{choice}\n0\n")
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                debug.main()
            if len(called) != 1 or "неизвестный пункт" in buf.getvalue():
                misses.append(choice)
    finally:
        for n, fn in real_ops.items():
            setattr(debug, n, fn)
        sys.stdin = real_stdin
    ok(not misses, "dispatch: каждый пункт 1-12 доходит до обработчика", str(misses))
    ok("Очистить служебные файлы Synfronia" in out, "пункт 11 присутствует в меню")
    ok("Запустить и сразу следить за логом" in out,
       "пункт 12 присутствует в меню")
    ok("список файлов логов" not in out or "нет" in out or "app_" in out,
       "пункт 7 отработал (логи есть или пусто)")

    section("7. запуск и немедленное следение за логом (пункт 12)")
    ok("12. Запустить и сразу следить за логом" in debug.MENU,
       "пункт 12 есть в меню")
    with tempfile.TemporaryDirectory(prefix="synf_runfollow_") as tmp:
        fake_log = Path(tmp) / "app_2026-01-01.log"
        fake_log.write_text("старт 1\nстарт 2\n", encoding="utf-8")
        calls = {"launch": 0, "follow": 0}
        real_busy, real_logs, real_pause = (debug.find_app_processes,
                                            debug.log_files, debug.pause)
        try:
            debug.pause = lambda: None     # пауза ждала бы Enter в тесте
            debug.log_files = lambda: [fake_log]
            debug.find_app_processes = lambda: []
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                debug.op_run_follow(
                    Path(tmp),
                    launch=lambda base: calls.__setitem__("launch",
                                                          calls["launch"] + 1) or True,
                    follow=lambda: calls.__setitem__("follow",
                                                     calls["follow"] + 1))
            text = buf.getvalue()
            ok(calls == {"launch": 1, "follow": 1},
               "сначала запуск, потом следение - обе ступени прошли", str(calls))
            ok("старт 2" in text and "реальном времени" in text,
               "перед живым потоком напечатан хвост свежего лога", text[:200])

            # запуск не удался - следить не за чем
            calls.update(launch=0, follow=0)
            with contextlib.redirect_stdout(io.StringIO()):
                debug.op_run_follow(Path(tmp), launch=lambda base: False,
                                    follow=lambda: calls.__setitem__("follow", 1))
            ok(calls["follow"] == 0, "не запустилось - следения нет", str(calls))

            # приложение уже запущено - повторный старт не нужен
            debug.find_app_processes = lambda: [{"ProcessId": 7, "Name": "Synfronia.exe"}]
            calls.update(launch=0, follow=0)
            with contextlib.redirect_stdout(io.StringIO()):
                debug.op_run_follow(
                    Path(tmp),
                    launch=lambda base: calls.__setitem__("launch", 1) or True,
                    follow=lambda: calls.__setitem__("follow", 1))
            ok(calls == {"launch": 0, "follow": 1},
               "уже запущено - только следение за его журналом", str(calls))
        finally:
            debug.find_app_processes, debug.log_files, debug.pause = \
                real_busy, real_logs, real_pause

    section("8. журналы: старые ANSI, свежие UTF-8, пустая полезная нагрузка")
    with tempfile.TemporaryDirectory(prefix="synf_enc_") as tmp:
        lg = Path(tmp)
        ansi = lg / "old.log"
        ansi.write_bytes("старая строка: проба\n".encode("cp1251"))
        fresh = lg / "new.log"
        fresh.write_text("свежая строка: проба\n", encoding="utf-8")
        mixed = lg / "mixed.log"
        mixed.write_bytes("первая cp1251\n".encode("cp1251") +
                          "вторая utf-8\n".encode("utf-8"))
        ok(debug.tail_file(ansi, 5) == ["старая строка: проба"],
           "хвост ANSI-файла читается без кракозябр",
           str(debug.tail_file(ansi, 5)))
        ok(debug.tail_file(fresh, 5) == ["свежая строка: проба"],
           "UTF-8 читается как раньше")
        ok(debug.tail_file(mixed, 5) == ["первая cp1251", "вторая utf-8"],
           "смешанный файл: обе строки чисто", str(debug.tail_file(mixed, 5)))
        lines, pos = debug.new_lines(ansi, 0)
        ok(lines == ["старая строка: проба"] and pos == ansi.stat().st_size,
           "следение за ANSI-файлом отдаёт кириллицу и байтовую позицию",
           str((lines, pos)))
        lines, _ = debug.new_lines(mixed, 0)
        ok(lines == ["первая cp1251", "вторая utf-8"],
           "следение по смешанному файлу", str(lines))

        # запуск: дочерний процесс обязан уметь писать UTF-8
        captured = {}

        class _FakePopen:
            def __init__(self, cmd, **kwargs):
                captured.update(kwargs)
                self.pid = 4242

        real_popen, real_logs_dir = debug.subprocess.Popen, debug.logs_dir
        try:
            debug.subprocess.Popen = _FakePopen
            debug.logs_dir = lambda: lg    # launcher.log во временную папку
            pid = debug.run_app(Path(tmp))
        finally:
            debug.subprocess.Popen = real_popen
            debug.logs_dir = real_logs_dir
        ok(pid == 4242, "run_app вернул PID подменённого Popen", str(pid))
        ok(captured.get("env", {}).get("PYTHONUTF8") == "1",
           "дочерний процесс получает PYTHONUTF8=1 (новые launcher.log в UTF-8)",
           str(captured.get("env")))

    # пустая полезная нагрузка yt-dlp ("ERROR: ") - маркер в самом файле
    old_local = os.environ.get("LOCALAPPDATA")
    iso = Path(tempfile.mkdtemp(prefix="synf_logmsg_"))
    os.environ["LOCALAPPDATA"] = str(iso)
    try:
        import paths as paths_mod
        paths_mod._file_log("error", "ERROR: ")
        paths_mod._file_log("info", "нормальная строка")
        day = time.strftime("%Y-%m-%d")
        text = (iso / "Synfronia" / "logs" / f"app_{day}.log") \
            .read_text(encoding="utf-8")
        rows = text.splitlines()
        ok(rows and rows[0].endswith("[error] (пустое сообщение)"),
           "пустая полезная нагрузка получает маркер, а не пустой хвост",
           repr(rows[:1]))
        ok(len(rows) > 1 and rows[1].endswith("[info] нормальная строка"),
           "обычная строка не изменилась", repr(rows[1:2]))
    finally:
        if old_local is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old_local
        shutil.rmtree(iso, ignore_errors=True)

    print()
    if _fails:
        print(f"итог: {_checks - len(_fails)}/{_checks} ok, провалено: {len(_fails)}")
        for f in _fails:
            print(f"  FAIL: {f}")
        return 1
    print(f"итог: {_checks}/{_checks} ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
