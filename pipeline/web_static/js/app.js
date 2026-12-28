// a page refreshes itself: `quiet` (paint.js) until the user touches something, so nothing they left is disturbed
function schedule(fn, ms) { clearTimeout(timer); timer = setTimeout(() => { if (!document.hidden) { quiet = true; fn(); } else schedule(fn, ms); }, ms); }

// the keys of the page on screen (←/→, 1-3 in «Revisar»): one handler at a time, gone with its page
let pageKeys = null;
document.addEventListener("keydown", (e) => {
  // what is clickable without being a button (a sortable column, a row, a section header) works with Enter and Space
  const own = e.target.matches && e.target.matches("[onclick][tabindex]:not(button, a, input, select, textarea, summary)");
  if (own && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); e.target.click(); return; }
  if (e.key === "Escape" && document.body.classList.contains("menu") && !document.querySelector("dialog[open]")) {
    document.body.classList.remove("menu"); const b = $(".burger"); b.setAttribute("aria-expanded", "false"); b.focus(); return; }
  if (pageKeys) pageKeys(e);
});

async function route() {
  clearTimeout(timer);
  const id = ++navId;                            // this navigation: an older one still waiting is dropped
  if (navStop) navStop.abort();
  navStop = new AbortController();
  pageKeys = null;
  syncChannelFilters();
  document.body.classList.remove("menu");
  $(".burger").setAttribute("aria-expanded", "false");
  let hash = location.hash || "#/";
  if (window.partner && !partnerMay(hash)) { hash = "#/"; history.replaceState(null, "", "#/"); }
  document.querySelectorAll("header nav a").forEach((a) => { const on = a.getAttribute("href") === hash.split("/").slice(0, 2).join("/") || (hash === "#/" && a.getAttribute("href") === "#/");
    a.classList.toggle("on", on); on ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"); });
  openMenuSection();
  document.querySelectorAll("header .dd").forEach((d) => { d.classList.remove("open"); d.classList.toggle("on", !!d.querySelector("a.on")); });
  const moving = hash !== $("#app")._hash;
  if (moving) quiet = false;
  // a slow answer shows it is working. Opening another page, the old one goes at once: it stayed on screen for the
  // seconds the server took (the Radar under «Todos los vídeos» selected in the menu), as if the click did nothing.
  const slow = quiet ? 0 : setTimeout(() => {
    if (id !== navId) return;
    if (moving && $("#app")._hash === hash) return;     // the page already painted its own «Cargando…» (Canales)
    if (moving || !$("#app").firstElementChild) {
      // it says so in words: grey boxes alone looked like a page without options (a partner gave up, 21-12)
      paint($("#app"), '<div class="notice" role="status" aria-live="polite" id="loadingNote">Cargando…</div>'
        + '<div class="skel"><div></div><div class="kpis"><div></div><div></div><div></div><div></div></div><div class="tall"></div><div class="tall"></div></div>', true);
      window.scrollTo(0, 0);
    } else $("#app").classList.add("loading");
  }, 150);
  const slower = quiet ? 0 : setTimeout(() => {      // still waiting: the server is busy, not stuck
    const note = id === navId && $("#loadingNote");
    if (note) note.textContent = "Sigue cargando… Con la cola en marcha puede tardar hasta un minuto; no hace falta recargar.";
  }, 8000);
  try {
    document.body.classList.toggle("editing", hash.startsWith("#/editor/"));
    if (hash.startsWith("#/editor/")) await editorPage(decodeURIComponent(hash.slice(9)));
    else if (hash.startsWith("#/video/")) await videoPage(decodeURIComponent(hash.slice(8)));
    else if (hash.startsWith("#/revisar/")) await reviewPage(decodeURIComponent(hash.slice(10)));
    else if (hash.startsWith("#/decisiones/")) await decisionsPage(decodeURIComponent(hash.slice(13)));
    else if (hash === "#/errores") await errorsPage();
    else if (hash === "#/punteria") await punteriaPage();
    else if (hash === "#/que-hacer") await queHacerPage();
    else if (hash === "#/radar-semanal") await radarSemanalPage();
    else if (hash === "#/pistas") await pistasPage();
    else if (hash === "#/material") await materialPage();
    else if (hash.startsWith("#/material/")) await materialVideoPage(decodeURIComponent(hash.slice(11)));
    else if (hash === "#/competencia") await radarPage();
    else if (hash === "#/canal") await channelPage();
    else if (hash === "#/canal-nuevo") await newChannelPage();
    else if (hash === "#/nuevo" || hash.startsWith("#/nuevo/")) await newVideo(hash.split("/")[2] || "");
    else if (hash === "#/calendario") await calendarPage();
    else if (hash === "#/canales") await canalesPage();
    else if (hash === "#/subir") await uploadPage();
    else if (hash === "#/biblioteca") await libraryPage();
    else if (hash.startsWith("#/biblioteca/")) await libraryEntity(decodeURIComponent(hash.slice(13)));
    else if (hash === "#/guiones") await scriptsPage();
    else if (hash === "#/voces") await voicesPage();
    else if (hash === "#/tablero") await boardPage();
    else if (hash === "#/estadisticas") await stats();
    else if (hash === "#/gasto") await spendPage();
    else if (hash === "#/experimentos") await experimentsPage();
    else if (hash === "#/piloto") await pilotPage();
    else if (hash === "#/servidor") await serverPage();
    else if (hash === "#/videos") await allVideosPage();
    else if (hash === "#/ajustes") await settingsPage();
    else if (hash === "#/cuenta") await accountPage();
    else if (hash.startsWith("#/buscar/")) await searchPage(decodeURIComponent(hash.slice(9)));
    else await home();
    if (id !== navId) return;
    const h1 = $("#app h1");               // the tab says which page it is (history, tabs, screen readers)
    document.title = h1 && hash !== "#/" ? `${h1.textContent.trim().slice(0, 60)} · Estudio` : "Estudio de vídeos";
    const s = data && data.service;
    // a tab opened before an update keeps the old page (it is one page): reload it once the server has new code
    if (s && s.code && s.code.id) {
      if (!window.codeId) window.codeId = s.code.id;
      else if (window.codeId !== s.code.id) { location.reload(); return; }
    }
    $("#service").textContent = window.partner ? window.partner : s ? (s.paused ? "en pausa" : s.watching ? "vigilando" : "") : "";
    $("#service").title = s && s.code ? `Código del servidor: ${s.code.what} (${s.code.at.slice(0, 16).replace("T", " ")}) · se actualiza solo` : "";
  } catch (e) { if (id !== navId) return; if (e.message !== "login") show(`<div class="notice bad" role="alert">${esc(e.message)}</div>`); }
  clearTimeout(slow); clearTimeout(slower); $("#app").classList.remove("loading");
}

document.addEventListener("click", (e) => {     // menus of the header: open on click, close anywhere else
  const dd = e.target.closest(".dd");
  document.querySelectorAll("header .dd").forEach((d) => { if (d !== dd) d.classList.remove("open"); });
  if (dd && e.target.closest(".dd > button")) dd.classList.toggle("open");
  const link = e.target.closest("header a[href^='#/']");
  if (link && link.getAttribute("href") === (location.hash || "#/")) { e.preventDefault(); route(); }   // same page: reload it
});

async function logout() { dropCopies(); await post("/api/logout").catch(() => {}); location.hash = "#/"; location.reload(); }

// A partner (another person with their own channels) sees only these pages; the server refuses the rest anyway
const PARTNER_PAGES = ["#/", "#/nuevo", "#/canal-nuevo", "#/subir", "#/videos", "#/guiones", "#/calendario", "#/canales", "#/tablero",
  "#/competencia", "#/canal", "#/estadisticas", "#/gasto", "#/voces", "#/cuenta", "#/punteria"];
const PARTNER_PREFIXES = ["#/nuevo/", "#/editor/", "#/video/", "#/revisar/", "#/decisiones/", "#/buscar/"];
function partnerMay(hash) { return PARTNER_PAGES.includes(hash) || PARTNER_PREFIXES.some((p) => hash.startsWith(p)); }

async function start() {
  const asked = window.sessionAsked || fetch("/api/session").then((r) => r.json());    // asked by index.html while the scripts load
  window.sessionAsked = null;                                                          // after logging in it is asked again
  const session = await asked;
  if (!session.authorised) return showLogin();
  window.partner = session.partner || null;
  loadCopies();
  if (window.partner) {
    document.body.classList.add("partner");
    document.querySelectorAll("header nav a").forEach((a) => { if (!PARTNER_PAGES.includes(a.getAttribute("href"))) a.remove(); });
    const spend = document.querySelector('header nav a[href="#/gasto"]');
    if (spend) spend.lastChild.textContent = "Mi gasto";
    const nav = document.querySelector("header nav");
    nav.querySelectorAll(".sec").forEach((sec) => sec.remove());
    nav.insertAdjacentHTML("beforeend", `<a href="#/cuenta"><svg class="i" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg>Mi cuenta</a>`);
    $("#service").textContent = window.partner;
  }
  $("#top").classList.remove("hide");
  document.body.classList.add("authed");
  if (/Mac|iPhone|iPad/.test(navigator.platform)) $("#cmdkey").textContent = "⌘K";
  loadStudioChannels();
  window.onhashchange = () => { tab = "diagnosis"; window.tabPicked = 0; window.logAll = 0; route(); };
  route();
}
start();
