r"""Проверка чистых узлов downloader.py: без сети и без запуска yt-dlp.

Загрузку здесь не гоняем: только чистые функции и постпроцессор суффикса
качества на реальных временных файлах.

  1. _quality_suffix_name - суффикс лимита качества: обычный, слияние с уже
     имеющимся [720p]/[HEVC], идемпотентность, файл без расширения;
  2. QualitySuffixPP.run - lossless и малая высота не трогают файл, большая
     переименовывает и обновляет info, без filepath - no-op (ffmpeg не
     запускается: у PP нет ни одного вызова к нему);
  3. Downloader._build_opts - подпапка плейлиста только при playlist+group,
     noplaylist, format из QUALITY_FORMATS, ключи субтитров, retries и
     socket_timeout из сетевых настроек;
  4. _result_items - видео и субтитры с метаданными, дерево плейлиста,
     дубликаты, мусор (.part, картинка, старый mtime) и fallback-обход папки.

    python tools\check_downloader.py
"""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import utf8_console  # локальный помощник tools/, доступен по sys.path[0] скрипта

utf8_console.force_utf8()

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# изолируем настройки и логи до импорта downloader: Downloader читает
# settings.json в конструкторе, а чек не должен трогать настройки пользователя
_ISO = Path(tempfile.mkdtemp(prefix="synf-check-downloader-"))
os.environ["LOCALAPPDATA"] = str(_ISO)

import downloader  # noqa: E402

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


def touch(path: Path, mtime: float | None = None) -> Path:
    """Настоящий файл на диске (не в репозитории: path - внутри _ISO)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def main() -> int:
    when = time.time() - 5   # всё созданное сейчас проходит проверку свежести
    work = _ISO / "work"
    work.mkdir(parents=True, exist_ok=True)

    # 1. _quality_suffix_name: имя файла + лимит
    section("1. _quality_suffix_name")
    q = downloader._quality_suffix_name
    ok(q("video.mp4", 240) == "video [240p].mp4",
       "обычный суффикс добавляется перед расширением", q("video.mp4", 240))
    ok(q("video [720p].mp4", 240) == "video [240p].mp4",
       "старый лимит качества заменяется, а не дублируется", q("video [720p].mp4", 240))
    ok(q("video [HEVC].mp4", 240) == "video [240p HEVC].mp4",
       "[HEVC] сохраняется при добавлении лимита", q("video [HEVC].mp4", 240))
    ok(q("video [720p HEVC].mp4", 240) == "video [240p HEVC].mp4",
       "[720p HEVC] сливается в [240p HEVC]", q("video [720p HEVC].mp4", 240))
    once = q("video.mkv", 480)
    ok(q(once, 480) == once,
       "идемпотентность: повторное применение даёт то же имя", q(once, 480))
    ok(q("video", 240) == "video [240p]",
       "файл без расширения: суффикс в конец", q("video", 240))

    # 2. QualitySuffixPP.run: переименование по лимиту
    section("2. QualitySuffixPP.run")
    pp240 = downloader.QualitySuffixPP(None, "240", "ru")

    loss_file = touch(work / "lossless.mp4")
    info = {"filepath": str(loss_file), "formats": [{"height": 1080}]}
    files, out = downloader.QualitySuffixPP(None, "lossless", "ru").run(info)
    ok(files == [] and out["filepath"] == str(loss_file) and loss_file.exists(),
       "lossless: файл не тронут", str(out.get("filepath")))

    small = touch(work / "small.mp4")
    info = {"filepath": str(small), "formats": [{"height": 240}]}
    _files, out = pp240.run(info)
    ok(out["filepath"] == str(small) and small.exists(),
       "исходная высота <= лимита: не тронут", f'{out.get("filepath")} {small.exists()}')

    nosrc = touch(work / "nosrc.mp4")
    info = {"filepath": str(nosrc)}
    _files, out = pp240.run(info)
    ok(out["filepath"] == str(nosrc) and nosrc.exists(),
       "нет formats: источник неизвестен - не тронут")

    big = touch(work / "big.mp4")
    info = {"filepath": str(big), "formats": [{"height": 480}, {"height": 1080}]}
    _files, out = pp240.run(info)
    target = work / "big [240p].mp4"
    ok(not big.exists() and target.exists(),
       "выше лимита: файл переименован", f'{big.exists()} -> {target.exists()}')
    ok(out.get("filepath") == str(target) and out.get("_filename") == str(target),
       "info обновлён: filepath и _filename", f'{out.get("filepath")} {out.get("_filename")}')

    info = {"formats": [{"height": 1080}]}
    files, out = pp240.run(info)
    ok(files == [] and out is info and not out.get("filepath"),
       "нет filepath: no-op, info вернулся как есть")

    done = touch(work / "done [240p].mp4")
    info = {"filepath": str(done), "formats": [{"height": 1080}]}
    _files, out = pp240.run(info)
    ok(out["filepath"] == str(done) and done.exists(),
       "имя уже с этим лимитом: второй суффикс не лепится", out["filepath"])

    # 3. Downloader._build_opts: опции без запуска yt-dlp
    section("3. Downloader._build_opts")
    dl = downloader.Downloader(lang="en")
    dest = str(_ISO / "out")
    grouped = dl._build_opts(dest, True, True, "off", "lossless")
    ok(grouped["outtmpl"] == os.path.join(dest, "%(playlist_title)s", "%(title)s.%(ext)s"),
       "плейлист + группировка: подпапка плейлиста", grouped["outtmpl"])
    flat_group = dl._build_opts(dest, True, False, "off", "lossless")
    ok(flat_group["outtmpl"] == os.path.join(dest, "%(title)s.%(ext)s"),
       "group=False: плоский путь", flat_group["outtmpl"])
    flat_pl = dl._build_opts(dest, False, True, "off", "lossless")
    ok(flat_pl["outtmpl"] == os.path.join(dest, "%(title)s.%(ext)s"),
       "playlist=False: плоский путь", flat_pl["outtmpl"])
    ok(grouped["noplaylist"] is False and flat_pl["noplaylist"] is True,
       "noplaylist = not playlist", f'{grouped["noplaylist"]}/{flat_pl["noplaylist"]}')
    for quality in ("lossless", "720", "240"):
        got = dl._build_opts(dest, False, True, "off", quality)["format"]
        ok(got == downloader.QUALITY_FORMATS[quality],
           f"format({quality}) = QUALITY_FORMATS[{quality!r}]", got)
    got = dl._build_opts(dest, False, True, "off", "huge")["format"]
    ok(got == downloader.QUALITY_FORMATS["lossless"],
       "незнакомое качество -> lossless", got)
    subs = dl._build_opts(dest, False, True, "ru", "lossless")
    ok(subs.get("writesubtitles") is True,
       "субтитры ru: writesubtitles")
    ok(subs.get("writeautomaticsub") is True and subs.get("subtitleslangs") == ["ru"],
       "субтитры ru: writeautomaticsub и subtitleslangs", str(subs.get("subtitleslangs")))
    off = dl._build_opts(dest, False, True, "off", "lossless")
    extra = [k for k in ("writesubtitles", "writeautomaticsub", "subtitleslangs") if k in off]
    ok(not extra, "субтитры off: ключей субтитров нет", str(extra))
    ok(grouped["retries"] == dl._net["retries"]
       and grouped["fragment_retries"] == dl._net["retries"],
       "retries и fragment_retries из сетевых настроек",
       f'{grouped["retries"]}/{grouped["fragment_retries"]} vs {dl._net["retries"]}')
    ok(grouped["socket_timeout"] == dl._net["socket_timeout"],
       "socket_timeout из сетевых настроек",
       f'{grouped["socket_timeout"]} vs {dl._net["socket_timeout"]}')
    saved_load = downloader.load_settings
    try:
        downloader.load_settings = lambda: {"retries": 7, "socket_timeout": 5}
        tuned = downloader.Downloader(lang="en")
    finally:
        downloader.load_settings = saved_load
    tuned_opts = tuned._build_opts(dest, False, True, "off", "lossless")
    ok(tuned_opts["retries"] == 7 and tuned_opts["fragment_retries"] == 7,
       "свои retries из settings доходят до опций",
       f'{tuned_opts["retries"]}/{tuned_opts["fragment_retries"]}')
    ok(tuned_opts["socket_timeout"] == 5,
       "свой socket_timeout из settings доходит до опций", str(tuned_opts["socket_timeout"]))

    # 4. _result_items: готовые файлы и их метаданные
    section("4. _result_items")
    res = _ISO / "res"
    res.mkdir(parents=True, exist_ok=True)
    video = touch(res / "video.mp4")
    sub = touch(res / "video.ru.srt")
    info = {"filepath": str(video), "title": "Мой ролик", "id": "abc",
            "requested_subtitles": {"ru": {"filepath": str(sub)}}}
    items = downloader._result_items(info, str(res), when)
    ok(len(items) == 2, "видео и субтитры - две записи", str(items))
    by_path = dict(items)
    vmeta = by_path.get(str(video)) or {}
    ok(vmeta.get("title") == "Мой ролик" and vmeta.get("ext") == ".mp4"
       and vmeta.get("id") == "abc" and vmeta.get("playlist") == "",
       "метаданные видео: title/ext/id/playlist", str(vmeta))
    smeta = by_path.get(str(sub)) or {}
    ok(smeta.get("title") == "Мой ролик" and smeta.get("ext") == ".srt"
       and smeta.get("id") == "abc",
       "субтитры наследуют title и id, ext свой", str(smeta))

    child = touch(res / "child.mp4")
    tree = {"title": "PL", "entries": [
        {"filepath": str(child), "title": "Ребёнок", "id": "c1"}]}
    items = downloader._result_items(tree, str(res), when)
    cmeta = dict(items).get(str(child)) or {}
    ok(cmeta.get("playlist") == "PL", "ребёнок плейлиста получает playlist=PL",
       str(cmeta))
    ok(cmeta.get("title") == "Ребёнок" and cmeta.get("id") == "c1",
       "метаданные ребёнка не подменяются заголовком плейлиста", str(cmeta))

    nested = touch(res / "nested.mp4")
    tree = {"title": "Внешний", "entries": [{"entries": [{"filepath": str(nested)}]}]}
    items = downloader._result_items(tree, str(res), when)
    nmeta = dict(items).get(str(nested)) or {}
    ok(nmeta.get("playlist") == "Внешний",
       "вложенный плейлист: заголовок родителя наследуется", str(nmeta))

    info = {"filepath": str(video),
            "requested_subtitles": {"ru": {"filepath": str(video)}}}
    items = downloader._result_items(info, str(res), when)
    ok([p for p, _ in items].count(str(video)) == 1 and len(items) == 1,
       "дубликат пути не задваивается", str(items))

    part = touch(res / "video.part")
    img = touch(res / "cover.jpg")
    frag = touch(res / "clip.f137.mp4")
    old = touch(res / "old.mp4", mtime=when - 100)
    info = {"entries": [{"filepath": str(video)}, {"filepath": str(part)},
                        {"filepath": str(img)}, {"filepath": str(frag)},
                        {"filepath": str(old)}]}
    items = downloader._result_items(info, str(res), when)
    ok([p for p, _ in items] == [str(video)],
       "мусор (.part, картинка, .fNN, старый mtime) отброшен", str(items))

    fb = _ISO / "fallback"
    fresh = touch(fb / "fresh.mkv")
    touch(fb / "stale.mkv", mtime=when - 100)
    items = downloader._result_items({}, str(fb), when)
    ok(len(items) == 1 and items[0][0] == str(fresh),
       "fallback: обход папки, когда info пуст", str(items))
    fmeta = items[0][1] if items else {}
    ok(fmeta.get("title") == "fresh" and fmeta.get("ext") == ".mkv",
       "fallback-метаданные из имени файла", str(fmeta))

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
