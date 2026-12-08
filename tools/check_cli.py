r"""Проверка CLI: download.py (разбор аргументов) и core.py (точка входа).

CLI - отдельный вход в тот же движок, и его легко сломать правкой общих
имён в core.py. Здесь main() гоняется с подменёнными Downloader/FtpConfig/
обходом - без сети и без yt-dlp:

  * значения по умолчанию доходят до Downloader.download как есть;
  * флаги (--dest/--subtitles/--quality/--transcode/--lang/--playlist/
    --no-group) не теряются и не путаются местами;
  * --no-ftp не создаёт FtpConfig, а без него FTP из настроек передаётся;
  * обход: off не трогает dpi.auto, on/ask включают принудительно, auto -
    по настройке; finish зовётся только если обход реально поднялся;
  * код возврата = 1 только при остановленной загрузке;
  * оба --help собираются, и в них есть ключевые опции.

    python tools\check_cli.py
"""

import io
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import utf8_console  # локальный помощник tools/, доступен по sys.path[0] скрипта

utf8_console.force_utf8()

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# изолируем настройки и логи до импорта: main() читает settings
_ISO = Path(tempfile.mkdtemp(prefix="synf-check-cli-"))
os.environ["LOCALAPPDATA"] = str(_ISO)

import download  # noqa: E402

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


class FakeDownloader:
    calls: list[dict] = []
    stopped = False

    def __init__(self, on_log=None, lang="en") -> None:
        self.lang = lang

    def download(self, url, dest, **kw) -> None:
        FakeDownloader.calls.append({"url": url, "dest": str(dest),
                                     "lang": self.lang, **kw})


class FakeFtp:
    made: list["FakeFtp"] = []

    def __init__(self, settings, lang) -> None:
        self.settings = settings
        self.lang = lang
        self.enabled = bool(settings.get("ftp_on"))
        FakeFtp.made.append(self)


def run_cli(argv: list[str]) -> int:
    # чистим ДО прогона: после - вызовы читают проверки
    FakeDownloader.calls.clear()
    saved = sys.argv
    sys.argv = ["download.py"] + argv
    try:
        with redirect_stdout(io.StringIO()):
            return download.main()
    finally:
        sys.argv = saved


def main() -> int:
    settings = {"ftp_on": True, "ftp_active": True, "dpi_orch": "ask",
                "language": "en"}
    auto_calls: list[dict] = []
    finish_calls: list[dict] = []
    saved = {
        "Downloader": download.Downloader,
        "FtpConfig": download.FtpConfig,
        "load_settings": download.load_settings,
        "default_download_dir": download.default_download_dir,
        "registry_autofill": download.dpi.registry_autofill,
        "seed_bundled_bypass": download.dpi.seed_bundled_bypass,
        "pending_restore": download.dpi.pending_restore,
        "DpiConfig": download.dpi.DpiConfig,
        "auto": download.dpi.auto,
        "finish": download.dpi.finish,
    }

    def fake_auto(cfg, log=None, force=False):
        auto_calls.append({"force": force})
        return {"ok": True, "started": True, "original": {"was": "off"}}

    def fake_finish(cfg, log=None):
        finish_calls.append({})

    try:
        download.Downloader = FakeDownloader
        download.FtpConfig = FakeFtp
        download.load_settings = lambda: dict(settings)
        download.default_download_dir = lambda: Path("D:/Videos")
        download.dpi.registry_autofill = lambda on_log=None: None
        download.dpi.seed_bundled_bypass = lambda on_log=None: None
        download.dpi.pending_restore = lambda: False
        download.dpi.DpiConfig = lambda s, lang: {"settings": s, "lang": lang}
        download.dpi.auto = fake_auto
        download.dpi.finish = fake_finish

        # 1. значения по умолчанию
        section("1. значения по умолчанию")
        code = run_cli(["https://youtu.be/x"])
        call = FakeDownloader.calls[0] if FakeDownloader.calls else {}
        ok(code == 0, "успешный вызов возвращает 0", str(code))
        ok(call.get("dest") == str(Path("D:/Videos")), "папка по умолчанию", call.get("dest"))
        ok(call.get("playlist") is False and call.get("group") is True,
           "не плейлист и с подпапкой по умолчанию", f'{call.get("playlist")}/{call.get("group")}')
        ok(call.get("subtitles") == "en" and call.get("quality") == "lossless"
           and call.get("transcode") == "none",
           "субтитры/качество/кодек по умолчанию")
        ok(call.get("lang") == "en", "язык по умолчанию", call.get("lang"))
        ok(isinstance(call.get("ftp"), FakeFtp), "FTP из настроек передан")
        ok(auto_calls and auto_calls[-1]["force"] is False,
           "обход auto: без принуждения", str(auto_calls[-1]))
        ok(len(finish_calls) == 1, "обход поднялся - finish после загрузки", str(len(finish_calls)))

        # 2. флаги
        section("2. флаги")
        code = run_cli(["https://youtu.be/y", "--dest", "D:/out", "--subtitles", "ru",
                        "--quality", "720", "--transcode", "nvenc", "--lang", "ru",
                        "--playlist", "--no-group"])
        call = FakeDownloader.calls[0]
        ok(code == 0 and call["dest"] == "D:/out" and call["lang"] == "ru",
           "dest и lang доходят", f'{call["dest"]}/{call["lang"]}')
        ok(call["subtitles"] == "ru" and call["quality"] == "720"
           and call["transcode"] == "nvenc", "субтитры/качество/кодек доходят")
        ok(call["playlist"] is True and call["group"] is False,
           "--playlist и --no-group", f'{call["playlist"]}/{call["group"]}')

        # 3. плейлист по ссылке
        section("3. плейлист по ссылке")
        run_cli(["https://www.youtube.com/watch?v=a&list=PL123"])
        ok(FakeDownloader.calls[0]["playlist"] is True,
           "?list= в ссылке включает плейлист без --playlist")

        # 4. FTP
        section("4. FTP")
        FakeFtp.made.clear()
        run_cli(["https://youtu.be/z", "--no-ftp"])
        ok(not FakeFtp.made and FakeDownloader.calls[0]["ftp"] is None,
           "--no-ftp: FtpConfig не создаётся, ftp=None")
        run_cli(["https://youtu.be/z"])
        ok(len(FakeFtp.made) == 1 and isinstance(FakeDownloader.calls[0]["ftp"], FakeFtp),
           "без --no-ftp FTP включённых настроек передаётся")
        settings["ftp_on"] = False
        run_cli(["https://youtu.be/z"])
        ok(FakeDownloader.calls[0]["ftp"] is not None
           and not FakeDownloader.calls[0]["ftp"].enabled,
           "FTP выключен в настройках - конфиг передан, но enabled=False")
        settings["ftp_on"] = True

        # 5. обход
        section("5. обход")
        auto_calls.clear()
        finish_calls.clear()
        run_cli(["https://youtu.be/z", "--bypass", "off"])
        ok(not auto_calls and not finish_calls, "--bypass off не трогает обход")
        run_cli(["https://youtu.be/z", "--bypass", "on"])
        ok(auto_calls and auto_calls[-1]["force"] is True, "--bypass on принудительный")
        run_cli(["https://youtu.be/z", "--bypass", "ask"])
        ok(auto_calls and auto_calls[-1]["force"] is True,
           "--bypass ask в терминале = принудительно")
        auto_calls.clear()

        def fake_auto_fail(cfg, log=None, force=False):
            auto_calls.append({"force": force})
            return {"ok": False, "error": "нет прав"}

        download.dpi.auto = fake_auto_fail
        finish_calls.clear()
        run_cli(["https://youtu.be/z", "--bypass", "on"])
        ok(not finish_calls, "обход не поднялся - finish не зовётся")
        download.dpi.auto = fake_auto

        # 6. код возврата
        section("6. код возврата")
        FakeDownloader.stopped = True
        ok(run_cli(["https://youtu.be/z"]) == 1, "остановленная загрузка - код 1")
        FakeDownloader.stopped = False

        # 7. плохой выбор
        section("7. плохой выбор")
        try:
            with redirect_stderr(io.StringIO()):
                run_cli(["https://youtu.be/z", "--quality", "huge"])
            ok(False, "неизвестное качество отвергнуто")
        except SystemExit as exc:
            ok(exc.code == 2, "неизвестное качество - код 2", str(exc.code))

        # 8. --help обеих точек входа
        section("8. --help")
        env = dict(os.environ, PYTHONUTF8="1")
        for script, must in (("download.py", "--no-ftp"), ("core.py", "--transcode")):
            proc = subprocess.run([sys.executable, str(ROOT / script), "--help"],
                                  capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", env=env, timeout=60)
            ok(proc.returncode == 0 and must in (proc.stdout or ""),
               f"{script} --help собирается и знает {must}",
               f"код {proc.returncode}: {(proc.stderr or '')[-160:]}")
    finally:
        for name, val in saved.items():
            if name in ("registry_autofill", "seed_bundled_bypass", "pending_restore",
                        "DpiConfig", "auto", "finish"):
                setattr(download.dpi, name, val)
            else:
                setattr(download, name, val)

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
