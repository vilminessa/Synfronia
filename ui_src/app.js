  /* Главное окно (ui_src/app.js). Загрузка, прогресс и журнал; настройки -
     карточка-оверлей (ui_src/settings.js) поверх этого же окна, поэтому
     здесь же живёт её открытие, фокус-ловушка и inert для остальной страницы.
     Общие переводы, палитра темы и шрифты - в ui_src/common.js. */
  var since = 0;
  var LOG_LINES = 2000; // сколько строк лога держим в textarea
  var LOG_CHARS = 120000; // порог (~2000 строк) для обрезки без split на каждом poll
  var pollTimer = 0;
  // Гибрид событий и heartbeat (этап 5): опрос стал редким (раз в секунду
  // полный снапшот - страховка от всего, что не успело прийти событием),
  // а события Python будят страницу немедленно через __synfPing (push-
  // канал: очередь evaluate_js + один диспетчер в gui.py).
  var HEARTBEAT = 1000;
  var tickInFlight = false;   // poll в полёте: новый тик не наслаиваем
  var pingPending = false;    // пришёл пинг во время тика - опросим сразу после
  var busy = false;
  var activeTab = "video";
  var clicks = 0;
  var uiRev = -1;    // счётчик смен языка/темы/шрифтов в настройках
  var settingsOpen = false;  // открыта ли карточка настроек
  var ffmpegOverlay = document.getElementById("ffmpeg-overlay");
  var ffmpegDlBtn = document.getElementById("ffmpeg-dl");
  var ffmpegRain = document.getElementById("ffmpeg-rain");
  var ffmpegRing = document.getElementById("ffmpeg-ring");
  var ffmpegPercent = document.getElementById("ffmpeg-percent");
  var ffmpegStatus = document.getElementById("ffmpeg-status");
  var ffmpegRetry = document.getElementById("ffmpeg-retry");
  var ffmpegFetching = false;
  var RING_CIRC = 2 * Math.PI * 52;

  /* ---- кнопка-гиперпространство (mephysto/poKNxoY) ---- */
  var hyperspace = (function hyperspaceButton() {
    var canvas = ffmpegDlBtn.querySelector("canvas");
    var ctx = canvas.getContext("2d");
    var PARTICLES = [];
    var isGoing = false;
    var rafId = 0;
    var W = 0, H = 0, XO = 0, YO = 0;
    var MAX_Z = 2, MAX_R = 2, Z_SPD = 2;

    function Particle() {
      this.x = Math.random() * W;
      this.y = Math.random() * H;
      this.z = Math.random() * MAX_Z;
      this.vel = 0.01 * Z_SPD;
    }
    Particle.prototype.update = function() { this.z -= this.vel; };
    Particle.prototype.render = function() {
      var z = Math.max(this.z, 0.0001);
      var px = (this.x - XO) / z * 6 + XO;
      var py = (this.y - YO) / z * 6 + YO;
      var r = ((MAX_Z - this.z) / MAX_Z) * MAX_R;
      if (px < 0 || px > W || py < 0 || py > H) this.z = MAX_Z;
      this.update();
      ctx.beginPath();
      ctx.arc(px, py, Math.max(r, 0.4), 0, Math.PI * 2);
      ctx.fillStyle = "rgba(255,255,255,0.55)";
      ctx.strokeStyle = "rgba(255,255,255,0.55)";
      ctx.fill();
      ctx.stroke();
    };

    function size() {
      canvas.width = W = ffmpegDlBtn.offsetWidth;
      canvas.height = H = ffmpegDlBtn.offsetHeight;
      XO = W / 2; YO = H / 2;
      if (W < 10 || H < 10) { canvas.width = W = 640; canvas.height = H = 148; XO = W / 2; YO = H / 2; }
    }

    // requestAnimationFrame крутится только пока анимация идёт: в простое
    // это пустой 60 fps впустую (батарея/CPU), поэтому кадр сам себя
    // останавливает, а play()/resume() снова его запускают.
    function frame() {
      ctx.fillStyle = "rgba(0,0,0,0.28)";
      ctx.fillRect(0, 0, W, H);
      for (var i = 0; i < PARTICLES.length; i++) PARTICLES[i].render();
      rafId = isGoing ? requestAnimationFrame(frame) : 0;
    }

    function play() {
      isGoing = true;
      if (!rafId) rafId = requestAnimationFrame(frame);
    }

    function stop() {
      isGoing = false;
      if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
      ctx.clearRect(0, 0, W, H);
    }

    function pause() { if (rafId) { cancelAnimationFrame(rafId); rafId = 0; } }
    function resume() { if (isGoing) play(); }

    function init() {
      size();
      PARTICLES = [];
      var num = 60;
      for (var i = 0; i < num; i++) PARTICLES.push(new Particle());
      window.addEventListener("resize", function() { size(); if (isGoing) play(); });
    }
    ffmpegDlBtn.addEventListener("click", function() {
      if (ffmpegFetching) return;
      ffmpegFetching = true;
      play();
      ffmpegDlBtn.classList.add("active");
      ffmpegDlBtn.querySelector("span").style.display = "block";
      setFfmpegProgress(0);
      showFfmpegProgress();
      doFfmpegDownload();
    });
    setTimeout(init, 50);
    return { play: play, stop: stop, pause: pause, resume: resume };
  })();

  /* ---- дождь (по мотивам codepen jh3y/WyNdMG) ---- */
  (function buildRain() {
    var frag = document.createDocumentFragment();
    var drops = 90;
    for (var i = 0; i < drops; i++) {
      var d = document.createElement("i");
      d.style.setProperty("--x", (Math.random() * 100).toFixed(2) + "vw");
      d.style.setProperty("--len", (9 + Math.random() * 16).toFixed(2) + "vh");
      d.style.setProperty("--dur", (0.6 + Math.random() * 1.4).toFixed(2) + "s");
      d.style.setProperty("--delay", (Math.random() * 2.5).toFixed(2) + "s");
      d.style.setProperty("--op", (0.25 + Math.random() * 0.6).toFixed(2));
      frag.appendChild(d);
    }
    ffmpegRain.appendChild(frag);
  })();

  function setFfmpegProgress(pct) {
    var v = Math.max(0, Math.min(100, pct || 0));
    ffmpegRing.classList.remove("ffmpeg-extracting");
    ffmpegRing.querySelector(".ring-fg").style.strokeDashoffset = (RING_CIRC * (1 - v / 100)).toFixed(1);
    ffmpegPercent.textContent = String(Math.round(v)) + "%";
  }
  function setFfmpegExtracting() {
    ffmpegRing.classList.add("ffmpeg-extracting");
    ffmpegPercent.textContent = "…";
  }
  function showFfmpegProgress() {
    ffmpegDlBtn.classList.add("ffmpeg-hidden");
    document.getElementById("ffmpeg-progress").classList.remove("ffmpeg-hidden");
  }
  function updateFfmpegStatus(text) {
    ffmpegStatus.classList.remove("ffmpeg-hidden");
    ffmpegStatus.textContent = text;
  }

  async function doFfmpegDownload() {
    try {
      await pywebview.api.start_ffmpeg_download();
    } catch (e) {}
  }

  function applyI18n() {
    translateStatic();
    renderClicker();
    updateDownloadTitle();
    updateBulkCount();
    // Карточка настроек в этом же окне: её списки и подписи тоже переводим
    if (typeof applySettingsI18n === "function") applySettingsI18n();
    if (!busy) document.getElementById("status").textContent = t("status.ready");
  }

  function renderClicker() {
    var btn = document.getElementById("clicker");
    btn.textContent = clicks === 0 ? t("clicker.hint") : clicks;
  }
  function clickerMessages() {
    var d = I18N[curLang] || I18N.ru || {};
    var arr = d["clicker.messages"];
    if (!Array.isArray(arr) && I18N.ru) arr = I18N.ru["clicker.messages"];
    return Array.isArray(arr) ? arr : [];
  }
  function flashClickerMsg() {
    var arr = clickerMessages();
    if (!arr.length) return;
    var el = document.getElementById("clicker-msg");
    el.textContent = arr[Math.floor(Math.random() * arr.length)];
    el.classList.add("show");
    setTimeout(function() { el.classList.remove("show"); }, 1400);
  }

  /* ---- кнопка «Скачать»: прогресс внутри кнопки и SVG-результат ----
     Состояния: idle -> busy (determinate/indeterminate) -> ok|err|cancel -> idle.
     Итог держим 2 секунды, потом возвращаем «Скачать». Размеры задаёт .dl-label
     (она в потоке), проценты и иконка накладываются поверх.
     Процент - рекорд за текущую загрузку: yt-dlp считает его от размера
     ТЕКУЩЕГО файла, так что в плейлисте значение возвращалось к началу, а на
     постобработке и вовсе пропадало. dlBest не даёт заливке откатиться, а в
     неопределённом режиме мы не меняем ни заливку, ни число - только гоним
     блик, поэтому кнопка не мигает. */
  var DL_STATES = ["idle", "busy", "ok", "err", "warn", "fail", "cancel"];
  var DL_ICON = {
    ok: '<svg viewBox="0 0 24 24"><path d="M7 10v12"/><path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z"/></svg>',
    err: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7.5v5.5"/><path d="M12 16.2h.01"/></svg>',
    // полный провал: голый крест без круга - заметно отличается от «!» и
    // крупнее, потому что анимация dl-bulge выталкивает его за края кнопки
    fail: '<svg viewBox="0 0 24 24"><path d="M6 6l12 12"/><path d="M18 6 6 18"/></svg>',
    cancel: '<svg viewBox="0 0 24 24"><path d="M8 3h8l5 5v8l-5 5H8l-5-5V8z"/><path d="M8.5 12h7"/></svg>'
  };
  DL_ICON.warn = DL_ICON.err;   // тот же «!», но подпись btn.warn
  var DL_TITLE = {idle: "btn.download", busy: "btn.downloading", ok: "btn.done",
                  err: "btn.partial", warn: "btn.warn", fail: "btn.failed",
                  cancel: "btn.cancelled"};
  var DL_RESULT = {ok: "ok", error: "err", warn: "warn", failed: "fail", cancelled: "cancel"};
  // Итоговые анимации иконок (этап 2 дорожной карты): Motion вместо CSS
  // @keyframes - спринг/кейфреймы идут через браузерный движок анимаций, а
  // style-recalc от CSS-кадров остаётся прошлым (см. чек производительности).
  // КЛАССЫ состояний не трогаем - на них завязаны стили и проверки зонда;
  // база .dl-icon остаётся фолбэком, когда Motion недоступен или выключены
  // анимации (тогда transition доводит иконку до состояния класса).
  var DL_RESULT_ANIMS = {
    // как прежние dl-pop: выпрыгивание с поворотом, пружина даёт тот же
    // перелёт (~14% за масштом), что и keyframes 60% у старого CSS
    ok:     {frames: {opacity: [0, 1], transform: ["scale(.3) rotate(-16deg)", "scale(1) rotate(0)"]},
             opts: {type: "spring", stiffness: 420, damping: 16}},
    cancel: {frames: {opacity: [0, 1], transform: ["scale(.3) rotate(-16deg)", "scale(1) rotate(0)"]},
             opts: {type: "spring", stiffness: 420, damping: 16}},
    // как прежний dl-shake: рывки по горизонтали с проявлением
    err:    {frames: {opacity: [0, 1], x: [-4, 4, -3, 2, 0]},
             opts: {duration: 0.42, ease: "easeOut"}},
    warn:   {frames: {opacity: [0, 1], x: [-4, 4, -3, 2, 0]},
             opts: {duration: 0.42, ease: "easeOut"}},
    // как прежний dl-bulge: выпячивание за края кнопки (overflow: visible у
    // .dl-fail это помнит), пружина с явным перелётом
    fail:   {frames: {opacity: [0, 1], transform: ["scale(.2) rotate(-28deg)", "scale(1) rotate(0)"]},
             opts: {type: "spring", stiffness: 340, damping: 11}}
  };
  var DL_RESET_MS = 2000;
  var dlState = "idle";
  var dlBest = 0;         // рекорд процента за загрузку
  var dlIndeterminate = false;
  var dlShown = null;     // какой result уже показан, чтобы не мигать после сброса
  var dlTimer = 0;

  function updateDownloadTitle() {
    var btn = document.getElementById("download");
    var key = DL_TITLE[dlState] || "btn.download";
    btn.setAttribute("aria-label", t(key));
  }
  function setDownloadState(state, pct, indeterminate) {
    if (DL_STATES.indexOf(state) === -1) state = "idle";
    var btn = document.getElementById("download");
    if (state !== dlState) {
      if (state === "busy") dlBest = 0;          // новая загрузка - новый рекорд
      clearTimeout(dlTimer);
      dlTimer = 0;
      DL_STATES.forEach(function(s) { btn.classList.remove("dl-" + s); });
      btn.classList.add("dl-" + state);
      var iconEl = btn.querySelector(".dl-icon");
      iconEl.innerHTML = DL_ICON[state] || "";
      // итоговое состояние входит со спрингом Motion (см. DL_RESULT_ANIMS);
      // вызывается ровно здесь - один раз на смену состояния, внутри
      // if (state !== dlState)
      var anim = DL_RESULT_ANIMS[state];
      if (anim) {
        motionAnimate(iconEl, anim.frames, anim.opts);
        // отметка для чека зонда: анимация итога управляется Motion, а не
        // CSS (CSS-@keyframes удалены). Дата - момент вызова, чек сверяет,
        // что она попала в окно между DL_SET и чтением
        btn._dlMotionAt = Date.now();
      }
      dlState = state;
      if (state === "ok" || state === "err" || state === "warn" ||
          state === "fail" || state === "cancel") {
        dlTimer = setTimeout(function() {
          dlTimer = 0;
          setDownloadState("idle", 0, false);
        }, DL_RESET_MS);
      }
    }
    // рекорд только растёт; в неопределённом режиме значение не трогаем
    if (state === "busy" && !indeterminate) dlBest = Math.max(dlBest, Math.min(100, pct || 0));
    dlIndeterminate = !!indeterminate;
    btn.classList.toggle("dl-indeterminate", state === "busy" && dlIndeterminate);
    // многоточие - только пока процент ещё ни разу не пришёл
    var text = state !== "busy" ? "" : (dlBest > 0 ? Math.round(dlBest) + "%" : "…");
    var pctNode = btn.querySelector(".dl-pct");
    if (pctNode.textContent !== text) pctNode.textContent = text;
    btn.style.setProperty("--dl-pct", state !== "busy" || dlBest <= 0 ? "0%" : dlBest + "%");
    updateDownloadTitle();
  }
  function setDownloadResult(result) {
    var state = DL_RESULT[result];
    if (!state || result === dlShown) return;
    dlShown = result;
    setDownloadState(state, 0, false);
  }

  function setBusy(b) {
    if (b === busy) return;
    busy = b;
    document.getElementById("download").disabled = b;
    document.getElementById("stop").disabled = !b;
    ["tab-video", "tab-playlist", "tab-batch", "url-video", "url-playlist",
     "url-batch", "batch-clear", "settings-btn", "group"]
      .forEach(function(id) {
        var n = document.getElementById(id);
        if (n) n.disabled = b;   // у тем со своим entry слота batch может не быть
      });
  }

  // Правила массовой вкладки - зеркало _parse_bulk в gui.py: одна ссылка на
  // строку, trim, "#" - комментарий, только http(s), дедуп по порядку ввода.
  // Фронтенд считает счётчик, Python - источник истины для старта.
  function parseBulk(text) {
    var seen = Object.create(null);
    var out = [];
    String(text || "").split("\n").forEach(function(line) {
      var s = line.trim();
      if (!s || s.charAt(0) === "#") return;
      if (!/^https?:\/\//i.test(s)) return;
      if (seen[s]) return;
      seen[s] = 1;
      out.push(s);
    });
    return out;
  }
  function updateBulkCount() {
    var box = document.getElementById("batch-count");
    if (!box) return;
    box.textContent = t("bulk.count").replace("{n}", String(
      parseBulk((document.getElementById("url-batch") || {}).value).length));
  }

  // Разбивка вставки: каждая http(s)-ссылка - на свою строку. Разрез идёт
  // только перед следующим «http://» - запятые и пробелы ВНУТРИ url не
  // трогаются (?a=1,2 цел), хвостовая пунктуация отрезается; если ссылок
  // нет - текст вставляется как есть.
  function normalizeBulkPaste(text) {
    var links = [];
    String(text || "").split(/\r?\n/).forEach(function(line) {
      line.split(/(?=https?:\/\/)/).forEach(function(part) {
        // хвостовая пунктуация: и «(» - markdown-вставка [текст](url) режется
        // на «url](» + «url)», иначе первый фрагмент уходил бы с «](»
        var s = part.trim().replace(/[.,;)(\]]+$/, "");
        if (/^https?:\/\//i.test(s)) links.push(s);
      });
    });
    return links.length ? links.join("\n") : String(text || "");
  }

  // Режим просмотра: пока идёт массовая, вместо textarea - список строк
  // с построчной подсветкой (классы ставит renderBulkStatuses из poll).
  function showBulkView(list) {
    var view = document.getElementById("bulk-view");
    var box = document.getElementById("url-batch");
    if (!view || !box) return;
    var back = document.getElementById("bulk-back");
    if (back) back.hidden = true;   // новый запуск: итога ещё нет
    view.textContent = "";
    list.forEach(function(url) {
      // x-motion: Alpine проявляет строку при появлении узла в DOM (JSON -
      // кейфреймы Motion). Атрибут ставит императивный код - директива
      // инициализируется Alpine-observer'ом при добавлении (проверяется зондом)
      var row = document.createElement("div");
      row.className = "bulk-item";
      row.setAttribute("x-motion", '{"opacity":[0,1],"x":[-8,0]}');
      // SVG-значок состояния вместо эмодзи: спиннер дуги (качается),
      // галочка, крест и черта (прервана отменой) рисуются штрихом; нужную
      // группу включает класс строки (is-load / is-ok / is-fail / is-cancel),
      // цвета - из палитры темы
      row.innerHTML =
        '<svg class="bulk-ico" viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
        '<g class="ico-load"><path class="spin-arc" d="M12 3a9 9 0 0 1 9 9"/></g>' +
        '<path class="ico-ok" d="M5 12.5l4.5 4.5L19 7.5"/>' +
        '<path class="ico-fail" d="M6 6L18 18M18 6L6 18"/>' +
        '<path class="ico-cancel" d="M6 12h12"/>' +
        "</svg>";
      row.appendChild(document.createTextNode(url));
      view.appendChild(row);
    });
    view.hidden = false;
    view.setAttribute("aria-hidden", "false");
    box.hidden = true;
  }
  function hideBulkView() {
    var view = document.getElementById("bulk-view");
    var box = document.getElementById("url-batch");
    if (!view || !box) return;
    view.hidden = true;
    view.setAttribute("aria-hidden", "true");
    view.textContent = "";
    box.hidden = false;
    var back = document.getElementById("bulk-back");
    if (back) back.hidden = true;
  }
  function renderBulkStatuses(statuses) {
    var rows = document.getElementById("bulk-view").children;
    for (var i = 0; i < rows.length && i < statuses.length; i++) {
      var s = statuses[i];
      rows[i].className = "bulk-item"
        + (s === "l" ? " is-load" : s === "o" ? " is-ok"
           : s === "f" ? " is-fail" : s === "c" ? " is-cancel" : "");
    }
  }
  // итог массовой: кнопка «Оставить неудавшиеся» показывается один раз на
  // переходе busy->false (bulkFailedOffered гасит повторные показы)
  var bulkWasBusy = false;
  var bulkFailedFresh = [];
  var bulkFailedOffered = false;

  function switchTab(name) {
    activeTab = name;
    document.getElementById("tab-video").classList.toggle("active", name === "video");
    document.getElementById("tab-playlist").classList.toggle("active", name === "playlist");
    document.getElementById("tab-batch").classList.toggle("active", name === "batch");
    document.getElementById("panel-video").hidden = name !== "video";
    document.getElementById("panel-playlist").hidden = name !== "playlist";
    document.getElementById("panel-batch").hidden = name !== "batch";
    if (!busy) {
      var focusId = name === "video" ? "url-video"
                  : name === "batch" ? "url-batch" : "url-playlist";
      document.getElementById(focusId).focus();
    }
  }

  /* ---- оверлей настроек ---------------------------------------------------
     Настройки - карточка поверх главного окна, а не второе окно. Настоящей
     модальности у WebView2 нет: alt-tab и горячие клавиши ОС переключают
     окна, поэтому под карточкой всё равно приглушаем, а остальную страницу
     делаем inert - иначе Tab и Enter уходят в поля под оверлеем. */
  var overlay = document.getElementById("settings-overlay");
  var settingsCard = overlay && overlay.querySelector(".settings-card");
  var settingsOpener = null;   // на что вернуть фокус при закрытии
  var FOCUSABLE = 'input, select, textarea, button, a[href], [tabindex]:not([tabindex="-1"])';

  function setSettingsOpen(value) {
    if (!overlay) return;
    var want = !!value;
    if (want === settingsOpen) {
      if (want) { overlay.inert = false; focusSettings(); }
      return;
    }
    settingsOpen = want;
    overlay.hidden = !want;
    if (want) {
      hideTip();
      overlay.inert = false;
      settingsOpener = (document.activeElement && document.activeElement !== document.body)
        ? document.activeElement : null;
      focusSettings();
      // карточка открылась: если пользователь остался на вкладке «Обход»,
      // плашке нужно свежее состояние, а маршруту - свежая проба
      if (window.synfSettingsShown) window.synfSettingsShown();
    } else {
      // ловушка фокуса: пока карточка открыта, Tab не должен уходить на вкладки
      // и поля главного окна - они inert и всё равно не получают фокус.
      hideTip();
      if (settingsOpener && settingsOpener.focus) settingsOpener.focus();
      settingsOpener = null;
    }
    // остальная страница неактивна. На старых WebView2 без inert гасим те же
    // элементы через disabled (но карточку оставляем живой).
    [].slice.call(document.body.children).forEach(function(node) {
      if (node === overlay) return;
      if ("inert" in HTMLElement.prototype) {
        node.inert = want;
      } else {
        [].slice.call(node.querySelectorAll("input, select, textarea, button, a[href]"))
          .forEach(function(el) { el.disabled = want; });
      }
    });
    syncSettingsState();
  }
  function focusSettings() {
    var first = settingsCard && settingsCard.querySelector(FOCUSABLE);
    if (first) first.focus();
  }
  function openSettings() {
    if (overlay && overlay.hidden) setSettingsOpen(true);
    else focusSettings();
  }
  // Крестик и клик по затемнённому фону закрывают карточку, как в обычном
  // диалоге; клик по самой карточке - нет.
  if (overlay) {
    overlay.addEventListener("click", function(ev) {
      if (ev.target === overlay || ev.target.id === "settings-close") setSettingsOpen(false);
    });
    // Пока карточка открыта, клавиши не должны доходить до главного окна.
    overlay.addEventListener("keydown", function(ev) {
      if (ev.key === "Escape") { setSettingsOpen(false); ev.preventDefault(); return; }
      if (ev.key !== "Tab") return;
      var list = [].slice.call(settingsCard.querySelectorAll(FOCUSABLE))
        .filter(function(el) { return !el.disabled && el.offsetParent !== null; });
      if (!list.length) return;
      var first = list[0];
      var last = list[list.length - 1];
      if (ev.shiftKey && document.activeElement === first) { last.focus(); ev.preventDefault(); }
      else if (!ev.shiftKey && document.activeElement === last) { first.focus(); ev.preventDefault(); }
    });
  }
  // Python узнаёт об открытии из одного вызова: состояние нужно только для
  // счётчика событий и для восстановления оверлея после перерисовки страницы.
  function syncSettingsState() {
    if (typeof pywebview === "undefined") return;
    try { pywebview.api.synf_settings_state(settingsOpen); } catch (e) {}
  }

  function scheduleTick(delay) {
    if (pollTimer) clearTimeout(pollTimer);
    pollTimer = document.hidden ? 0 : setTimeout(tick, delay);
  }

  // Push-канал Python (gui.py шлёт из одного диспетчерского потока):
  // событие будит опрос немедленно; если тик уже в полёте - запоминаем и
  // опросим сразу после него. Пинг не несёт данных - данные всегда тянет
  // сам tick из poll(), так один путь разбора состояния и один курсор лога.
  window.__synfPing = function() {
    if (tickInFlight) { pingPending = true; return; }
    scheduleTick(0);
  };

  async function tick() {
    pollTimer = 0;
    tickInFlight = true;
    if (typeof pywebview === "undefined") { tickInFlight = false; scheduleTick(300); return; }
    try {
      var st = await pywebview.api.poll(since);
      if (typeof st.log_cursor === "number") since = st.log_cursor;
      // ход проверки стратегий в карточке настроек (кнопка «Проверить все»):
      // карточка - часть этой же страницы, поэтому полоску двигает тот же опрос
      if (window.__synfDpiProgress) window.__synfDpiProgress(st.dpi_progress);
      if (st.logs && st.logs.length) {
        var box = document.getElementById("log");
        box.value += st.logs.join("\n") + "\n";
        if (box.value.length > LOG_CHARS) {
          var all = box.value.split("\n");
          box.value = all.slice(all.length - LOG_LINES).join("\n");
        }
        box.scrollTop = box.scrollHeight;
      }
      setBusy(st.busy);
      // массовая: построчная подсветка статусов, по итогу - возврат к
      // textarea и предложение оставить неудавшиеся ссылки
      if (st.bulk && st.bulk.statuses &&
          !document.getElementById("bulk-view").hidden) {
        renderBulkStatuses(st.bulk.statuses);
      }
      if (bulkWasBusy && !st.busy) {
        bulkFailedFresh = st.bulk_failed || [];
        var viewDone = document.getElementById("bulk-view");
        var wasBulk = viewDone && !viewDone.hidden;
        if (wasBulk) {
          // итог массовой остаётся на экране: воркер уже снёс st.bulk,
          // но поле bulk_statuses в том же тике несёт финальные o/f/p -
          // строки остаются с отметками, пока пользователь не вернётся
          // к списку (кнопка «К списку ссылок»)
          if (st.bulk_statuses && st.bulk_statuses.length) {
            renderBulkStatuses(st.bulk_statuses);
          }
          var backBtn = document.getElementById("bulk-back");
          if (backBtn) backBtn.hidden = false;
        } else {
          // одиночная загрузка: списком не управляли, менять нечего
          hideBulkView();
        }
        var fbtn = document.getElementById("bulk-failed");
        if (fbtn) fbtn.hidden = !(bulkFailedFresh.length && !bulkFailedOffered);
        bulkFailedOffered = bulkFailedOffered || !!bulkFailedFresh.length;
      }
      bulkWasBusy = st.busy;
      var p = st.progress || {};
      var bar = document.getElementById("pb");
      if (p.mode === "indeterminate") { bar.classList.add("indeterminate"); bar.style.width = "30%"; }
      else { bar.classList.remove("indeterminate"); bar.style.width = (p.value || 0) + "%"; }
      if (st.busy) {
        dlShown = null;
        setDownloadState("busy", p.mode === "indeterminate" ? 0 : (p.value || 0), p.mode === "indeterminate");
      } else {
        setDownloadResult(st.result);
      }
      document.getElementById("status").textContent = st.status || "";
      if (ffmpegFetching && st.ffmpeg) {
        var fm = st.ffmpeg;
        if (fm.downloading || fm.extracting) {
          showFfmpegProgress();
          if (fm.extracting) {
            setFfmpegExtracting();
            updateFfmpegStatus(t("ffmpeg.extracting"));
          } else {
            setFfmpegProgress(fm.pct || 0);
            updateFfmpegStatus(t("ffmpeg.downloading").replace("{pct}", String(Math.round(fm.pct || 0))));
          }
        } else if (fm.ok) {
          showFfmpegProgress();
          setFfmpegProgress(100);
          updateFfmpegStatus(t("ffmpeg.ready"));
          setTimeout(function() {
            hyperspace.stop();
            ffmpegOverlay.classList.add("ffmpeg-hidden");
            document.getElementById("warn").style.display = "none";
            document.getElementById("status").textContent = t("status.ready");
            ffmpegFetching = false;
          }, 500);
        } else if (fm.error) {
          showFfmpegProgress();
          hyperspace.stop();
          document.getElementById("ffmpeg-progress").classList.add("ffmpeg-hidden");
          ffmpegDlBtn.classList.remove("ffmpeg-hidden", "active");
          updateFfmpegStatus(fm.error);
          ffmpegRetry.style.display = "inline-block";
          ffmpegFetching = false;
        }
      }
      // Язык, тема или шрифты сменились в настройках: главное окно догоняет
      // их по тому же счётчику ui_rev, без перезагрузки страницы.
      if (typeof st.ui_rev === "number" && st.ui_rev !== uiRev) {
        uiRev = st.ui_rev;
        if (st.lang && st.lang !== curLang) {
          curLang = st.lang;
          applyI18n();
        }
        if (st.theme) applyTheme(st.theme);
        loadFontFaces(fontFacesForTheme());
      }
      // настройки рендеринга (анимации, размытие) применяются без перезагрузки
      applyRenderPrefs(st.settings);
      // этап 1 дорожной карты: одно присваивание в store Alpine (читают только
      // новые узлы, существующие императивные не трогаются). До старта Alpine
      // store ещё нет - такие тики пропускаются, следующий тик (по пингу
      // события или heartbeat) уже заполнит состояние.
      if (window.Alpine && window.Alpine.store) {
        var synfStore = Alpine.store("synf");
        if (synfStore) {
          Object.assign(synfStore, {
            busy: !!st.busy,
            progress: st.progress || null,
            result: st.result || null,
            status: st.status || "",
            bulk: st.bulk || null,
            bulk_statuses: st.bulk_statuses || [],
            bulk_failed: st.bulk_failed || [],
            ui_rev: typeof st.ui_rev === "number" ? st.ui_rev : -1,
            lang: st.lang || "ru",
            theme: st.theme || ""
          });
        }
      }
      if (typeof synfSettingsState === "function") synfSettingsState(st);
    } catch (e) {}
    tickInFlight = false;
    // heartbeat: полный снапшот раз в секунду; событие Python будит раньше
    if (pingPending) { pingPending = false; scheduleTick(0); }
    else scheduleTick(HEARTBEAT);
  }

  function init() {
    if (window.__initDone) return;
    window.__initDone = true;
    initTooltips();
    pywebview.api.get_initial().then(function(initData) {
      curLang = initData.settings.language || "en";
      if (LANGS.indexOf(curLang) === -1) curLang = "en";
      FONT_PICK.sans = initData.settings.font_sans || "";
      FONT_PICK.mono = initData.settings.font_mono || "";
      FONT_PICK.head = initData.settings.font_heading || "";
      FONT_PICK.weight = initData.settings.font_weight || "";
      applyTheme(initData.settings.theme || "");
      applyRenderPrefs(initData.settings);
      setDownloadState("idle", 0, false);
      // черновик массового списка: восстанавливаем до первого подсчёта
      // (переживает закрытие окна и любые перезапуски)
      try {
        var bulkDraft = localStorage.getItem("synf.bulk_draft");
        if (bulkDraft) document.getElementById("url-batch").value = bulkDraft;
      } catch (e) { /* приватный режим — без черновика */ }
      applyI18n();
      document.getElementById("group").checked = initData.settings.group_playlist !== false;
      document.getElementById("status").textContent = t("status.ready");
      // Карточка настроек живёт в этом же окне: отдаём ей начальное
      // состояние (поля схемы, шрифты, ffmpeg), дальше - из poll().
      if (typeof synfSettingsInit === "function") synfSettingsInit(initData);
      // Перерисовка страницы (смена темы с entry) не должна закрывать настройки
      settingsOpen = false;
      if (initData.settings_open) setSettingsOpen(true);
      if (!initData.ffmpeg) {
        document.getElementById("warn").style.display = "block";
        ffmpegOverlay.classList.remove("ffmpeg-hidden");
        ffmpegStatus.classList.add("ffmpeg-hidden");
      }
      document.getElementById("group").addEventListener("change", function() {
        pywebview.api.save_setting("group_playlist", this.checked);
      });
      // В конфиге загрузки только то, что выбирается в этом окне: папка,
      // субтитры, качество, кодек и сеть живут в настройках, и Python берёт
      // их сам - значения в обоих окнах не могут разойтись.
      // Диалог «обход нужен»: Python в режиме «Спрашивать» возвращает
      // need_bypass и НЕ стартует загрузку - решение принимает человек.
      // pending держит сам запуск, чтобы после ответа продолжить ровно то же.
      var pendingBypass = null;

      function showBypassPrompt(running) {
        var hint = document.getElementById("bypass-hint");
        if (hint) hint.textContent = t(running ? "sheet.dpi.prompt.running"
                                               : "sheet.dpi.prompt.none");
        var overlay = document.getElementById("bypass-overlay");
        if (overlay) overlay.classList.remove("bypass-hidden");
      }

      function hideBypassPrompt() {
        var overlay = document.getElementById("bypass-overlay");
        if (overlay) overlay.classList.add("bypass-hidden");
      }

      async function startJob(kind, cfg, list) {
        var res = kind === "bulk" ? await pywebview.api.start_bulk(cfg)
                                  : await pywebview.api.start_download(cfg);
        if (res && res.need_bypass) {
          pendingBypass = {kind: kind, cfg: cfg, list: list};
          showBypassPrompt(!!res.running);
          return;
        }
        if (res && res.error) {
          document.getElementById("status").textContent = res.error;
          return;
        }
        if (kind === "bulk" && list) {
          // режим просмотра: список строк со статусами до самого итога;
          // предыдущее предложение «неудавшихся» закрыто этой загрузкой
          bulkFailedOffered = false;
          var offer = document.getElementById("bulk-failed");
          if (offer) offer.hidden = true;
          showBulkView(list);
        }
      }

      function answerBypass(choice) {
        hideBypassPrompt();
        var job = pendingBypass;
        pendingBypass = null;
        if (!job) return;
        job.cfg.bypass = choice;
        startJob(job.kind, job.cfg, job.list);
      }

      document.getElementById("download").addEventListener("click", async function() {
        if (activeTab === "batch") {
          var text = document.getElementById("url-batch").value;
          var list = parseBulk(text);
          if (!list.length) {
            document.getElementById("status").textContent = t("status.enter.bulk");
            return;
          }
          await startJob("bulk", {
            urls: text,
            group: document.getElementById("group").checked,
          }, list);
          return;
        }
        var url = document.getElementById(activeTab === "video" ? "url-video" : "url-playlist").value.trim();
        if (!url) {
          document.getElementById("status").textContent = activeTab === "video"
            ? t("status.enter.video") : t("status.enter.playlist");
          return;
        }
        var cfg = {
          url: url,
          playlist: activeTab === "playlist",
          group: document.getElementById("group").checked,
        };
        if (!cfg.playlist && /[?&]list=/.test(cfg.url)) {
          document.getElementById("status").textContent = t("status.playlist.warning");
        }
        await startJob("video", cfg);
      });
      document.getElementById("stop").addEventListener("click", function() {
        // yt-dlp ещё дорабатывает файл после запроса остановки, поэтому кнопку
        // блокируем до реального завершения: итог придёт в poll()
        this.disabled = true;
        pywebview.api.stop_download();
      });
      document.getElementById("bypass-on").addEventListener("click", function() {
        answerBypass("on");
      });
      document.getElementById("bypass-off").addEventListener("click", function() {
        answerBypass("off");
      });
      ffmpegRetry.addEventListener("click", function() {
        ffmpegRetry.style.display = "none";
        ffmpegStatus.classList.add("ffmpeg-hidden");
        ffmpegDlBtn.classList.remove("ffmpeg-hidden");
        ffmpegFetching = true;
        ffmpegDlBtn.classList.add("active");
        setFfmpegProgress(0);
        showFfmpegProgress();
        doFfmpegDownload();
      });
      document.getElementById("clicker").addEventListener("click", function() {
        var btn = document.getElementById("clicker");
        clicks++;
        btn.classList.add("pressed");
        setTimeout(function() { btn.classList.remove("pressed"); }, 120);
        if (clicks % 500 === 0) flashClickerMsg();
        renderClicker();
      });
      document.getElementById("settings-btn").addEventListener("click", openSettings);
      ["url-video", "url-playlist"].forEach(function(id) {
        document.getElementById(id).addEventListener("keydown", function(ev) {
          if (ev.key === "Enter") document.getElementById("download").click();
        });
      });
      document.getElementById("tab-video").addEventListener("click", function() { switchTab("video"); });
      document.getElementById("tab-playlist").addEventListener("click", function() { switchTab("playlist"); });
      document.getElementById("tab-batch").addEventListener("click", function() { switchTab("batch"); });
      // массовая вкладка: счётчик на вводе, черновик в localStorage
      // (переживает закрытие окна), Ctrl+Enter - старт, очистка
      var batchBox = document.getElementById("url-batch");
      batchBox.addEventListener("input", function() {
        try { localStorage.setItem("synf.bulk_draft", batchBox.value); } catch (e) { /* приватный режим */ }
        updateBulkCount();
      });
      batchBox.addEventListener("keydown", function(ev) {
        if (ev.key === "Enter" && ev.ctrlKey) {
          ev.preventDefault();
          document.getElementById("download").click();
        }
      });
      // вставка: ссылки кучей разбиваются по строкам, серия Ctrl+V уходит
      // в новые строки без ручного Enter
      batchBox.addEventListener("paste", function(ev) {
        if (!ev.clipboardData) return;
        var raw = ev.clipboardData.getData("text");
        if (!raw) return;
        var next = normalizeBulkPaste(raw);
        var start = batchBox.selectionStart;
        var end = batchBox.selectionEnd;
        var before = batchBox.value.slice(0, start);
        var after = batchBox.value.slice(end);
        var lineStart = before.lastIndexOf("\n") + 1;
        var nlAt = after.indexOf("\n");
        var restOfLine = nlAt === -1 ? after : after.slice(0, nlAt);
        var insert = "";
        if (before.slice(lineStart).trim()) insert += "\n";   // серия вставок
        insert += next;
        if (restOfLine.trim()) insert += "\n";                // не приклеиваемся к хвосту
        ev.preventDefault();
        batchBox.value = before + insert + after;
        var caret = before.length + insert.length;
        batchBox.setSelectionRange(caret, caret);
        batchBox.dispatchEvent(new Event("input", {bubbles: true}));
      });
      document.getElementById("batch-clear").addEventListener("click", function() {
        batchBox.value = "";
        updateBulkCount();
        // список «неудавшихся» больше не предлагаем; очистка нужна у полю,
        // поэтому режим просмотра (если висит итог) закрывается
        bulkFailedOffered = true;
        var fbtnC = document.getElementById("bulk-failed");
        if (fbtnC) fbtnC.hidden = true;
        hideBulkView();
        try { localStorage.removeItem("synf.bulk_draft"); } catch (e) { /* приватный режим */ }
        batchBox.focus();
      });
      document.getElementById("bulk-failed").addEventListener("click", function() {
        batchBox.value = bulkFailedFresh.join("\n");
        this.hidden = true;
        bulkFailedOffered = true;
        // ссылки уже в поле - список с итогом больше не нужен
        hideBulkView();
        batchBox.dispatchEvent(new Event("input"));
        batchBox.focus();
      });
      // «К списку ссылок»: возврат к редактированию, итоговая раскраска
      // строк (✓/✕) закрывается вместе со списком
      document.getElementById("bulk-back").addEventListener("click", function() {
        hideBulkView();
      });
    }).catch(function(e) { console.error("init error:", e); });
  }
  // Стартуем только когда выполнились все <script>: колбэк get_initial() - это
  // микроtask, и он успевает отработать между тегами <script>, то есть раньше
  // settings.js. Без этого synfSettingsInit ещё не объявлен, и карточка
  // настроек осталась бы пустой.
  function boot() {
    if (window.__initDone) return;
    if (window.pywebview !== undefined) { init(); }
    else { window.addEventListener("pywebviewready", init); }
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
  // Пока вкладка/окно скрыты, не опрашиваем Python и не крутим анимацию.
  document.addEventListener("visibilitychange", function() {
    if (document.hidden) {
      if (pollTimer) { clearTimeout(pollTimer); pollTimer = 0; }
      hyperspace.pause();
    } else {
      hyperspace.resume();
      scheduleTick(50);
    }
  });
  scheduleTick(400);
