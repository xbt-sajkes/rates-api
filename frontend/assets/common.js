// Курсомір — спільний код для всіх сторінок: шапка, ключ API, запити, форматування.

// Локально (http://localhost:5500) сайт ходить до API на 127.0.0.1:8000, на сервері — до api.<домен>
const API = ["localhost", "127.0.0.1"].includes(location.hostname)
  ? "http://127.0.0.1:8000"
  : "https://api.serhii-menok.politechlinux.webuniverseua.com";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
let apiKey = localStorage.getItem("apiKey") || "";

const PAGES = [
  { href: "index.html", id: "rates", title: "Курси" },
  { href: "converter.html", id: "converter", title: "Конвертер" },
  { href: "dynamics.html", id: "dynamics", title: "Динаміка" },
];

// ---------- запити до API ----------
// Усі запити проходять через цю функцію: вона додає заголовок X-API-Key.
async function api(path, options = {}) {
  const res = await fetch(API + path, {
    ...options,
    headers: { "Content-Type": "application/json", "X-API-Key": apiKey },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(data.error || res.statusText), { status: res.status });
  return data;
}

// ---------- форматування ----------
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function fmt(n, digits = 4) {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  return Number(n).toLocaleString("uk-UA", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
function fmtMoney(n) {
  const digits = Math.abs(n) >= 1000 ? 2 : Math.abs(n) >= 1 ? 2 : 4;
  return fmt(n, digits);
}
function changePill(change, pct) {
  if (change === null || change === undefined) return `<span class="pill flat">—</span>`;
  const cls = change > 0 ? "up" : change < 0 ? "down" : "flat";
  const arrow = change > 0 ? "▲" : change < 0 ? "▼" : "•";
  const sign = change > 0 ? "+" : "";
  const p = pct === null || pct === undefined ? "" : ` (${sign}${fmt(pct, 2)}%)`;
  return `<span class="pill ${cls}">${arrow} ${sign}${fmt(change, 4)}${p}</span>`;
}
// "20.12.2026" -> "20 грудня 2026"
const MONTHS = ["січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня", "вересня", "жовтня", "листопада", "грудня"];
function humanDate(nbuDate) {
  if (!nbuDate) return "—";
  const [d, m, y] = nbuDate.split(".");
  return `${+d} ${MONTHS[+m - 1]} ${y}`;
}

// ---------- сповіщення ----------
let toastTimer;
function toast(text, isError = false) {
  const t = $("#toast");
  t.textContent = text;
  t.className = "toast show" + (isError ? " err" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.className = "toast"), 2600);
}

// ---------- шапка і підвал (однакові на всіх сторінках) ----------
function renderShell(activeId) {
  const header = document.createElement("header");
  header.className = "topbar";
  header.innerHTML = `
    <div class="wrap">
      <a class="brand" href="index.html">
        <span class="brand-mark">₴</span>
        <span><span class="brand-name">Курсомір</span><span class="brand-sub">офіційні курси НБУ</span></span>
      </a>
      <nav class="nav">
        ${PAGES.map(p => `<a href="${p.href}" class="${p.id === activeId ? "active" : ""}">${p.title}</a>`).join("")}
      </nav>
      <div class="keyctl">
        <button class="keybtn" id="keyBtn"><span class="dot" id="keyDot"></span><span id="keyLabel">Ключ API</span></button>
        <div class="keypop" id="keyPop">
          <label for="keyInput">Ключ API (X-API-Key)</label>
          <div class="row">
            <input class="input" id="keyInput" type="password" autocomplete="off" placeholder="Вставте ключ">
            <button class="btn" id="keySave">OK</button>
          </div>
          <p>Ключ зберігається лише у вашому браузері.</p>
          <div class="keylinks">
            <button class="linkbtn" id="openReg">Немає ключа? Створити користувача</button>
            <button class="linkbtn" id="logout" hidden>Вийти</button>
            <button class="linkbtn danger" id="delAcc" hidden>Видалити обліковий запис</button>
          </div>
        </div>
      </div>
    </div>`;
  document.body.prepend(header);

  const footer = document.createElement("footer");
  footer.className = "foot";
  footer.innerHTML = `
    <div class="wrap">
      <span>Меньок Сергій, КІСК-12 · курсова робота з МІТ · дані: <a href="https://bank.gov.ua/ua/markets/exchangerates" target="_blank" rel="noopener">НБУ</a></span>
      <span id="version">…</span>
    </div>`;
  document.body.append(footer);

  const t = document.createElement("div");
  t.id = "toast"; t.className = "toast";
  document.body.append(t);

  // ---------- вікно реєстрації ----------
  const modal = document.createElement("div");
  modal.className = "modal"; modal.id = "regModal"; modal.hidden = true;
  modal.innerHTML = `
    <div class="modal-box" role="dialog" aria-labelledby="regTitle">
      <button class="modal-x" id="regClose" title="Закрити">✕</button>
      <div id="regStep1">
        <h2 id="regTitle">Новий користувач</h2>
        <p class="muted small">Придумайте ім'я — сервер створить для вас особистий ключ API. У кожного користувача свої обрані валюти і сповіщення.</p>
        <label class="small muted" for="regName" style="font-weight:700">Ім'я користувача</label>
        <div class="row" style="margin-top:6px">
          <input class="input" id="regName" maxlength="32" placeholder="наприклад, serhii" autocomplete="off">
          <button class="btn" id="regGo">Створити</button>
        </div>
        <p class="muted small" style="margin:8px 0 0">3–32 символи: латинські літери, цифри, _ або -</p>
        <p class="regerr" id="regErr"></p>
      </div>
      <div id="regStep2" hidden>
        <h2>Готово, <span id="regWho"></span>!</h2>
        <p class="small">Ваш ключ API. <b>Збережіть його</b> (наприклад, у менеджері паролів): повторно він не показується. На цьому пристрої сайт уже запам'ятав ключ.</p>
        <div class="keyshow num" id="regKey"></div>
        <div class="row" style="margin-top:12px">
          <button class="btn ghost" id="regCopy">Копіювати ключ</button>
          <button class="btn" id="regDone">Продовжити</button>
        </div>
      </div>
    </div>`;
  document.body.append(modal);
  const openReg = () => {
    $("#keyPop").classList.remove("open");
    $("#regStep1").hidden = false; $("#regStep2").hidden = true; $("#regErr").textContent = "";
    modal.hidden = false; $("#regName").focus();
  };
  window.openRegister = openReg;
  $("#openReg").addEventListener("click", openReg);
  $("#regClose").addEventListener("click", () => (modal.hidden = true));
  modal.addEventListener("click", (e) => { if (e.target === modal && $("#regStep2").hidden) modal.hidden = true; });
  const doReg = async () => {
    const name = $("#regName").value.trim();
    $("#regErr").textContent = "";
    try {
      const r = await fetch(API + "/register", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(data.error || r.statusText);
      apiKey = data.api_key;
      localStorage.setItem("apiKey", apiKey);
      $("#regWho").textContent = data.name;
      $("#regKey").textContent = data.api_key;
      $("#regStep1").hidden = true; $("#regStep2").hidden = false;
    } catch (e) { $("#regErr").textContent = e.message; }
  };
  $("#regGo").addEventListener("click", doReg);
  $("#regName").addEventListener("keydown", (e) => e.key === "Enter" && doReg());
  $("#regCopy").addEventListener("click", async () => {
    try { await navigator.clipboard.writeText($("#regKey").textContent); toast("Ключ скопійовано"); }
    catch { toast("Виділіть ключ і скопіюйте вручну", true); }
  });
  $("#regDone").addEventListener("click", () => location.reload());

  $("#logout").addEventListener("click", () => { localStorage.removeItem("apiKey"); location.reload(); });
  $("#delAcc").addEventListener("click", async () => {
    if (!confirm("Видалити обліковий запис? Ключ перестане працювати, а ваші обрані валюти і сповіщення буде видалено назавжди.")) return;
    try { await api("/me", { method: "DELETE" }); localStorage.removeItem("apiKey"); location.reload(); }
    catch (e) { toast(e.message, true); }
  });

  $("#keyInput").value = apiKey;
  $("#keyBtn").addEventListener("click", (e) => { e.stopPropagation(); $("#keyPop").classList.toggle("open"); $("#keyInput").focus(); });
  $("#keyPop").addEventListener("click", (e) => e.stopPropagation());
  document.addEventListener("click", () => $("#keyPop").classList.remove("open"));
  const save = () => {
    apiKey = $("#keyInput").value.trim();
    localStorage.setItem("apiKey", apiKey);
    $("#keyPop").classList.remove("open");
    location.reload();
  };
  $("#keySave").addEventListener("click", save);
  $("#keyInput").addEventListener("keydown", (e) => e.key === "Enter" && save());

  // /version — службовий, ключ не потрібен
  fetch(API + "/version").then(r => r.json())
    .then(v => $("#version").textContent = `API v${v.version} · commit ${v.git_commit}`)
    .catch(() => $("#version").textContent = "API недоступне");
}

function setKeyStatus(ok, label) {
  $("#keyDot").className = "dot " + (ok ? "ok" : "err");
  $("#keyLabel").textContent = label;
}

// ---------- смуга сповіщень, що спрацювали (на всіх сторінках) ----------
async function refreshAlertBar() {
  let data;
  try { data = await api("/alerts"); } catch { return; }
  const hit = data.alerts.filter(a => a.reached);
  let bar = $("#alertBar");
  if (!hit.length) { bar && bar.remove(); return; }
  if (!bar) {
    bar = document.createElement("div");
    bar.id = "alertBar"; bar.className = "alertbar";
    $(".topbar").after(bar);
  }
  const items = hit.map(a => `<b>${a.code}</b> ${a.condition === "above" ? "зріс вище" : "впав нижче"} ${fmt(a.target, 2)} ₴ (зараз ${fmt(a.current_rate, 2)} ₴)${a.comment ? " — " + esc(a.comment) : ""}`);
  bar.innerHTML = `<div class="wrap"><span class="bell">🔔</span>
    <span>${hit.length === 1 ? "Спрацювало сповіщення" : `Спрацювало сповіщень: ${hit.length}`}: ${items.join("; ")}</span>
    <a href="dynamics.html#alertForm">Керувати →</a></div>`;
}

// Спільний старт сторінки: перевіряє ключ через /me і викликає onReady().
async function boot(activeId, onReady) {
  renderShell(activeId);
  const gate = $("#gate");
  const content = $("#content");
  const showGate = (title, text) => {
    gate.innerHTML = `
      <div class="notice">
        <div><h2>${esc(title)}</h2><div class="muted" style="margin-top:4px">${esc(text)}</div></div>
        <div class="row">
          <button class="btn ghost" onclick="event.stopPropagation(); openRegister()">Створити користувача</button>
          <button class="btn" onclick="event.stopPropagation(); document.getElementById('keyPop').classList.add('open'); document.getElementById('keyInput').focus()">Ввести ключ</button>
        </div>
      </div>`;
    gate.hidden = false; content.hidden = true;
  };
  if (!apiKey) { setKeyStatus(false, "Немає ключа"); showGate("Увійдіть або створіть користувача", "Сайт працює з власним API: усі запити підписуються особистим ключем у заголовку X-API-Key. Немає ключа — створіть користувача, це займе кілька секунд."); return; }
  try {
    const me = await api("/me");
    setKeyStatus(true, me.api_key_name);
    $("#logout").hidden = false; $("#delAcc").hidden = false; $("#openReg").hidden = true;
    gate.hidden = true; content.hidden = false;
    refreshAlertBar();
    await onReady();
  } catch (e) {
    if (e.status === 401) { setKeyStatus(false, "Неправильний ключ"); showGate("Ключ не підійшов", "Сервер відповів 401. Перевірте ключ і спробуйте ще раз."); }
    else { setKeyStatus(false, "Помилка"); showGate("API недоступне", e.message); }
  }
}
