// Панель vpn-box: улучшения поверх обычных форм. Без скрипта всё работает так же, только без предпросмотра.
"use strict";
document.documentElement.classList.add("js");

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

// ---- путь трафика: черновик изменений и одна кнопка «Применить» ------------------------------------
const NODE_OF = { net_out: "devices", net_in: "uplink", entry: "entry", exit: "exit" };
const TITLE_OF = { net_out: "устройства", net_in: "интернет для Pi", entry: "вход", exit: "выход" };

function initPath() {
  const form = $("#pathf"), bar = $("#applybar"), chain = $(".chain");
  if (!form || !bar || !chain) return;
  const chg = $("#chg", bar), btn = $("#applybtn", bar);
  const radios = $$("input[type=radio][form=pathf]");
  const initial = {};
  radios.forEach((r) => { if (r.defaultChecked) initial[r.name] = r.value; });

  function update() {
    const changes = [];
    let inn = "", out = "";
    for (const name of Object.keys(NODE_OF)) {
      const cur = radios.find((r) => r.name === name && r.checked);
      const node = document.getElementById("n-" + NODE_OF[name]);
      if (name === "net_in") inn = cur ? cur.value : "";
      if (name === "net_out") out = cur ? cur.value : "";
      const changed = !!cur && cur.value !== initial[name];
      if (node) {
        node.classList.toggle("changed", changed);
        const pend = $(".pend", node);
        if (pend) {
          pend.hidden = !changed;
          pend.textContent = changed ? "будет: " + (cur.dataset.sum || cur.value) : "";
        }
      }
      if (changed) changes.push(TITLE_OF[name] + " — " + (cur.dataset.sum || cur.value));
    }
    let error = "";
    if (inn === "wifi" && out === "wifi") {
      error = "Wi-Fi у Pi один: он не может одновременно брать интернет и раздавать его. Выберите кабель с одной из сторон.";
    } else if (inn === "wire" && out === "wire" && chain.dataset.two !== "1") {
      error = "Для «кабель → кабель» нужен второй проводной порт: подключите USB-переходник Ethernet.";
    }
    const client = chain.dataset.client;
    const lose = (client === "ap" && ((inn === "wifi" && initial.net_in !== "wifi") || (out === "wire" && initial.net_out !== "wire")))
      || (client === "eth" && ((inn === "wire" && initial.net_in !== "wire") || (out === "wifi" && initial.net_out !== "wifi")));
    let text = changes.length ? "Будет: " + changes.join("; ") + "." : "";
    if (lose && !error) text += " Связь этого устройства с Pi прервётся — подключитесь к Pi по-другому.";
    bar.classList.toggle("dirty", changes.length > 0);
    bar.classList.toggle("err", !!error);
    chg.textContent = error || text;
    btn.disabled = !!error;
    btn.textContent = changes.length > 1 ? "Применить (" + changes.length + ")" : "Применить";
  }

  radios.forEach((r) => r.addEventListener("change", update));
  form.addEventListener("reset", () => setTimeout(update, 0));
  update();
}

// ---- звенья: открыть по ссылке, только одно открыто сразу (для браузеров без <details name>) ---------
function openNode(key, focus) {
  const node = document.getElementById("n-" + key);
  const det = node && $("details", node);
  if (!det) return false;
  det.open = true;
  node.scrollIntoView({ block: "start" });
  if (focus) $("summary", det).focus({ preventScroll: true });
  return true;
}

function initNodes() {
  const all = $$("details[name=node]");
  all.forEach((d) => d.addEventListener("toggle", () => {
    if (d.open) all.forEach((o) => { if (o !== d) o.open = false; });
  }));
  document.addEventListener("click", (e) => {
    const a = e.target.closest("a[href]");
    if (!a) return;
    const m = a.getAttribute("href").match(/^(?:\/\?open=[a-z]+)?#n-([a-z]+)$/);
    if (m && openNode(m[1], true)) e.preventDefault();
  });
  const m = location.hash.match(/^#n-([a-z]+)$/);
  if (m) openNode(m[1], false);
}

// ---- мелочи форм -------------------------------------------------------------------------------------
function initForms() {
  // повторное нажатие не отправляет форму второй раз; кнопка показывает, что нажатие принято
  document.addEventListener("submit", (e) => {
    const form = e.target;
    if (form.dataset.sent) { e.preventDefault(); return; }
    form.dataset.sent = "1";
    const btn = e.submitter || $("button:not([type]), button[type=submit]", form)
      || (form.id && $(`button[form="${form.id}"]:not([type=reset])`));
    if (btn) {
      btn.setAttribute("aria-busy", "true");
      if (btn.id === "applybtn") btn.textContent = "Применяю…";
      setTimeout(() => { btn.disabled = true; }, 0);
    }
  });

  // поиск по списку серверов
  $$("input[data-filter]").forEach((inp) => {
    const box = $(inp.dataset.filter);
    if (!box) return;
    inp.addEventListener("input", () => {
      const q = inp.value.trim().toLowerCase();
      $$(".opts", box).forEach((group) => {
        let shown = 0;
        $$(".opt", group).forEach((o) => {
          const hit = !q || o.textContent.toLowerCase().includes(q);
          o.hidden = !hit;
          shown += hit ? 1 : 0;
        });
        group.hidden = !shown;
        const head = group.previousElementSibling;
        if (head && head.classList.contains("grp")) head.hidden = !shown;
      });
    });
  });

  // «Без VPN»: поля своей стратегии — только когда выбрана «своя»; стратегии — только выбранного движка
  $$("select[data-custom]").forEach((sel) => {
    const field = $(sel.dataset.custom);
    const sync = () => { if (field) field.hidden = sel.value !== "custom"; };
    sel.addEventListener("change", sync);
    sync();
  });
  const engines = $$("input[type=radio][name=engine]");
  const syncEngine = () => {
    const cur = engines.find((r) => r.checked);
    $$("[data-eng]").forEach((b) => { b.hidden = !!cur && b.dataset.eng !== cur.value; });
  };
  engines.forEach((r) => r.addEventListener("change", syncEngine));
  if (engines.length) syncEngine();

  // показать пароль, который вводите
  $$("input[data-reveal]").forEach((inp) => {
    const wrap = document.createElement("span");
    wrap.className = "reveal";
    inp.parentNode.insertBefore(wrap, inp);
    wrap.appendChild(inp);
    const b = document.createElement("button");
    b.type = "button";
    b.className = "ghost";
    b.textContent = "Показать";
    b.setAttribute("aria-pressed", "false");
    b.addEventListener("click", () => {
      const show = inp.type === "password";
      inp.type = show ? "text" : "password";
      b.textContent = show ? "Скрыть" : "Показать";
      b.setAttribute("aria-pressed", String(show));
    });
    wrap.appendChild(b);
  });
}

// ---- ход обновления: шаги без перезагрузки страницы; панель на несколько секунд пропадает — это нормально --
function initUpdate() {
  const box = $("#updprog");
  if (!box) return;
  const step = $(".step", box);
  let failures = 0;
  async function poll() {
    try {
      const r = await fetch("/update/status", { cache: "no-store" });
      if (!r.ok) throw new Error(r.status);
      const st = await r.json();
      failures = 0;
      if (!st.running) { location.replace("/?r=" + Date.now() + "#update"); return; }
      step.textContent = (st.n && st.of ? `Шаг ${st.n} из ${st.of}: ` : "") + st.step;
    } catch (e) {
      failures += 1;
      if (failures > 1) step.textContent = "Панель перезапускается — подождите…";
    }
    setTimeout(poll, 2000);
  }
  setTimeout(poll, 2000);
}

// ---- итог действия: фокус на сообщение, чтобы его сразу увидели и услышали -------------------------------
function initFlash() {
  const msg = $("#flash");
  if (msg) msg.focus();
}

initPath();
initNodes();
initForms();
initUpdate();
initFlash();
