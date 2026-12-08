r"""Проверка вшитых/скачиваемых шрифтов без сети.

Что проверяем (fonts.seed_bundled_fonts / fonts.download_test_fonts):
  1. раскладка вшитого шрифта: семейство, лицензия и README на месте;
  2. повторный запуск ничего не перезаписывает (пользовательские файлы целы);
  3. докачка с сети (подменённый urlopen): файл валиден, семейство появилось;
  4. повторная докачка не качает заново (existing skip);
  5. битый ответ отбрасывается, .part-* не остаётся, семейств не хватает;
  6. обрыв сети не роняет вызов и не мешает следующим шрифтам;
  7. файлы в assets/fonts совпадают с разложенными по байтам (сборка не режет);
  8. лимиты встраивания: размер файла, Content-Length/тело при докачке и
     суммарный размер страницы (граница включительная, лишнее отбрасывается).

Запуск:  python tools/check_test_fonts.py
Сеть:    set SYNFONIA_FONTS_NETWORK=1 — дополнительно качает шрифты по-настоящему.
"""

import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import utf8_console  # локальный помощник tools/, доступен по sys.path[0] скрипта

utf8_console.force_utf8()

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

ASSETS = ROOT / "assets" / "fonts"
FAMILIES = {"JetBrains Mono"}

_fails: list[str] = []
_checks = 0


def ok(cond: bool, label: str, detail: str = "") -> bool:
    global _checks
    _checks += 1
    if cond:
        print(f"  ok   {label}")
        return True
    print(f"  FAIL {label}{(': ' + detail) if detail else ''}")
    _fails.append(label)
    return False


class _Resp(io.BytesIO):
    """Заглушка urlopen: отдаёт заранее заданные байты + Content-Length."""

    def __init__(self, data: bytes, length: int | None = None):
        super().__init__(data)
        self.headers = {"Content-Length": str(length if length is not None else len(data))}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _fake_urlopen(payload: dict[str, bytes]):
    """Возвращает подмену urlopen, раздающую payload по имени файла."""
    calls: list[str] = []

    def opener(req, timeout=None):
        url = getattr(req, "full_url", str(req))
        calls.append(url)
        for name, data in payload.items():
            if name in url:
                return _Resp(data)
        raise OSError(f"404 {url}")

    opener.calls = calls  # type: ignore[attr-defined]
    return opener


def section(title: str) -> None:
    print(f"\n{title}")


def main() -> int:
    if not ASSETS.is_dir():
        print(f"FAIL нет папки {ASSETS}")
        return 1
    iso = Path(tempfile.mkdtemp(prefix="synf-check-fonts-"))
    os.environ["LOCALAPPDATA"] = str(iso)
    try:
        return _run(iso)
    finally:
        # каталог проб убираем всегда, даже если проверка упала исключением
        shutil.rmtree(iso, ignore_errors=True)


def _run(iso: Path) -> int:
    for mod in ("fonts",):
        sys.modules.pop(mod, None)
    import fonts  # после подмены LOCALAPPDATA: путь считается на импорте

    root = fonts._fonts_root()
    print(f"изолированный LOCALAPPDATA: {iso}")

    # 1. раскладка вшитых шрифтов
    section("1. раскладка вшитых шрифтов")
    report = fonts.seed_bundled_fonts()
    ok(sorted(report["added"]) == sorted(fonts.BUNDLED_FONTS), "все вшитые шрифты разложены",
       str(report))
    ok(not report["failed"], "без ошибок", str(report["failed"]))
    for name in fonts.BUNDLED_FONTS:
        ok((root / name).is_file() and (root / name).stat().st_size > 1024, f"{name} на месте")
    for name in fonts.BUNDLED_LICENSES:
        ok((root / name).is_file(), f"{name} (лицензия) скопирован")
    ok((root / "README.txt").is_file(), "README.txt написан")
    fams = fonts.load_fonts()
    ok(set(fams) == FAMILIES, "распознано единственное семейство JetBrains Mono", str(sorted(fams)))
    ok(fonts.fonts_embed()["mono"] == ["JetBrains Mono"], "JetBrains Mono помечен моно",
       str(fonts.fonts_embed()["mono"]))
    ok(all(f["variable"] for f in fams.get("JetBrains Mono", [])),
       "JetBrains Mono распознан как вариативный")
    css = fonts.font_css(sorted(FAMILIES))
    ok(0 < len(css) < fonts.MAX_TOTAL_BYTES, "@font-face уложился в лимит страницы",
       f"{len(css)} байт")

    # 2. идемпотентность + приоритет пользовательских файлов
    section("2. повторный запуск не трогает файлы")
    (root / "Inter.ttf").write_bytes((ASSETS / "JetBrainsMono.ttf").read_bytes())
    again = fonts.seed_bundled_fonts()
    ok(again["added"] == [] and sorted(again["skipped"]) == sorted(fonts.BUNDLED_FONTS),
       "второй запуск ничего не добавил", str(again))
    ok((root / "Inter.ttf").read_bytes() == (ASSETS / "JetBrainsMono.ttf").read_bytes(),
       "пользовательский файл не перезаписан")
    (root / "Inter.ttf").unlink()  # юзерский пример кончился - дальше докачка

    # 3-4. докачка с сети
    section("3. докачка из сети (urlopen подменён)")
    saved_urlopen = fonts.urllib.request.urlopen
    jb = (ASSETS / "JetBrainsMono.ttf").read_bytes()
    opener = _fake_urlopen({"JetBrainsMono%5Bwght%5D.ttf": jb})
    fonts.urllib.request.urlopen = opener
    try:
        (root / "JetBrainsMono.ttf").unlink()
        res = fonts.download_test_fonts(["JetBrainsMono.ttf"], on_log=lambda *_: None)
        ok(res["added"] == ["JetBrainsMono.ttf"], "шрифт скачан", str(res))
        ok((root / "JetBrainsMono.ttf").stat().st_size == len(jb),
           "размер совпадает с источником")
        ok("JetBrains Mono" in fonts.load_fonts(), "семейство появилось после докачки")
        res2 = fonts.download_test_fonts(["JetBrainsMono.ttf"], on_log=lambda *_: None)
        ok(res2["skipped"] == ["JetBrainsMono.ttf"] and not res2["added"],
           "повтор не качает заново", str(res2))
        ok(len(opener.calls) == 1, "urlopen вызван один раз", str(len(opener.calls)))

        # 5. битый ответ
        section("5. битый ответ отбрасывается")
        (root / "JetBrainsMono.ttf").unlink()
        fonts.urllib.request.urlopen = _fake_urlopen(
            {"JetBrainsMono": b"definitely not a font" * 500})
        res3 = fonts.download_test_fonts(["JetBrainsMono.ttf"], on_log=lambda *_: None)
        ok(res3["failed"] == ["JetBrainsMono.ttf"], "битый файл в failed", str(res3))
        ok(not (root / "JetBrainsMono.ttf").exists(), "битый файл не попал в папку")
        ok(not list(root.glob(".part-*")), "временных .part-* не осталось")
        ok("JetBrains Mono" not in fonts.load_fonts(), "семейства в списке нет без файла")

        # 6. сеть недоступна
        section("6. обрыв сети не ломает вызов")
        def boom(req, timeout=None):
            raise OSError("connection reset by peer")
        fonts.urllib.request.urlopen = boom
        res4 = fonts.download_test_fonts(["JetBrainsMono.ttf"], on_log=lambda *_: None)
        ok(res4["failed"] == ["JetBrainsMono.ttf"], "ошибка сети в failed", str(res4))
        ok(not (root / "JetBrainsMono.ttf").exists(), "файл не создан")
        ok(not list(root.glob(".part-*")), "временных файлов не осталось")
    finally:
        fonts.urllib.request.urlopen = saved_urlopen

    # 7. вшитые файлы совпадают с assets (иначе сборка обрежет бинарники)
    section("7. целостность вшитых файлов")
    # после неудачных скачиваний папка неполна — раскладываем заново
    reseed = fonts.seed_bundled_fonts()
    ok(not reseed["failed"], "повторная раскладка без ошибок", str(reseed))
    ok(all((root / n).is_file() for n in fonts.BUNDLED_FONTS),
       "повторная раскладка восстанавливает недостающее", str(reseed["added"]))
    tracked = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "assets/fonts"],
        capture_output=True, text=True, check=False, timeout=60,
    ).stdout.split()
    ok(len(tracked) >= len(fonts.BUNDLED_FONTS) + len(fonts.BUNDLED_LICENSES),
       "файлы assets/fonts под git", str(tracked))
    ok(all((ROOT / p).is_file() for p in tracked), "все файлы из git на месте")
    for name in fonts.BUNDLED_FONTS:
        ok((ASSETS / name).stat().st_size == (root / name).stat().st_size,
           f"{name}: размер в сборке = в папке шрифтов")
        ok((ASSETS / name).read_bytes() == (root / name).read_bytes(),
           f"{name}: байты совпадают с assets/fonts")

    # 8. лимиты встраивания (MAX_FONT_BYTES / MAX_TOTAL_BYTES)
    section("8. лимиты встраивания")
    # 8a. размер одного файла: граница строгая (>), ровно лимит проходит
    at_limit = root / "AtLimit.woff"
    over_limit = root / "OverLimit.woff"
    at_limit.write_bytes(b"\0" * fonts.MAX_FONT_BYTES)
    over_limit.write_bytes(b"\0" * (fonts.MAX_FONT_BYTES + 1))
    ok(fonts._check_font(at_limit) == "AtLimit", "файл ровно на лимите размера проходит")
    ok(fonts._check_font(over_limit) == "", "файл больше лимита размера отброшен")
    ok(fonts._face_for(at_limit) is not None, "начертание ровно на лимите принимается")
    ok(fonts._face_for(over_limit) is None, "начертание больше лимита отброшено")
    fams = fonts.load_fonts()
    ok("AtLimit" in fams and "OverLimit" not in fams,
       "в семействах только файл на лимите", str(sorted(fams)))
    # base64 от файла ровно на MAX_FONT_BYTES: полезная нагрузка data:URI
    # (4/3 размера файла). Влезает ли она в лимит страницы, решают константы -
    # проверка не должна просто утверждать пустой результат
    b64 = 4 * ((fonts.MAX_FONT_BYTES + 2) // 3)
    fits = b64 <= fonts.MAX_TOTAL_BYTES
    ok(bool(fonts.font_css(["AtLimit"])) == fits,
       f"встраивание файла на лимите файла: base64 {b64} "
       f"{'влезает' if fits else 'не влезает'} в лимит страницы {fonts.MAX_TOTAL_BYTES}")
    at_limit.unlink()
    over_limit.unlink()
    fonts.load_fonts()

    # 8b. суммарный лимит страницы: режется по начертанию, граница тоже строгая
    saved_total = fonts.MAX_TOTAL_BYTES
    twin_a, twin_b = root / "TwinA.ttf", root / "TwinB.ttf"
    twin_a.write_bytes(jb)
    twin_b.write_bytes(jb)
    try:
        fonts.load_fonts()
        faces = fonts._faces_for("JetBrains Mono")
        ok(len(faces) == 3, "лимит страницы проверяется на трёх начертаниях", str(len(faces)))
        uri = len(faces[0]["uri"])
        fonts.MAX_TOTAL_BYTES = uri
        one = fonts.font_css(["JetBrains Mono"])
        ok(one.count("@font-face") == 1, "ровно на лимите страницы встроен один шрифт",
           f"{one.count('@font-face')} при лимите {uri}")
        fonts.MAX_TOTAL_BYTES = uri - 1
        none = fonts.font_css(["JetBrains Mono"])
        ok(none.count("@font-face") == 0, "на байт меньше лимита - не встроен никто",
           f"{none.count('@font-face')} при лимите {uri - 1}")
        fonts.MAX_TOTAL_BYTES = 2 * uri
        two = fonts.font_css(["JetBrains Mono"])
        ok(two.count("@font-face") == 2, "два шрифта ровно на границе лимита",
           f"{two.count('@font-face')} при лимите {2 * uri}")
        embedded = sum(len(m) for m in re.findall(r"src:url\((data:[^)]+)\)", two))
        ok(embedded == 2 * uri, "сумма встроенных data:URI ровно на лимите", str(embedded))
    finally:
        fonts.MAX_TOTAL_BYTES = saved_total
        twin_a.unlink()
        twin_b.unlink()
        fonts.load_fonts()

    # 8c. лимит при докачке: заявленный Content-Length и фактическое тело
    (root / "JetBrainsMono.ttf").unlink()
    saved_urlopen = fonts.urllib.request.urlopen
    try:
        fonts.urllib.request.urlopen = (
            lambda req, timeout=None: _Resp(jb, length=fonts.MAX_FONT_BYTES))
        res = fonts.download_test_fonts(["JetBrainsMono.ttf"], on_log=lambda *_: None)
        ok(res["added"] == ["JetBrainsMono.ttf"],
           "Content-Length ровно на лимите не мешает скачиванию", str(res))
        (root / "JetBrainsMono.ttf").unlink()
        fonts.urllib.request.urlopen = (
            lambda req, timeout=None: _Resp(jb, length=fonts.MAX_FONT_BYTES + 1))
        res = fonts.download_test_fonts(["JetBrainsMono.ttf"], on_log=lambda *_: None)
        ok(res["failed"] == ["JetBrainsMono.ttf"],
           "Content-Length больше лимита -> отказ", str(res))
        ok(not (root / "JetBrainsMono.ttf").exists() and not list(root.glob(".part-*")),
           "после отказа по Content-Length ничего не осталось")
        # тело - НАСТОЯЩИЙ шрифт, добитый до MAX_FONT_BYTES + 1: битым его не
        # назвать, поэтому единственная причина отказа - лимит размера
        oversize = jb + b"\0" * max(0, fonts.MAX_FONT_BYTES + 1 - len(jb))
        fonts.urllib.request.urlopen = (
            lambda req, timeout=None: _Resp(oversize, length=1024))
        res = fonts.download_test_fonts(["JetBrainsMono.ttf"], on_log=lambda *_: None)
        ok(res["failed"] == ["JetBrainsMono.ttf"],
           "тело больше лимита отброшено после скачивания", str(res))
        ok(not (root / "JetBrainsMono.ttf").exists() and not list(root.glob(".part-*")),
           "тело сверх лимита не оставило файлов")
    finally:
        fonts.urllib.request.urlopen = saved_urlopen
        fonts.seed_bundled_fonts()

    # опционально: настоящая сеть
    if os.environ.get("SYNFONIA_FONTS_NETWORK") == "1":
        section("9. сетевой smoke-тест (SYNFONIA_FONTS_NETWORK=1)")
        net = Path(tempfile.mkdtemp(prefix="synf-check-fonts-net-"))
        os.environ["LOCALAPPDATA"] = str(net)
        try:
            sys.modules.pop("fonts", None)
            import fonts as fonts2
            res = fonts2.download_test_fonts(on_log=lambda lvl, msg: print(f"    [{lvl}] {msg}"))
            ok(len(res["added"]) == len(fonts2.BUNDLED_FONTS), "все шрифты скачались по сети", str(res))
            ok(set(fonts2.load_fonts()) == FAMILIES, "семейства на месте после сети")
        finally:
            shutil.rmtree(net, ignore_errors=True)

    print(f"\nитог: {_checks - len(_fails)}/{_checks} ok")
    if _fails:
        print("провалено: " + ", ".join(_fails))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
