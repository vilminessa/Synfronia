r"""Собирает страницу Synfronia со стабом pywebview для headless-проверок вёрстки.

Зачем: app.js и settings.js живут внутри <script> и сразу дёргают pywebview.api,
поэтому для проверки разметки нужен настоящий DOM + заглушка API. Стаб
подставляется перед первым <script>, дальше страницу открывает tools/ui_*.js
через CDP. Проверяется одна страница: окно у приложения одно, а карточка
настроек лежит в ней оверлеем, поэтому сценарий открывает её сам (--settings
или клик по шестерёнке).

    python tools/ui_probe_page.py     -> %LOCALAPPDATA%\Synfronia\probe\page.html
    python tools/ui_probe_page.py out.html             -> свой путь
    python tools/ui_probe_page.py --settings           -> карточка настроек открыта
    python tools/ui_probe_page.py --theme liquid_glass --lang de
"""

import json
import sys
from pathlib import Path

import utf8_console  # локальный помощник tools/, доступен по sys.path[0] скрипта

utf8_console.force_utf8()

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import settings_schema  # noqa: E402
import i18n  # noqa: E402
from paths import logs_dir  # noqa: E402
from themes import build_page  # noqa: E402

# Страница пробника - в %LOCALAPPDATA%\Synfronia\probe: в %TEMP% ничего не пишем.
PROBE_DIR = logs_dir().parent / "probe"

# Настройки в стабе берём из схемы: так пробник проверяет настоящие умолчания,
# а не отдельный список (он уже расходился с приложением).
def stub_settings(lang: str, theme: str = "scarred_mind") -> str:
    # тему тоже отдаём: applyTheme при старте красит :root по settings.theme,
    # и без неё ВСЕ скриншоты получались бы в дефолтной Scarred Mind,
    # как бы страница ни собиралась флагом --theme
    data = {**settings_schema.defaults(), "dest": r"C:\Downloads",
            "language": lang, "theme": theme}
    return json.dumps(data, ensure_ascii=False).replace("\\", "\\\\")


# Стаб API: init() и tick() должны пройти целиком, чтобы мы мерили реальную
# разметку, а не падение скрипта. Значения повторяют ответы Api.get_initial и
# Api.poll.
STUB = """<script>
(function () {
  var FONTS = {families: ["JetBrains Mono"], mono: ["JetBrains Mono"],
               count: 3, folder: "C:\\\\Synfronia\\\\fonts"};
  var state = {lang: %(lang)s, css: "", fontsRev: 0, dl: null,
               // как get_initial/poll настоящего Api: список кодировщиков общий
               // для обоих ответов (сценарий может подменить probe.transcoders)
               transcoders: ["libx265", "nvenc"],
               // счётчики запусков: зонд горячих клавиш проверяет, что
               // Enter/Ctrl+Enter реально дошли до API, а не только сняли фокус
               downloadStarts: 0, bulkStarts: 0, lastDownload: null,
               // ответ poll() для кнопки «Скачать»: сценарий задаёт probe.dl
               dlState: {busy: false, status: "", result: null,
                         progress: {mode: "determinate", value: 0}},
               // ffmpeg-оверлей: сценарий задаёт probe.ffmpeg (как настоящий
               // poll) и считает старты докачки (probe.ffmpegStarts)
               ffmpeg: {downloading: false, extracting: false, pct: 0,
                        ok: true, error: null},
               ffmpegStarts: 0,
               // массовая: построчные статусы и упавшие ссылки (задаёт сценарий)
               bulk: null, bulkFailed: [],
               // финальные статусы последней массовой (поле bulk_statuses)
               bulkStatuses: [],
               settingsOpen: %(settings_open)s, saved: [], dest: "", logs: [],
               // счётчик открытий страницы Diaspas: зонд кликает кнопку и
               // проверяет, что вызов дошёл до API
               diaspasOpened: 0};
  var settings = __SETTINGS__;
  function ok(r) { return Promise.resolve(r === undefined ? {} : r); }
  function uiState() {
    return {lang: state.lang, theme: settings.theme, ui_rev: 1, settings: settings,
            fonts_rev: state.fontsRev};
  }
  window.pywebview = {api: {
    get_initial: function () { return Promise.resolve({settings: settings, ffmpeg: true,
      default_dir: settings.dest, transcoders: state.transcoders, fonts: FONTS,
      settings_open: state.settingsOpen}); },
    poll: function () { return Promise.resolve(Object.assign({
      logs: state.logs, log_cursor: state.logs.length,
      bulk: state.bulk, bulk_failed: state.bulkFailed,
      bulk_statuses: state.bulkStatuses,
      // как настоящий poll: список кодировщиков приходит тем же ответом,
      // что и в приложении
      transcoders: state.transcoders,
      ffmpeg: state.ffmpeg,
      fonts_dl: {downloading: false, pct: 0, error: null}}, uiState(), state.dlState)); },
    synf_settings_state: function (open) { state.settingsOpen = !!open; return ok(); },
    set_dest: function (path) { state.dest = path; return ok(); },
    set_font: function (key, value) { settings[key] = value;
      state.saved.push([key, value]); return ok({css: state.css}); },
    reload_fonts: function () { return ok({fonts: FONTS, css: state.css}); },
    font_face_css: function () { return ok(state.css); },
    download_fonts: function () { state.dl = "started"; return ok("started"); },
    download_themes: function () { return ok({added: ["technology_day"], skipped: [], failed: []}); },
    apply_theme_css: function () { return ok(); },
    set_theme: function (id) { settings.theme = id; state.saved.push(["theme", id]); return ok("ok"); },
    switch_theme: function () { return ok(); },
    // как настоящий reload_themes: отдаём перечитанный список тем
    reload_themes: function () { return ok(Object.assign({}, THEMES)); },
    set_language: function (lang) { settings.language = lang; return ok(); },
    save_setting: function (key, value) { state.saved.push([key, value]);
      // как в приложении: значение сохраняется, и следующий poll() покажет
      // его (иначе fillSettings() на поллу откатил бы переключатель назад)
      settings[key] = value; return ok(); },
    start_download: function (cfg) {
      state.downloadStarts++;
      state.lastDownload = cfg;
      return ok({});
    },
    start_ffmpeg_download: function () { state.ffmpegStarts++; return ok({}); },
    // как настоящий start_bulk: парсинг теми же правилами, busy и статус [i/N]
    start_bulk: function (cfg) {
      state.bulkStarts++;
      // правила - та же parseBulk из app.js, а не третья копия
      var lines = parseBulk((cfg && cfg.urls) || "");
      if (!lines.length) return Promise.resolve({error: "empty"});
      state.saved.push(["bulk", lines]);
      state.dlState = {busy: true, status: "[1/" + lines.length + "] " + lines[0],
                       result: null, progress: {mode: "indeterminate", value: 0}};
      // первая строка уже «качается», остальные ждут (как в воркере)
      state.bulk = {total: lines.length, index: 1,
                    statuses: ["l"].concat(new Array(lines.length - 1).fill("p"))};
      state.bulkFailed = [];
      state.bulkStatuses = [];
      return ok({});
    },
    stop_download: function () { return ok(); },
    browse_folder: function () { return ok("C:\\\\Downloads"); },
    test_ftp: function () { return ok({error: "test"}); },
    open_fonts_folder: function () { return ok(); },
    open_themes_folder: function () { return ok(); },
    // Diaspas: кнопка карточки настроек открывает страницу проекта в браузере.
    // Счётчик в state - зонд проверяет, что клик реально дошёл до API.
    open_diaspas_page: function () { state.diaspasOpened++; return ok(); }
  }};
  window.__probe = state;
  // Этап5 (события + heartbeat): запись сценария в стаб - это «событие»
  // настоящего Api._ping, поэтому будим страницу сразу, а не ждём heartbeat
  // (иначе зонд после каждой установки ждал бы секунду вместо мгновения).
  // Пингуют и ответы API (кроме poll/get_initial - иначе петля пробуждений:
  // tick сам зовёт poll). Поля, которые тест читает напрямую (saved/dest),
  // пинг не требуют.
  ["dlState", "bulk", "bulkFailed", "bulkStatuses", "logs"].forEach(function (k) {
    var v = state[k];
    Object.defineProperty(state, k, {
      get: function () { return v; },
      set: function (nv) { v = nv; if (window.__synfPing) window.__synfPing(); },
      enumerable: true, configurable: true
    });
  });
  Object.keys(window.pywebview.api).forEach(function (name) {
    if (name === "poll" || name === "get_initial") return;
    var orig = window.pywebview.api[name];
    window.pywebview.api[name] = function () {
      var r = orig.apply(this, arguments);
      if (window.__synfPing) window.__synfPing();
      return r;
    };
  });
})();
</script>
"""


# Состояние для скриншотов (флаг --state): страница сама доводит себя до
# вида, который снимает headless Edge (msedge --screenshot --window-size).
# Скрипт кладётся в самый конец страницы - после стаба и всех скриптов
# приложения, поэтому можно пользоваться их публичными API (кнопки,
# switchTab, __synfPing, __probe). Без --state не вставляется вовсе -
# зонды работают как прежде.
DEMO = """<script>
(function () {
  var state = "__STATE__";
  function click(id) { var el = document.getElementById(id); if (el) el.click(); }
  if (state === "main" || !state) {
    var u = document.getElementById("url-video");
    if (u) u.value = "https://www.youtube.com/watch?v=dQw4w9WgXcQ";
    return;
  }
  if (state === "bulk") {
    switchTab("batch");
    var box = document.getElementById("url-batch");
    box.value = ["https://youtu.be/first", "https://youtu.be/second",
                 "https://youtu.be/third", "https://youtu.be/fourth"].join("\\n");
    box.dispatchEvent(new Event("input"));
    click("download");
    // итоговая роспись строк: скачано, скачано, прервано отменой, в очереди
    setTimeout(function () {
      window.__probe.bulk = {total: 4, index: 4,
                             statuses: ["o", "o", "c", "p"]};
      if (window.__synfPing) window.__synfPing();
    }, 500);
    return;
  }
  // состояния с открытой карточкой настроек (сама карточка - флаг --state,
  // выше: для этих состояний settings_open выставляется автоматически)
  click("settings-btn");
  setTimeout(function () {
    var nav = {downloader: "nav-dl", ftp: "nav-ftp"}[state];
    if (nav) click(nav);
    if (state === "ftp") {
      setTimeout(function () {
        var host = document.getElementById("ftp-host");
        if (host) {
          host.value = "ftp.example.com";
          host.dispatchEvent(new Event("change", {bubbles: true}));
        }
        var dir = document.getElementById("ftp-dir");
        if (dir) {
          dir.value = "media/{playlist}";
          dir.dispatchEvent(new Event("change", {bubbles: true}));
        }
        var act = document.getElementById("ftp-active");
        if (act && !act.checked) act.click();
      }, 400);
    }
  }, 300);
})();
</script>
"""


def inject_demo(page: str, state: str) -> str:
    """Скрипт состояния - в самый конец страницы, после всех скриптов."""
    block = DEMO.replace("__STATE__", state)
    if "</body>" in page:
        return page.replace("</body>", block + "\n</body>", 1)
    return page + block


def build_page_with_stub(theme: str = "scarred_mind", lang: str = "ru",
                         settings_open: bool = False) -> str:
    """Страница приложения со стабом API; settings_open - сразу открытая карточка."""
    # приложение грузит языковые файлы до сборки страницы: без этого в I18N нет
    # thisLang, список языков в настройках пуст и мы меряем не то, что видит юзер.
    # Сами значения берём встроенные: файлы в %LOCALAPPDATA% могли достаться от
    # прежней версии и содержать старые подписи, а проверка должна смотреть на
    # текст из поставки.
    i18n.load_languages()
    i18n.use_builtin_languages()
    out = build_page(theme)
    marker = "<script>"
    idx = out.find(marker)
    if idx < 0:
        raise SystemExit("не найден <script> для вставки стаба")
    stub = STUB % {"lang": json.dumps(lang),
                   "settings_open": "true" if settings_open else "false"}
    stub = stub.replace("__SETTINGS__", stub_settings(lang, theme))
    return out[:idx] + stub + out[idx:]


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if a]
    theme, lang, state = "scarred_mind", "ru", ""
    settings_open = False
    out: Path | None = None
    i = 0
    while i < len(args):
        if args[i] == "--theme":
            theme = args[i + 1] if i + 1 < len(args) else theme
            i += 2
        elif args[i] == "--lang":
            lang = args[i + 1] if i + 1 < len(args) else lang
            i += 2
        elif args[i] == "--state":
            state = args[i + 1] if i + 1 < len(args) else state
            i += 2
        elif args[i] == "--settings":
            settings_open = True
            i += 1
        elif args[i] == "--page":
            raise SystemExit("страница одна: карточка настроек открывается флагом --settings")
        else:
            out = Path(args[i])
            i += 1
    known = ("", "main", "bulk", "downloader", "ftp")
    if state not in known:
        raise SystemExit(f"неизвестное состояние {state!r}, допустимы: {', '.join(known[1:])}")
    if state and state not in ("main", "bulk"):
        settings_open = True   # состояния с карточкой начинаются с её открытия
    out = out or PROBE_DIR / "page.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    page = build_page_with_stub(theme=theme, lang=lang, settings_open=settings_open)
    if state:
        page = inject_demo(page, state)
    out.write_text(page, encoding="utf-8")
    print(f"{out} (карточка настроек={'открыта' if settings_open else 'закрыта'}, "
          f"тема={theme}, язык={lang}, состояние={state or '-'})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
