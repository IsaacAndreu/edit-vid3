let allFilter = {q: "", channel: "", state: "todos", kind: ""};
let allSort = {key: "updated", dir: -1};
function allSortBy(key) { allSort = {key, dir: allSort.key === key ? -allSort.dir : (key === "title" || key === "channel" ? 1 : -1)}; allVideosPage(); }
async function allVideosPage() {
  data = await api("/api/overview");
  const f = allFilter, words = f.q.toLowerCase().split(/\s+/).filter(Boolean);
  const stateOf = (v) => v.published ? "subidos" : v.archived ? "archivados" : v.status === "hecho" ? "sin subir" : "en marcha";
  const value = (v) => allSort.key === "title" ? (v.title || v.slug).toLowerCase() : allSort.key === "channel" ? (v.channel || "")
    : allSort.key === "published" ? String((v.published || {}).at || "") : allSort.key === "cost" ? (v.costUsd || 0) : allSort.key === "minutes" ? (v.minutes || 0) : v.updated;
  const list = data.videos.filter((v) => (!f.channel || (f.channel === "(sin canal)" ? !v.channel : v.channel === f.channel))
      && (f.state === "todos" || stateOf(v) === f.state)
      && (!f.kind || (f.kind === "shorts" ? v.short : !v.short))
      && words.every((w) => `${v.slug} ${v.title || ""}`.toLowerCase().includes(w)))
    .sort((a, b) => { const x = value(a), y = value(b); return (x < y ? -1 : x > y ? 1 : 0) * allSort.dir; });
  const count = (fn) => data.videos.filter(fn).length;
  lazyLists.videos = data.channels;
  const channels = [...new Set(data.videos.map((v) => v.channel).filter(Boolean))].sort();     // only those with videos
  const th = (key, name, cls = "") => `<th class="${cls}" tabindex="0" aria-sort="${allSort.key === key ? (allSort.dir > 0 ? "ascending" : "descending") : "none"}" onclick="allSortBy(${jsq(key)})">${name}${allSort.key === key ? (allSort.dir > 0 ? " ▴" : " ▾") : ""}</th>`;
  const state = (v) => v.published ? `<span class="pill hecho">subido</span> <span class="small muted">${esc(String(v.published.at || "").slice(0, 10))}</span>${v.published.url ? ` <a href="${safeUrl(v.published.url)}" target="_blank" rel="noopener">↗</a>` : ""}`
    : v.archived ? '<span class="pill">archivado</span>' : pill(v.lastError && v.status === "en cola" ? "reintento" : v.status);
  show(`<h1>Todos los vídeos</h1>
    <div class="hb mt-2"><div class="tools grow">
      <input type="search" aria-label="Buscar por nombre o título" placeholder="Buscar por nombre o título" value="${esc(f.q)}" oninput="allFilter.q=this.value;clearTimeout(window.allT);window.allT=setTimeout(allVideosPage,300)">
      <select class="w-auto" aria-label="Canal" onchange="allFilter.channel=this.value;allVideosPage()"><option value="">Todos los canales (${data.videos.length})</option>${[...channels, ...(count((v) => !v.channel) ? ["(sin canal)"] : [])].map((c) =>
        `<option value="${esc(c)}" ${f.channel === c ? "selected" : ""}>${esc(c)} (${count((v) => c === "(sin canal)" ? !v.channel : v.channel === c)})</option>`).join("")}</select>
      ${data.videos.some((v) => v.short) ? `<span class="seg">${[["", "Todo"], ["videos", "Vídeos"], ["shorts", "Shorts"]].map(([k, name]) => `<button class="${(f.kind || "") === k ? "on" : ""}" onclick="allFilter.kind=${jsq(k)};allVideosPage()">${name}</button>`).join("")}</span>` : ""}</div>
      <div class="tools mw0"><span class="seg">${["todos", "en marcha", "sin subir", "subidos", "archivados"].map((st) => `<button class="${f.state === st ? "on" : ""}" onclick="allFilter.state=${jsq(st)};allVideosPage()">${st} <span class="muted">${st === "todos" ? data.videos.length : count((v) => stateOf(v) === st)}</span></button>`).join("")}</span></div></div>
    <div class="small muted my-2">${list.length} vídeo(s). El desplegable de canal cambia dónde cuenta el vídeo (no se rehace).</div>
    <div class="card flush"><table class="vt"><thead><tr>${th("title", "Vídeo")}${th("channel", "Canal", "wide")}${th("updated", "Estado")}${th("minutes", "Dura", "r wide")}${th("cost", "API", "r wide")}</tr></thead>
      <tbody>${list.map((v) => `<tr><td class="t"><a href="#/video/${encodeURIComponent(v.slug)}">${esc(v.title || v.slug)}</a><div class="s">${esc(v.title ? v.slug : "")}</div></td>
        <td class="wide">${lazySelect("videos", v.channel || "(sin canal)", `class="sm w-auto" aria-label="Canal de ${esc(v.slug)}" onchange="post('/api/video/${encodeURIComponent(v.slug)}/channel', {channel: this.value}).then(allVideosPage).catch(oops)"`)}</td>
        <td>${state(v)}</td><td class="r wide">${v.minutes ? v.minutes + " min" : "—"}</td><td class="r wide">${v.costUsd ? v.costUsd + " $" : "—"}</td></tr>`).join("")
        || '<tr><td colspan="5" class="empty-row">Ninguno con estos filtros.</td></tr>'}</tbody></table></div>`);
}

let errFilter = "todos";
async function errorsPage() {
  const [e, o] = await Promise.all([api("/api/errors"), data && data.videos ? data : api("/api/overview")]);
  data = o;
  const done = o.videos.filter((v) => v.hasVideo).sort((a, b) => (b.updated || 0) - (a.updated || 0));
  const byVideo = Object.fromEntries(e.videos.map((v) => [v.slug, v]));
  const pending = done.filter((v) => !byVideo[v.slug]).length;
  const list = done.filter((v) => errFilter === "todos" || (errFilter === "sin revisar") === !byVideo[v.slug]);
  const maxReason = Math.max(1, ...e.reasons.map((r) => r.count));
  const acc = (r) => r.accuracy == null ? "—" : `<b class="${r.accuracy >= 90 ? "t-ok" : r.accuracy < 70 ? "t-bad" : ""}">${r.accuracy} %</b>`;
  const verdicts = (r) => `<span class="t-ok">${r.correcta}</span> · <span class="t-bad">${r.incorrecta}</span> · <span class="muted">${r.dudosa}</span>`;
  show(`<h1>Clips marcados</h1>
    <div class="small muted">Marca los clips de cada vídeo terminado (bien / mal / dudoso) y el programa aprende qué comprobaciones aflojar o apretar.</div>
    <div class="kpis">
      <div class="kpi"><div class="k">Clips bien</div><div class="v ${e.accuracy == null ? "" : e.accuracy >= 90 ? "ok" : e.accuracy < 70 ? "bad" : "warn"}">${e.accuracy == null ? "—" : e.accuracy + " %"}</div>
        <div class="d">${e.total.correcta} bien · ${e.total.incorrecta} mal · ${e.total.dudosa} dudosos</div></div>
      <div class="kpi"><div class="k">Vídeos revisados</div><div class="v">${e.videos.length} <small>/ ${done.length}</small></div>
        <div class="d">${pending ? `${pending} sin revisar` : "todos revisados"}</div></div>
      <div class="kpi"><div class="k">Fallo más común</div><div class="v txt">${e.reasons.length ? esc(e.reasons[0].name) : "—"}</div>
        <div class="d">${e.reasons.length ? `${e.reasons[0].count} clip(s)` : "sin clips marcados mal"}</div></div>
      <div class="kpi"><div class="k">Peor método</div><div class="v txt">${e.methods.length ? esc([...e.methods].sort((a, b) => a.accuracy - b.accuracy)[0].name) : "—"}</div>
        <div class="d">${e.methods.length ? `${[...e.methods].sort((a, b) => a.accuracy - b.accuracy)[0].accuracy} % de acierto` : "—"}</div></div>
    </div>
    ${e.tips.length ? `<div class="notice elf">${e.tips.map(esc).join("<br>")}</div>` : ""}
    <div class="hb"><h2>Vídeos terminados</h2>
      <span class="seg">${[["todos", `Todos <span class="muted">${done.length}</span>`], ["sin revisar", `Sin revisar <span class="muted">${pending}</span>`], ["revisados", `Revisados <span class="muted">${e.videos.length}</span>`]].map(([k, n]) =>
        `<button class="${k === errFilter ? "on" : ""}" onclick="errFilter=${jsq(k)};errorsPage()">${n}</button>`).join("")}</span></div>
    ${done.length ? `<div class="card flush"><table class="vt"><thead><tr><th>Vídeo</th><th class="wide">Canal</th><th class="wide">Clips bien · mal · dudosos</th><th class="r wide">Acierto</th><th></th></tr></thead>
      <tbody>${list.map((v) => { const r = byVideo[v.slug]; return `<tr><td class="t"><a href="#/video/${encodeURIComponent(v.slug)}">${esc(v.title || v.slug)}</a><div class="s">${esc(v.title ? v.slug : "")}<span class="ph"> · ${r ? `${verdicts(r)} · ${acc(r)}` : "sin revisar"}</span></div></td>
        <td class="wide"><span class="chan">${dot(v.channel, "sm")}${esc(v.channel || "—")}</span></td>
        <td class="wide">${r ? verdicts(r) : '<span class="muted">sin revisar</span>'}</td><td class="r wide">${r ? acc(r) : "—"}</td>
        <td class="acts t-r"><a class="btn sm ${r ? "" : "main"}" href="#/revisar/${encodeURIComponent(v.slug)}">${r ? "Clips" : "Revisar"}</a>
          <a class="btn sm" href="#/decisiones/${encodeURIComponent(v.slug)}" title="Planos donde el programa buscó otra cosa">Relleno</a></td></tr>`; }).join("")
        || '<tr><td colspan="5" class="empty-row">Ninguno con este filtro.</td></tr>'}</tbody></table></div>`
      : empty("film", "Aún no hay vídeos terminados.")}
    ${e.reasons.length || e.methods.length ? `<div class="grid2 mt-4">
      ${e.reasons.length ? `<div class="block"><div class="bh"><b>Por qué fallan los clips</b></div><div class="in">${e.reasons.map((r) => `<div class="row between nowrap small mt-2"><span>${esc(r.name)}</span><b>${r.count}</b></div>
        <div class="hbar bad"><i style="--v:${100 * r.count / maxReason}%"></i></div>`).join("")}</div></div>` : ""}
      ${e.methods.length ? `<div class="block"><div class="bh"><b>Acierto por cómo se encontró el clip</b></div><div class="scroll-x"><table class="vt"><thead><tr><th>Método</th><th class="r">Bien</th><th class="r">Mal</th><th class="r">Dudosos</th><th class="r">Acierto</th></tr></thead>
        <tbody>${[...e.methods].sort((a, b) => a.accuracy - b.accuracy).map((m) => `<tr><td>${esc(m.name)}</td><td class="r">${m.correcta}</td><td class="r">${m.incorrecta}</td><td class="r">${m.dudosa}</td><td class="r">${acc(m)}</td></tr>`).join("")}</tbody></table></div></div>` : ""}
    </div>` : ""}`);
}

// --- Calendario: días de publicación por canal y qué vídeo sale en cada uno --------------------------------------
// One grid, channels × days: a cell per slot, coloured by what it still needs, so the gaps are seen at a glance.
// The controls of a slot (another video, «ya está subido», unpin) are built only for the cell that is picked.
let calData = null, calPicked = "", calOnlyGaps = false, calRules = false;
const calKind = (s) => !s.video ? (s.past ? "none" : s.late ? "late" : "gap")
  : s.video.status === "subido" ? "up" : s.ok ? "ok" : s.late ? "late" : s.gap ? "need" : "work";
const CAL_KINDS = {gap: "hueco", late: "ya vas tarde", need: "le falta guion o voz", work: "en marcha", ok: "listo", up: "subido", none: "sin vídeo"};
async function calendarPage() {
  calData = await api("/api/agenda");
  drawCalendar();
}
window.calPick = (key) => { calPicked = calPicked === key ? "" : key; drawCalendar(); };
function drawCalendar() {
  if (!calData || location.hash !== "#/calendario") return;
  const one = (c) => !studioChannel || c === studioChannel;               // the studio's channel, if one is picked
  const a = studioChannel ? {...calData, plan: calData.plan.filter((s) => one(s.channel)), reserve: Object.fromEntries(Object.entries(calData.reserve).filter(([c]) => one(c))),
    settings: {...calData.settings, schedule: Object.fromEntries(Object.entries(calData.settings.schedule).filter(([c]) => one(c)))}} : calData;
  const st = a.settings, today = new Date().toISOString().slice(0, 10);
  const slots = {};
  a.plan.forEach((s) => slots[s.channel + "|" + s.date] = s);
  const dates = a.plan.map((s) => s.date).sort();
  const days = [];
  if (dates.length) for (let d = new Date((dates[0] < today ? dates[0] : today) + "T12:00:00"); d.toISOString().slice(0, 10) <= dates[dates.length - 1]; d.setDate(d.getDate() + 1))
    days.push(d.toISOString().slice(0, 10));
  const open = a.plan.filter((s) => !s.past && (s.gap || s.late));              // what is still missing, soonest first
  const week = new Date(today + "T12:00:00"); week.setDate(week.getDate() + 7);
  const soon = open.filter((s) => s.date < week.toISOString().slice(0, 10));
  const missing = (c) => open.some((s) => s.channel === c);
  const rows = Object.keys(st.schedule).filter((c) => a.plan.some((s) => s.channel === c) && (!calOnlyGaps || missing(c)));
  const need = (s) => s.late ? "ya vas tarde" : "antes del " + DAY(s.deadline.slice(0, 10)) + " " + s.deadline.slice(11);
  const said = (s) => `${s.channel}, ${DAY(s.date)} ${s.time}: ${s.video ? (s.video.title || s.video.slug) + ", " : ""}${CAL_KINDS[calKind(s)]}${s.pinned ? ", fijado" : ""}`;
  const head = days.map((d) => { const day = new Date(d + "T12:00:00"), n = day.getDay();
    return `<th scope="col" class="${d === today ? "today" : ""} ${n === 1 ? "wk" : ""}" title="${DAY(d)}"><span>${"DLMXJVS"[n]}</span><b>${day.getDate()}</b></th>`; }).join("");
  const cell = (c, d) => { const s = slots[c + "|" + d], n = new Date(d + "T12:00:00").getDay(), key = c + "|" + d;
    return `<td class="${n === 1 ? "wk" : ""} ${n === 0 || n === 6 ? "we" : ""}">${s ? `<button class="${calKind(s)} ${s.pinned ? "pin" : ""} ${s.past ? "past" : ""}"
      aria-pressed="${calPicked === key}" aria-label="${esc(said(s))}" title="${esc(said(s))}" onclick="calPick(${jsq(key)})"></button>` : ""}</td>`; };
  const grid = rows.length ? `<div class="card flush cal-wrap" role="region" aria-label="Calendario de publicación" tabindex="0"><table class="cal">
      <thead><tr><th scope="col" class="t-l">Canal</th><th scope="col" title="Vídeos de reserva (objetivo ${st.buffer})">Res.</th>${head}</tr></thead>
      <tbody>${rows.map((c) => { const n = a.reserve[c];
        return `<tr><th scope="row" title="${esc(c)}">${dot(c, "sm")} ${esc(c)}</th><td class="res ${n != null && n < st.buffer ? "t-bad" : "muted"}">${n ?? ""}</td>${days.map((d) => cell(c, d)).join("")}</tr>`; }).join("")}</tbody></table></div>
    <div class="legend">${Object.entries(CAL_KINDS).filter(([k]) => k !== "none").map(([k, name]) => `<span class="cal-key"><i class="${k}"></i>${name}</span>`).join("")}<span class="cal-key"><i class="ok pin"></i>fijado</span></div>`
    : calOnlyGaps && a.plan.length ? empty("check", "Ningún hueco", "Todos los días de publicación de estas cuatro semanas tienen vídeo.")
    : empty("calendar", "No hay días de publicación", "Márcalos abajo, en «Días de publicación».");
  // the picked slot: what it has, what it needs and what you can do with it
  const s = slots[calPicked];
  const free = (channel) => a.videos.filter((v) => v.channel === channel && v.status !== "subido");
  const detail = !s ? (open.length ? `<div class="card mt"><b>Próximos huecos</b> <span class="small muted">toca uno para ponerle vídeo</span>
        <div class="tools">${open.slice(0, 10).map((g) => `<button class="chip" onclick="calPick(${jsq(g.channel + "|" + g.date)})">${dot(g.channel, "sm")} ${esc(g.channel)} · <span class="${g.late ? "t-bad" : "muted"}">${DAY(g.date)}</span></button>`).join("")}
        ${open.length > 10 ? `<span class="small muted">y ${open.length - 10} más</span>` : ""}</div></div>` : "")
    : (() => { const v = s.video;
      return `<div class="cal-detail card" id="cal-detail"><div class="row between nowrap top"><div class="mw0"><b>${dot(s.channel)} ${esc(s.channel)}</b> <span class="muted">· ${DAY(s.date)}${s.date === today ? " · hoy" : ""} · ${esc(s.time)}</span>
          <div class="mt-1">${!v ? `<span class="pill error">hueco</span> <span class="small muted">${s.past ? "" : (s.late ? "ya vas tarde" : "guion y voz " + need(s))}</span>`
            : `<a href="#/video/${encodeURIComponent(v.slug)}">${esc(v.title || v.slug)}</a> ${pill(v.status === "subido" ? "hecho" : v.status)} ${v.status === "subido" ? '<span class="small muted">subido</span>' : ""}
              ${s.pinned ? `<span class="small muted">${icon("pin")} fijado</span>` : ""}
              ${s.gap && !s.past ? `<span class="small muted">${s.late ? "ya vas tarde" : "listo " + need(s)}</span>` : ""}`}</div></div>
          <button class="icon ghost" aria-label="Cerrar" onclick="calPick('')">${icon("x")}</button></div>
        <div class="tools">${v && v.status === "hecho" && s.date <= today ? `<button onclick="uploaded(${jsq(v.slug)})">Ya está subido</button>` : ""}
          ${s.pinned ? `<button onclick="pin(${jsq(v.slug)}, '')">Quitar fijado</button>` : ""}
          ${s.past ? "" : `<select class="w-auto" aria-label="Poner otro vídeo en este día" onchange="pin(this.value, ${jsq(s.date)})"><option value="">Poner otro…</option>${free(s.channel).map((x) =>
            `<option value="${esc(x.slug)}">${esc(x.slug)} (${esc(x.status)})</option>`).join("")}</select>`}</div></div>`; })();
  const publishing = Object.values(st.schedule).filter((r) => r.enabled).length;
  const rules = !calRules ? "" : `<div class="scroll-x"><table class="cal-rules"><thead><tr><th>Canal</th><th>Publica</th>${a.weekdays.map((d) => `<th class="t-c" title="${esc(d)}">${esc(d.slice(0, 1).toUpperCase())}</th>`).join("")}<th>Hora</th></tr></thead>
      <tbody>${Object.entries(st.schedule).map(([c, r]) => `<tr><td>${dot(c, "sm")} ${esc(c)}</td>
        <td><input type="checkbox" aria-label="${esc(c)}: publica en este canal" ${r.enabled ? "checked" : ""} onchange="rule(${jsq(c)}, {enabled: this.checked})"></td>
        ${a.weekdays.map((d, i) => `<td class="t-c"><input type="checkbox" aria-label="${esc(c)}: ${esc(d)}" ${r.days.includes(i) ? "checked" : ""} onchange="toggleDay(${jsq(c)}, ${i}, this.checked)"></td>`).join("")}
        <td><input type="time" class="sm w-auto" aria-label="${esc(c)}: hora" value="${esc(r.time)}" onchange="rule(${jsq(c)}, {time: this.value})"></td></tr>`).join("")}</tbody></table></div>`;
  window.agendaRules = st.schedule;
  paint($("#app"), `<div class="hb"><div><h1>Calendario</h1>
      <div class="small muted">Lo que sale cada día en cada canal, y los huecos que aún no tienen vídeo.</div></div>
      <div class="tools"><span class="seg"><button class="${calOnlyGaps ? "" : "on"}" aria-pressed="${!calOnlyGaps}" onclick="calOnlyGaps=false;drawCalendar()">Todos los canales</button><button
        class="${calOnlyGaps ? "on" : ""}" aria-pressed="${calOnlyGaps}" onclick="calOnlyGaps=true;drawCalendar()">Solo con huecos <span class="muted">${Object.keys(st.schedule).filter(missing).length}</span></button></span></div></div>
    <div class="kpis">
      <div class="kpi"><div class="k">Huecos · 7 días</div><div class="v ${soon.length ? "bad" : "ok"}">${soon.length}</div><div class="d">${open.length} en las cuatro semanas</div></div>
      <div class="kpi"><div class="k">Ya vas tarde</div><div class="v ${open.some((x) => x.late) ? "bad" : ""}">${open.filter((x) => x.late).length}</div><div class="d">pasó el margen de ${st.lead_hours} h</div></div>
      <div class="kpi"><div class="k">Listos para salir</div><div class="v">${a.plan.filter((x) => !x.past && x.ok).length}</div><div class="d">de ${a.plan.filter((x) => !x.past).length} publicaciones</div></div>
      <div class="kpi"><div class="k">Reserva</div><div class="v ${Object.values(a.reserve).some((n) => n < st.buffer) ? "warn" : "ok"}">${Object.values(a.reserve).filter((n) => n < st.buffer).length}</div>
        <div class="d">canales con menos de ${st.buffer} vídeos</div></div></div>
    ${grid}${detail}
    <details class="block" ${calRules ? "open" : ""} ontoggle="if(this.open!==calRules){calRules=this.open;drawCalendar()}"><summary><b>Días de publicación<span class="count">${publishing} de ${Object.keys(st.schedule).length} canales publican</span></b></summary>${rules}</details>
    ${window.partner ? "" : `<div class="card mt"><div class="three">
      ${field("Margen para tener guion y voz", `<input id="cal-lead" type="number" min="6" step="1" value="${st.lead_hours}" onchange="option({lead_hours: +this.value})">`, "Horas antes de publicar.", "cal-lead")}
      ${field("Vídeos de reserva por canal", `<input id="cal-buffer" type="number" min="0" step="1" value="${st.buffer}" onchange="option({buffer: +this.value})">`, "Aviso si hay menos.", "cal-buffer")}
      ${field("Hora del resumen de la mañana", `<input id="cal-morning" type="number" min="0" max="23" value="${st.morning_hour}" onchange="option({morning_hour: +this.value})">`, "Por Telegram.", "cal-morning")}</div></div>`}`);
}
window.pin = async (slug, date) => { if (!slug) return; await post("/api/agenda", {assign: slug, date}); calendarPage(); };
window.uploaded = async (slug) => { const url = await askText("Enlace del vídeo en YouTube (para seguir sus vistas; opcional):", "", {placeholder: "https://youtu.be/…", ok: "Marcar como subido"}); if (url === null) return;
  try { await post(`/api/video/${encodeURIComponent(slug)}/published`, {value: true, url}); } catch (e) { return toast("No se pudo marcar: " + e.message, "bad"); }
  calendarPage(); };
window.rule = async (channel, change) => { await post("/api/agenda", {channel, ...change}); calendarPage(); };
window.toggleDay = (channel, day, on) => { const days = new Set(window.agendaRules[channel].days); on ? days.add(day) : days.delete(day); rule(channel, {days: [...days]}); };
window.option = async (change) => { await post("/api/agenda", change); calendarPage(); };
// the arrows move between the cells of the grid
document.addEventListener("keydown", (e) => {
  const from = e.target.closest && e.target.closest(".cal button");
  const step = {ArrowLeft: [0, -1], ArrowRight: [0, 1], ArrowUp: [-1, 0], ArrowDown: [1, 0]}[e.key];
  if (!from || !step) return;
  e.preventDefault();
  const body = from.closest("tbody");
  for (let r = from.closest("tr").sectionRowIndex + step[0], c = from.parentNode.cellIndex + step[1]; body.rows[r] && body.rows[r].cells[c]; r += step[0], c += step[1]) {
    const next = body.rows[r].cells[c].querySelector("button");
    if (next) { next.focus(); break; }
  }
});

// --- Para subir: lo hecho y no subido, con todo lo que pide YouTube Studio (pipeline/organizar.py) ----------------
const copyTexts = [];
function copyBox(label, text, rows = 3) {
  let n = copyTexts.indexOf(text);                  // the same text keeps its number: a refresh changes nothing
  if (n < 0) n = copyTexts.push(text) - 1;
  const button = `<button class="sm" onclick="copyIt(${n}, this)">${icon("copy")}<span>Copiar</span></button>`;
  if (!label) return `<div class="row nowrap mt-2"><input readonly class="grow" aria-label="Texto para copiar" value="${esc(text)}">${button}</div>`;
  return `<div class="mt-4"><div class="row between mb-1"><b class="small">${esc(label)}</b>${button}</div>
    <textarea readonly class="fit" rows="${rows}" aria-label="${esc(label)}">${esc(text)}</textarea></div>`;
}
// the label is the button's last element, so its icon stays while the text changes
window.copyIt = async (n, button) => {
  const label = button.lastElementChild || button;
  try { await navigator.clipboard.writeText(copyTexts[n]); label.textContent = "Copiado ✓"; setTimeout(() => label.textContent = "Copiar", 1500); }
  catch (e) { label.textContent = "Selecciona y copia"; }
};
function checked(slug, step) { try { return localStorage.getItem(`subir:${slug}:${step}`) === "1"; } catch (e) { return false; } }
window.check = (slug, step, on) => { try { localStorage.setItem(`subir:${slug}:${step}`, on ? "1" : "0"); } catch (e) {} };
const UPLOAD_STEPS = [["video", "Vídeo subido"], ["title", "Título"], ["description", "Descripción"], ["thumb", "Miniatura"],
  ["subs", "Subtítulos"], ["tags", "Etiquetas"], ["schedule", "Programado a su hora"], ["comment", "Comentario fijado"],
  ["community", "Post de comunidad"], ["shorts", "Shorts"]];
let uploadChannel = (() => { try { return localStorage.getItem("subir:canal") || ""; } catch (e) { return ""; } })();
window.pickUploadChannel = (c) => { uploadChannel = c; try { localStorage.setItem("subir:canal", c); } catch (e) {} uploadPage(); };
let uploadOpenAll = false;
// «Descartar»: the videos marked to never upload (kept while the page refreshes; gone with what was discarded)
const uploadPicked = new Set();
function discardBar() {
  const bar = $("#discardbar");
  if (!bar) return;
  const n = uploadPicked.size;
  bar.querySelector(".n").textContent = n ? `${n} marcado${n === 1 ? "" : "s"}` : "Marca los vídeos que no vas a subir";
  bar.querySelector(".go").disabled = !n;
  bar.querySelector(".none").hidden = !n;
}
window.pickUpload = (slug, on) => { on ? uploadPicked.add(slug) : uploadPicked.delete(slug); discardBar(); };
window.pickAllUpload = (on) => {
  document.querySelectorAll("input.pick").forEach((box) => { box.checked = on; on ? uploadPicked.add(box.dataset.slug) : uploadPicked.delete(box.dataset.slug); });
  discardBar();
};
window.discardPicked = async () => {
  const slugs = [...uploadPicked];
  if (!slugs.length) return;
  if (!(await ask(`¿Descartar ${slugs.length} vídeo${slugs.length === 1 ? "" : "s"}? Se borran el vídeo final, los Shorts y todo lo que se descargó para hacerlo${slugs.length === 1 ? "" : "s"}; el guion queda en materiales/_descartados. No se puede deshacer.`, {ok: `Descartar ${slugs.length}`, danger: true}))) return;
  let r;
  try { r = await post("/api/upload/discard", {slugs}); } catch (e) { return toast("No se pudo descartar: " + e.message, "bad"); }
  r.discarded.forEach((slug) => uploadPicked.delete(slug));
  toast(`${r.discarded.length} descartado${r.discarded.length === 1 ? "" : "s"} · ${r.gb} GB liberados${r.skipped.length ? ` · ${r.skipped.length} no (se están haciendo ahora)` : ""}`, r.skipped.length ? "" : "ok");
  uploadPage();
};
window.uploadBody = (details, slug) => {
  const box = details.querySelector(".in"), make = (window.uploadBodies || {})[slug];
  if (details.open && make && !box.firstElementChild) fill(box, make());
};
async function uploadPage() {
  const r = await api("/api/upload");
  window.uploadBodies = {};
  const today = new Date().toISOString().slice(0, 10);
  show(`<h1>Para subir</h1>
    <div class="small muted">Vídeos terminados que aún no están en YouTube, por el día que les toca en el calendario.
      Copia cada parte en YouTube Studio, marca los pasos y al final pulsa «Ya está subido».</div>
    ${r.videos.length ? "" : empty("check", "No hay nada pendiente de subir.", 'Mira <a href="#/guiones">Guiones</a> para preparar los siguientes.')}
    ${r.compilations && r.compilations.length ? `<div class="card"><b>Compilaciones largas</b>
      <div class="small muted">Junta los mejores vídeos terminados de un canal en uno de 2-3 horas («3 HORAS de…»): mucho tiempo de visualización con trabajo ya hecho. Tarda ~30-60 min.</div>
      ${jobLine(r.compilationJob, "Montando la compilación")}
      <div class="row mt-3">${r.compilations.map((c) =>
        `<button onclick="makeCompilation(${jsq(c.channel)}, this)" ${r.compilationJob.running || c.videos < 3 ? "disabled" : ""} title="${esc(c.titles.join(" · "))}">${icon("film")} ${esc(c.channel)} (${c.videos} vídeos)</button>`).join("")}</div></div>` : ""}
    ${(() => { const chans = [...new Set(r.videos.map((v) => v.channel))].sort();
      return chans.length > 1 ? `<div class="tools mt-4">${["", ...chans].map((c) => `<button class="chip ${c === uploadChannel ? "on" : ""}" onclick="pickUploadChannel(${jsq(c)})">
        ${c ? `${dot(c)}${esc(c)} <span class="muted">${r.videos.filter((v) => v.channel === c).length}</span>` : "Todos"}</button>`).join("")}</div>` : ""; })()}
    ${!window.partner && r.videos.length ? `<div class="row between mt-4 discardbar" id="discardbar"><span class="small muted n"></span>
      <span class="row end"><button class="sm" onclick="pickAllUpload(true)">Marcar todos</button>
        <button class="sm none" onclick="pickAllUpload(false)" hidden>Desmarcar</button>
        <button class="sm b-bad go" onclick="discardPicked()" disabled>${icon("trash")} Descartar</button></span></div>` : ""}
    ${r.videos.filter((v) => !uploadChannel || v.channel === uploadChannel).map((v, i, list) => {
      const s = v.sections || {}, f = (p) => `/files/${encodeURIComponent(v.slug)}/${p.split("/").map(encodeURIComponent).join("/")}`;
      const when = v.date ? `${DAY(v.date)} · ${esc(v.time)}` : "sin día en el calendario";
      const late = v.date && v.date < today;
      const group = !v.date ? "Sin día en el calendario" : late ? "Atrasados" : v.date === today ? "Hoy" : DAY(v.date);
      const prev = i ? list[i - 1] : null;
      const prevGroup = !prev ? null : !prev.date ? "Sin día en el calendario" : prev.date < today ? "Atrasados" : prev.date === today ? "Hoy" : DAY(prev.date);
      const done = UPLOAD_STEPS.filter(([k]) => checked(v.slug, k)).length;
      const video = v.files.find((x) => !x.image && !x.still && /video|mp4/i.test(x.label + " " + x.path));
      return `${group !== prevGroup ? `<div class="daylabel ${late ? "late" : v.date === today ? "today" : ""}">${esc(group)}</div>` : ""}
      <details class="upl" ${i === 0 && !uploadOpenAll ? "open" : ""} ontoggle="uploadBody(this, ${jsq(v.slug)})"><summary>${window.partner ? "" : `<input type="checkbox" class="pick" data-slug="${esc(v.slug)}" aria-label="Marcar para descartar: ${esc(v.title || v.slug)}" ${uploadPicked.has(v.slug) ? "checked" : ""} onclick="event.stopPropagation()" onchange="pickUpload(this.dataset.slug, this.checked)">`}${dot(v.channel)}
        <div class="mw0"><b class="lg">${esc(v.title || v.slug)}</b>
          <div class="small muted">${esc(v.channel)} · ${esc(v.slug)}${v.minutes ? ` · ${v.minutes} min` : ""} · <span class="mini ok"><i style="--v:${Math.round(100 * done / UPLOAD_STEPS.length)}%"></i></span> ${done}/${UPLOAD_STEPS.length} pasos</div></div>
        <span class="row end"><span class="pill ${late ? "error" : "hecho"}">${late ? "tocaba " : ""}${when}</span>
          ${video ? `<a class="btn sm" href="${f(video.path)}" download onclick="event.stopPropagation()">${icon("download")} Vídeo${video.mb ? ` (${video.mb} MB)` : ""}</a>` : ""}</span></summary><div class="in">${
        // what is inside a closed video is built when it is opened (60 videos × their boxes and buttons was most of the page)
        (window.uploadBodies[v.slug] = () => `
        <div class="small mt-2"><a href="#/video/${encodeURIComponent(v.slug)}">Abrir la ficha del vídeo →</a></div>
        <div class="row gap-4 small mt-3 mb-3">${UPLOAD_STEPS.map(([k, name]) =>
          `<label class="check"><input type="checkbox"
            ${checked(v.slug, k) ? "checked" : ""} onchange="check(${jsq(v.slug)},${jsq(k)},this.checked)">${name}</label>`).join("")}</div>
        <div class="row">${v.files.filter((x) => !x.image && !x.still).map((x) =>
          `<a class="btn" href="${f(x.path)}" download>${icon("download")} ${esc(x.label)}${x.mb ? ` (${x.mb} MB)` : ""}</a>`).join("")}</div>
        ${v.files.some((x) => x.image) ? `<div class="thumbs mt-3">${v.files.filter((x) => x.image).map((x) =>
          `<a href="${f(x.path)}" download title="Descargar">${thumb(f(x.path), "", x.label)}</a>`).join("")}</div>` : ""}
        ${v.files.some((x) => x.still) ? `<div class="mt-4"><b class="small">Fotogramas para tu miniatura (1920×1080, clic para descargar)</b>
          <div class="thumbs mt-2">${v.files.filter((x) => x.still).map((x) =>
          `<a href="${f(x.path)}" download title="${esc(x.label)}">${thumb(f(x.path), "", x.label)}</a>`).join("")}</div></div>` : ""}
        ${s["IDEAS PARA LA MINIATURA"] ? copyBox("Ideas de texto para la miniatura", s["IDEAS PARA LA MINIATURA"], 3) : ""}
        ${v.titles.length ? `<div class="mt-4"><b class="small">Título (elige uno)</b>${v.titles.map((t) => copyBox("", t, 1)).join("")}</div>` : ""}
        ${s["DESCRIPCIÓN"] ? copyBox("Descripción (con capítulos y fuentes)", s["DESCRIPCIÓN"], 6) : ""}
        ${s["ETIQUETAS"] ? copyBox("Etiquetas", s["ETIQUETAS"], 2) : ""}
        ${s["COMENTARIO FIJADO"] ? copyBox("Comentario fijado (publícalo y fíjalo)", s["COMENTARIO FIJADO"], 2) : ""}
        ${s["POST DE COMUNIDAD"] ? copyBox("Post de comunidad (el día de la publicación)", s["POST DE COMUNIDAD"], 3) : ""}
        ${v.shortsText ? copyBox("Shorts (títulos y textos)", v.shortsText, 4) : ""}
        <div class="actions"><button class="main" onclick="doneUpload(${jsq(v.slug)})">Ya está subido</button></div>`) && i === 0 && !uploadOpenAll ? window.uploadBodies[v.slug]() : ""}</div></details>`;
    }).join("")}`);
  window.makeCompilation = async (channel, button) => {
    if (!(await ask(`¿Montar una compilación larga con los mejores vídeos de ${channel}? Saldrá aquí cuando esté (30-60 min).`, {ok: "Montarla"}))) return;
    button.disabled = true; await post("/api/compilations", {channel}); uploadPage();
  };
  // a mark on a video that is no longer here (uploaded, discarded) goes
  for (const slug of [...uploadPicked]) if (!r.videos.some((v) => v.slug === slug)) uploadPicked.delete(slug);
  discardBar();
  if (r.compilationJob && r.compilationJob.running) schedule(uploadPage, 10000);
  window.doneUpload = async (slug) => {
    const url = await askText("Enlace del vídeo en YouTube (para seguir sus vistas a las 48 h y 7 días; opcional):", "", {placeholder: "https://youtu.be/…", ok: "Marcar como subido"});
    if (url === null) return;
    try { await post(`/api/video/${encodeURIComponent(slug)}/published`, {value: true, url}); } catch (e) { return toast("No se pudo marcar: " + e.message, "bad"); }
    uploadPage();
  };
}

// --- Guiones: qué días del calendario siguen sin vídeo, ideas y borrador ----------------------------------------
async function scriptsPage(days = 14) {
  const r = {...await api(`/api/scripts?days=${days}`)};             // a copy: the channel filter below must not touch the cached answer
  data = data || await api("/api/overview");            // the formats of the drafts (the page can be the first one opened)
  if (studioChannel) r.channels = r.channels.filter((c) => c.channel === studioChannel);   // the studio's channel, if one is picked
  const total = r.channels.reduce((n, c) => n + c.missing, 0);
  window.scriptIdeas = {};
  show(`<h1>Guiones</h1>
    <div class="row between nowrap top mb-3"><div class="small muted grow">Los días de tu calendario que aún no tienen vídeo.
      Elige una idea, pide un borrador y revísalo: al crearlo, la voz y los capítulos se hacen solos.</div>
      <select class="w-auto" aria-label="Días" onchange="scriptsPage(+this.value)">${[7, 14, 30].map((d) => `<option value="${d}" ${d === days ? "selected" : ""}>${d} días</option>`).join("")}</select></div>
    <div class="notice ${total ? "" : "ok"}">${total ? `Te faltan <b>${total}</b> guion(es) para los próximos ${days} días.` : `Los próximos ${days} días están cubiertos.`}
      ${r.channels.length ? "" : ' Pon los días de publicación de cada canal en <a href="#/calendario">Calendario</a>.'}</div>
    ${r.channels.map((c) => `<div class="card">
      <div class="row between"><b class="lg">${esc(c.channel)}</b>
        <span class="pill ${c.missing ? "error" : "hecho"}">${c.missing ? `faltan ${c.missing}` : "cubierto"} · ${c.ready} en marcha o hechos</span></div>
      ${c.winners && c.winners.length ? `<div class="cand">
        <b class="small">Lo que mejor te funciona en ${esc(c.channel)}</b>${c.winners.map((w) => `<div class="media mt-3">${w.thumbnail ? thumb(w.thumbnail, "", "") : ""}
            <div><div class="small">${esc(w.title)}</div><div class="small muted">${kfmt(w.views)} visitas${w.vsChannel ? ` · ${times(w.vsChannel)} tu media` : ""}${w.format ? ` · formato ${esc(w.format)}` : ""}</div>
          <button class="sm mt-2" onclick="moreLike(${jsq(w.slug)}, ${jsq(c.channel)}, this)">${icon("bulb")} Más como este</button></div></div>`).join("")}
        <div id="similar-${esc(c.channel)}"></div></div>` : ""}
      ${c.empty.length ? `<div class="small cand"><b>Días sin vídeo</b><div class="datechips">${c.empty.map((x) =>
        `<span class="datechip"><b>${DAY(x.date)} · ${esc(x.time)}</b><span>guion antes del ${DAY(x.deadline.slice(0, 10))}, ${esc(x.deadline.slice(11))}</span></span>`).join("")}</div></div>` : ""}
      ${c.noScript.length ? `<div class="small mt-2"><b>Vídeos sin guion:</b> ${c.noScript.map((x) => `<a href="#/video/${encodeURIComponent(x.slug)}">${esc(x.slug)}</a> (${DAY(x.date)})`).join(", ")}</div>` : ""}
      ${c.missing ? `<div class="cand"><b class="small">Ideas para ${esc(c.channel)}</b>
        ${c.ideas.length ? `<div>${c.ideas.map((i) => { const id = `${c.channel}:${i.id}`; window.scriptIdeas[id] = {channel: c.channel, idea: {...(i.idea || {}), title: i.title, note: i.note}};
          return `<div class="rowline row between"><div><div>${esc(i.title)}</div>
            ${i.note ? `<div class="small muted">${esc(i.note)}</div>` : ""}</div>
            <div class="row"><button class="sm" onclick="draftFrom(${jsq(id)}, this)">${icon("pen")} Borrador de guion</button><button class="sm" onclick="writeOwn(${jsq(id)})">Lo escribo yo</button></div></div>`; }).join("")}</div>`
          : `<div class="small muted mt-1">No hay ideas para este canal: añádelas en <a href="#/tablero">Tablero</a> o búscalas en <a href="#/competencia">Competencia</a>.</div>`}
        <div class="row mt-3"><label class="small muted n4" for="fmt-${esc(c.channel)}">Formato del borrador:</label>
          <select id="fmt-${esc(c.channel)}" class="w-auto"><option value="">— el del canal —</option>
          ${(data.formats || []).map((f) => `<option ${f === "caso-real" ? "" : ""}>${esc(f)}</option>`).join("")}</select></div>
        <div class="row nowrap mt-2"><input id="quick-${esc(c.channel)}" class="grow" aria-label="Idea rápida para ${esc(c.channel)}" placeholder="Idea rápida: un título…">
          <button onclick="quickDraft(${jsq(c.channel)}, this)">${icon("pen")} Borrador</button></div></div>` : ""}
    </div>`).join("")}`);
  const toNew = (channel, idea, draft) => {
    const pre = {channel, idea: {...idea, title: (draft && draft.title) || idea.title, format: (draft && draft.format) || idea.format || ""},
      script: draft ? draft.script : ""};
    try { sessionStorage.setItem("prefill", JSON.stringify(pre)); } catch (e) {}
    window.prefill = pre; location.hash = "#/nuevo";
  };
  const draft = async (channel, idea, button) => {
    button.disabled = true; const label = button.innerHTML; button.textContent = "Escribiendo… (~1 min)";
    try {
      const d = await post("/api/scripts/draft", {channel, idea});
      if (d.check) toast(`Borrador de ${d.words} palabras. Tiene ${d.check} dato(s) marcados [COMPROBAR]: revísalos antes de crear el vídeo.`);
      toNew(channel, idea, d);
    } catch (e) { oops(e); button.disabled = false; button.innerHTML = label; }
  };
  const withFormat = (channel, idea) => { const f = (document.getElementById(`fmt-${channel}`) || {}).value;
    return f ? {...idea, format: f} : idea; };
  window.moreLike = async (slug, channel, button) => {
    const label = button.innerHTML;
    button.disabled = true; button.textContent = "Pensando… (~20 s)";
    try {
      const r = await post("/api/scripts/similar", {slug});
      const box = document.getElementById(`similar-${channel}`);
      box.innerHTML = `<div class="small muted mt-3">Otros como «${esc(r.title)}»:</div>` + r.ideas.map((i, n) => {
        const id = `similar:${slug}:${n}`; window.scriptIdeas[id] = {channel, idea: {title: i.title, note: i.note, format: i.format}};
        return `<div class="rowline row between"><div><div>${esc(i.title)}</div>
          <div class="small muted">${esc(i.note)}</div></div><button class="sm" onclick="draftFrom(${jsq(id)}, this)">${icon("pen")} Borrador</button></div>`; }).join("");
      button.innerHTML = label;
    } catch (e) { oops(e); button.innerHTML = label; }
    button.disabled = false;
  };
  window.draftFrom = (id, button) => { const x = window.scriptIdeas[id]; draft(x.channel, withFormat(x.channel, x.idea), button); };
  window.writeOwn = (id) => { const x = window.scriptIdeas[id]; toNew(x.channel, x.idea, null); };
  window.quickDraft = (channel, button) => {
    const title = document.getElementById(`quick-${channel}`).value.trim();
    if (!title) return toast("Escribe el título de la idea", "bad");
    draft(channel, withFormat(channel, {title}), button);
  };
}

// --- Biblioteca: las buenas fuentes de cada persona y tema (pipeline/library.py) -------------------------------
async function libraryPage() {
  const r = await api("/api/library");
  const people = r.entities.filter((e) => e.kind === "person"), topics = r.entities.filter((e) => e.kind !== "person");
  const tile = (e) => `<a class="card click plain" href="#/biblioteca/${encodeURIComponent(e.key)}">
    <b>${esc(e.name)}</b>${e.cutout ? ' <span class="small muted">· recorte</span>' : ""}
    <div class="small muted">${e.videos} vídeo(s) · ${e.photos} foto(s) · usada en ${e.inVideos} vídeo(s)</div></a>`;
  const grid = (list) => `<div class="cards sm">${list.map(tile).join("")}</div>`;
  show(`<h1>Biblioteca</h1>
    <div class="small muted">Lo que ha funcionado de cada persona y tema. El próximo vídeo que hable de ellos parte de aquí
      (otros momentos de las mismas fuentes: nunca repite un fragmento). Se llena sola con cada vídeo terminado; «Correcta» en Errores sube una fuente.</div>
    <div class="tools"><input id="libfilter" type="search" aria-label="Buscar persona o tema" placeholder="Buscar persona o tema…" oninput="document.querySelectorAll('#libgrid a.card').forEach((a) => a.classList.toggle('hide', !a.textContent.toLowerCase().includes(this.value.toLowerCase())))"></div>
    <div id="libgrid">
      <h2>Personas (${people.length})</h2>${people.length ? grid(people) : empty("user", "Aún ninguna.")}
      <h2>Temas, empresas, lugares (${topics.length})</h2>${topics.length ? grid(topics) : empty("inbox", "Se llenan con los próximos vídeos terminados.")}
    </div>`);
}
async function libraryEntity(key) {
  const e = await api(`/api/library/${encodeURIComponent(key)}`);
  show(`<div class="small"><a href="#/biblioteca">← Biblioteca</a></div>
    <div class="hb mt-2"><h1>${esc(e.name)}</h1>
      <button onclick="libRemove(${jsq(key)}, null)">Borrar todo</button></div>
    <div class="small muted mb-3">${e.kind === "person" ? "Persona" : "Tema"} · ${e.sources.length} fuente(s). Quita las que no quieras volver a ver con «Quitar».</div>
    <div class="cards sm">${e.sources.map((x) => `<div class="card col">
      ${x.clips && x.clips.length ? `<video controls muted playsinline preload="none"
          poster="${x.preview ? `/api/library/${encodeURIComponent(key)}/preview?id=${encodeURIComponent(x.id)}` : ""}"
          src="/api/library/clip?file=${encodeURIComponent(x.clips[0].file)}"></video>
        <div class="small muted">${icon("film")} ${x.clips.length} clip(s) usados${x.clips.length > 1 ? ": " + x.clips.slice(1, 6).map((c, i) =>
          `<a href="/api/library/clip?file=${encodeURIComponent(c.file)}" target="_blank" title="${esc(c.text)}">${i + 2}</a>`).join(" ") : ""}
          · «${esc((x.clips[0].text || "").slice(0, 80))}» (${esc(x.clips[0].video)})</div>`
      : x.preview ? `<div title="miniaturas de todo el vídeo (aún sin clip guardado)">${thumb(`/api/library/${encodeURIComponent(key)}/preview?id=${encodeURIComponent(x.id)}`, "shot", "")}</div>` : ""}
      <div><a href="${safeUrl(x.url)}" target="_blank" rel="noopener">${esc(x.title || x.id)}</a>
        <div class="small muted">${esc(x.channel)} · ${x.kind === "videos" ? "vídeo" : "foto"}</div></div>
      ${x.used || x.approved || x.right ? `<div class="small row gap-4">${x.used ? `<span class="nw"><span class="t-ok">${icon("check")}</span> usada ${x.used}</span>` : ""}${x.approved ? `<span class="nw"><span class="t-ok">${icon("thumb")}</span> buena ${x.approved}</span>` : ""}${x.right ? `<span class="nw"><span class="t-warn">${icon("spark")}</span> correcta ${x.right}</span>` : ""}</div>` : ""}
      ${x.videos.length ? `<div class="small muted">${x.videos.map(esc).join(", ")}</div>` : ""}
      <div class="row"><button class="sm" onclick="libRemove(${jsq(key)}, ${jsq(x.id)})">Quitar</button></div></div>`).join("")}</div>`);
}
window.libRemove = async (key, id) => {
  if (!(await ask(id ? "¿Quitar esta fuente? No volverá a ofrecerse para este tema." : "¿Borrar toda la biblioteca de este tema?", {ok: id ? "Quitar" : "Borrar", danger: true}))) return;
  await post(`/api/library/${encodeURIComponent(key)}/remove`, id ? {id} : {});
  if (id) libraryEntity(key); else location.hash = "#/biblioteca";
};

// --- Tablero: de la idea al vídeo subido ---------------------------------------------------------------------------
async function boardPage() {
  const b = await api("/api/board"), names = {"idea": "Ideas", "falta voz": "Falta guion o voz", "en cola": "En cola", "hecho": "Hecho", "subido": "Subido"};
  window.boardIdeas = {};
  const card = (x) => {
    if (x.kind === "idea") {
      window.boardIdeas[x.id] = x;
      return `<div class="item"><b>${esc(x.title)}</b><div class="small muted">${esc(x.channel || "sin canal")}${x.date ? " · para el " + esc(DAY(x.date)) : ""}</div>
        ${x.note ? `<div class="small mt-1">${esc(String(x.note).slice(0, 160))}</div>` : ""}
        <div class="row mt-2"><button class="main sm" onclick="makeVideo(${jsq(x.id)})">Crear vídeo</button>
        <button class="sm" onclick="dropIdea(${jsq(x.id)})">Quitar</button></div></div>`;
    }
    return `<div class="item"><a href="#/video/${encodeURIComponent(x.slug)}"><b>${esc(x.title || x.slug)}</b></a>
      <div class="small muted">${esc(x.channel)} · ${esc(x.status)}${x.date ? " · sale el " + esc(DAY(x.date)) : x.published ? " · " + esc(x.published) : ""}</div></div>`;
  };
  show(`<h1>Tablero</h1>
    <div class="card"><div class="fset"><div class="legend">Nueva idea</div>
      <div class="three">
        ${field("Título", '<input id="bt">', "", "bt")}
        ${field("Canal", `<select id="bc"><option value="">canal…</option>${b.channels.map((c) => `<option>${esc(c)}</option>`).join("")}</select>`, "", "bc")}
        ${field('Para qué día <span class="opt">opcional</span>', '<input id="bd" type="date">', "", "bd")}</div>
      ${field('Notas <span class="opt">opcional</span>', '<input id="bn" placeholder="Ángulo, gancho, fuentes…">', "", "bn")}
      <div class="actions"><button class="main" onclick="addIdea()">Añadir idea</button></div></div></div>
    <div class="card"><b>Ideas que ya se pueden simular</b>
      <div class="small muted">Ideas de vídeo que los mundos del canal saben enseñar, una por día desde mañana, con su gancho y sus escenas.</div>
      <div class="row mt-3"><select id="tc" class="w-md" aria-label="Canal de simulación">${b.channels.filter((c) => (b.kinds || {})[c] === "simulacion").map((c) => `<option>${esc(c)}</option>`).join("")}</select>
      <button class="main" id="tbtn" onclick="topicIdeas()">Llenar 10 días</button> <button id="tbtn2" onclick="topicIdeas('y-si')" title="Serie «¿Y si…?»: un mundo, un dial, una pregunta">Serie «¿Y si…?»</button><span id="tmsg" class="small muted"></span></div></div>
    <div class="kanban mt-4">${Object.entries(b.columns).map(([k, all]) => [k, all.filter((x) => !studioChannel || !x.channel || x.channel === studioChannel)]).map(([k, items]) => `<div class="col"><h3>${names[k] || k} <span class="muted">${items.length}</span></h3>
      ${items.map(card).join("") || '<div class="small muted">—</div>'}</div>`).join("")}</div>`);
  window.addIdea = async () => { try { await post("/api/board/idea", {title: $("#bt").value, channel: $("#bc").value, date: $("#bd").value, note: $("#bn").value}); boardPage(); }
    catch (e) { oops(e); } };
  window.topicIdeas = async (serie) => { $("#tbtn").disabled = true; $("#tbtn2").disabled = true; $("#tmsg").textContent = "Pensando ideas… (~30 s)";
    try { const r = await post("/api/board/temas", {channel: $("#tc").value, serie: serie || ""}); $("#tmsg").textContent = `${r.added.length} ideas añadidas`; boardPage(); }
    catch (e) { $("#tmsg").textContent = e.message; $("#tbtn").disabled = false; $("#tbtn2").disabled = false; } };
  window.dropIdea = async (id) => { if (!(await ask("¿Quitar esta idea?", {ok: "Quitar", danger: true}))) return; await post("/api/board/idea", {delete: id}); boardPage(); };
  window.makeVideo = (id) => { const x = window.boardIdeas[id], idea = {...(x.idea || {}), title: x.title, ...(x.escenas ? {escenas: x.escenas} : {}), ...(x.hook && !(x.idea || {}).hook ? {hook: x.hook} : {})};
    try { sessionStorage.setItem("prefill", JSON.stringify({idea, channel: x.channel})); } catch (e) {}
    window.prefill = {idea, channel: x.channel}; location.hash = "#/nuevo"; };
}

// «Puntería»: the automatic reviewer's score of each video (flagged shots per 100 with a picture), per channel, oldest
// first — lower is better. One series per channel: columns in one hue, the details on hover and in the table under it.
async function punteriaPage() {
  const p = await api("/api/punteria");
  const P = p.problems || {};
  const name = (k) => esc(P[k] || k);
  const bars = (all) => {
    const videos = all.filter((v) => v.per100 != null);       // only the reviewed ones have a score
    if (!videos.length) return "";
    const max = Math.max(10, ...videos.map((v) => v.per100));
    const W = 640, H = 120, gap = 2, bw = Math.max(4, Math.min(28, (W - gap * videos.length) / Math.max(1, videos.length)));
    return `<svg class="pchart" viewBox="0 0 ${W} ${H + 18}" preserveAspectRatio="xMinYMid meet" role="img" aria-label="Marcados por cada 100 planos, vídeo a vídeo">
      <line x1="0" x2="${W}" y1="${H}" y2="${H}" stroke="var(--line)" stroke-width="1"/>
      ${videos.map((v, i) => { const h = Math.max(2, H * v.per100 / max), x = i * (bw + gap);
        return `<g class="pbar"><rect x="${x}" y="0" width="${bw}" height="${H}" fill="transparent"/>
          <path d="M${x} ${H}V${H - h + 4}q0-4 4-4h${Math.max(0, bw - 8)}q4 0 4 4V${H}z" fill="var(--work)"/>
          <title>${esc(v.slug)} · ${v.at} · ${v.per100} marcados por 100${v.asText != null ? ` · ${v.asText} en texto` : ""}</title></g>`; }).join("")}
      <text x="0" y="${H + 14}" class="ptick">${esc(videos[0].at.slice(0, 10))}</text>
      ${videos.length >= 4 ? `<text x="${videos.length * (bw + gap) - gap}" y="${H + 14}" class="ptick" text-anchor="end">${esc(videos[videos.length - 1].at.slice(0, 10))}</text>` : ""}</svg>`;
  };
  // objetivo-videos-referencia.md: our last video beside the channel's reference (referencias/canales/<canal>/)
  const reference = (c) => {
    if (!c.reference) return "";
    const o = c.ours || {}, r = c.reference;
    const row = (label, key, unit) => `<tr><td>${label}</td><td class="r">${o[key] ?? "—"}${o[key] != null ? unit : ""}</td>
      <td class="r">${r[key] ?? "—"}${r[key] != null ? unit : ""}</td></tr>`;
    return `<div class="tablewrap mt-2"><table class="small"><tr><th>Frente a la referencia</th>
      <th class="r">${esc(o.slug || "nuestro último")}</th><th class="r">${esc(r.file)}</th></tr>
      ${row("Segundos por corte", "cutSeconds", " s")}${row("1.ª imagen", "firstImage", " s")}
      ${row("Texto o vacío", "textShare", " %")}${row("En tarjeta sobre fondo", "cardShare", " %")}
      ${row("Rótulos por minuto", "labelsPerMinute", "")}</table></div>`;
  };
  show(`<h1>Puntería</h1>
    <div class="small muted">Lo que el revisor automático marca en cada vídeo: planos que no tienen que ver con la frase, otra persona,
      repetidos, huecos tapados… por cada 100 planos con imagen. <b>Cuanto más bajo, mejor.</b> «En texto»: planos que acabaron sin imagen
      (no cuentan como fallo, pero si suben, el vídeo enseña menos).</div>
    ${p.scored ? "" : `<div class="notice mt-3">Aún no hay notas del revisor (las medidas de pantalla salen igual, del montaje). Se calculan solas al montar cada vídeo con <code>revisor: {nota: true}</code>
      en config.local.yaml (1-2 céntimos por vídeo), o a mano: <code>python -m pipeline.revisor &lt;vídeo&gt;</code>.</div>`}
    ${(p.channels || []).map((c) => `<section class="card mt-3"><div class="hb"><h2>${esc(c.channel)}</h2>
        <span class="small">${c.recent != null ? `últimos 5: <b>${c.recent}</b> por 100${c.first != null && c.videos.length > 1 ? ` · el primero: ${c.first}` : ""}` : "sin notas del revisor"}</span></div>
      ${bars(c.videos)}
      ${reference(c)}
      <div class="tablewrap"><table class="small"><tr><th>Vídeo</th><th>Fecha</th><th class="r">Planos</th><th class="r">Por 100</th>
        <th class="r">En texto</th><th class="r" title="Parte del vídeo sin clip ni foto (pizarra, palabras o nada)">Texto o vacío</th>
        <th class="r" title="Parte del primer minuto (tras la apertura) sin clip ni foto">Texto 1.er min</th>
        <th class="r" title="Parte del vídeo bajo un gráfico a pantalla completa (mapa, gráfica)">Gráficos</th>
        <th class="r" title="Segundo del primer clip o foto tras la apertura">1.ª imagen</th>
        <th class="r" title="Fuentes distintas en pantalla por minuto">Fuentes/min</th>
        <th class="r" title="Sucesos clave (planner.cobertura): funciones encontradas / pedidas">Funciones</th><th>Lo más marcado</th></tr>
        ${[...c.videos].reverse().map((v) => { const top = Object.entries(v.counts).sort((a, b) => b[1] - a[1]).slice(0, 3);
          return `<tr><td><a href="#/video/${encodeURIComponent(v.slug)}">${esc(v.slug)}</a></td><td class="nw">${esc(v.at)}</td>
          <td class="r">${v.shots}</td><td class="r"><b>${v.per100 ?? "—"}</b></td><td class="r">${v.asText ?? "—"}</td>
          <td class="r ${v.textShare > 10 ? "t-bad" : ""}">${v.textShare != null ? v.textShare + " %" : "—"}</td>
          <td class="r ${v.textFirstMinute > 20 ? "t-bad" : ""}">${v.textFirstMinute != null ? v.textFirstMinute + " %" : "—"}</td>
          <td class="r">${v.graphicShare != null ? v.graphicShare + " %" : "—"}</td>
          <td class="r ${v.firstImage > 5 ? "t-bad" : ""}">${v.firstImage != null ? v.firstImage + " s" : "—"}</td>
          <td class="r">${v.sourcesPerMinute ?? "—"}</td><td class="r">${v.functions ?? "—"}</td>
          <td>${top.map(([k, n]) => `${name(k)} ${n}`).join(" · ") || "—"}${v.sentBack ? ` <span class="muted">(${v.sentBack} corregidos antes del render)</span>` : ""}</td></tr>`; }).join("")}
      </table></div></section>`).join("")}`);
}

// «Qué hacer ahora» (pipeline/recomendar.py): empezar, doblar, dejar o cambiar — each entry with its numbers, what it
// does not know and a button. Only what was measured is a recommendation.
async function queHacerPage() {
  const r = await api("/api/recomendaciones");
  const k = (n) => n == null ? "—" : n >= 1e6 ? `${(n / 1e6).toFixed(1)} M` : n >= 1e3 ? `${Math.round(n / 1e3)} mil` : String(n);
  const unknown = (list) => list && list.length ? `<div class="small muted">No se sabe: ${list.map(esc).join(" · ")}</div>` : "";
  const job = (name) => { const j = (r.jobs || {})[name] || {}; return j.running ? `<span class="small">midiendo…</span>`
    : j.failed ? `<span class="small t-bad">falló (mira out/_tareas/${name}.log)</span>` : ""; };
  const q = r.quota;
  const start = (r.start || []).map((e) => `<div class="card mt-2"><div class="hb"><b>${esc(e.topic || "")}</b>
      <span class="small">en ${esc(e.langName)} · <b>${e.score}</b>/10 · ${esc(e.verdict || "")}</span></div>
      <div class="small">Mediana de visitas de lo más visto del año: <b>${k(e.demand)}</b> · ${e.recent ?? "—"} vídeos el último mes
        · ${e.smallWins ?? 0} canales pequeños que ganan${e.gap ? ` · hueco x${e.gap} frente al idioma de origen` : ""}
        ${e.suggestions != null ? ` · ${e.suggestions} sugerencias del autocompletado` : ""}</div>
      <div class="small">${esc(e.fit || "")} · esfuerzo: ~${e.videosPerWeek} vídeos/semana${e.costPerVideo != null ? ` a ${e.costPerVideo} $ de API cada uno` : ""}
        ${e.income != null ? ` · ~${e.income} $ por vídeo típico (con tu RPM)` : ""}${e.formula ? ` · fórmula: ${esc(e.formula)}` : ""}</div>
      ${e.why ? `<div class="small muted">${esc(e.why)}</div>` : ""}${unknown(e.unknown)}
      <div class="small muted">medido el ${esc(e.measured || "?")}</div></div>`).join("") || `<div class="muted small mt-2">Aún no hay
      temas medidos con hueco. Mide uno abajo o espera al radar de mañana.</div>`;
  const dub = (r.dub || []).map((d) => `<tr><td><b>${esc(d.channel)}</b> → ${esc(d.lang)}</td><td class="r"><b>${d.score}</b></td>
      <td>${esc(d.verdict || "")}${d.gap ? ` · x${d.gap}` : ""}</td><td class="r">${k(d.demand)}</td><td class="r">${d.readyCount}</td>
      <td class="r">${d.cost} $</td><td title="${esc(d.dependencyWhy || "")}">${esc(d.dependency)}</td></tr>`).join("");
  const checks = (r.dubChecks || []).map((c) => `<li>${esc(c.channel)} → ${esc(c.lang)} (${esc(c.dubbedChannel || "")}):
      ${esc(c.check || "")}${c.dubbedRatio != null ? ` · saca ${Math.round(c.dubbedRatio * 100)} % de las visitas del original` : ""}</li>`).join("");
  const leave = (r.leave || []).map((l) => `<div class="card mt-2"><b>${esc(l.channel)}</b>
      <div class="small">${l.reasons.map(esc).join(" · ")}</div>${unknown(l.unknown)}
      <a class="small" href="#/canal">Ver Mi canal →</a></div>`).join("") || `<div class="muted small mt-2">Ningún canal propio lo pide.</div>`;
  const learned = (r.learned || []).map((x) => `<tr><td>${esc(x.kind)} · ${esc(x.topic || x.channel || "")} → ${esc(x.lang || "")}</td>
      <td>${esc(x.date)}</td><td class="r">${k(x.predicted)}</td><td class="r">${k(x.real && x.real.median)}</td><td>${esc(x.verdict)}</td></tr>`).join("");
  show(`<h1>Qué hacer ahora</h1>
    <div class="small muted">${esc(r.signsNote || "")}${r.rpmSet ? "" : " Sin tu tabla de RPM (radar.rpm) no se calcula lo que se gana."}</div>
    ${q ? `<div class="small mt-2">Cuota de hoy para medir idiomas: ${q.unitsLeft} unidades (tope ${q.cap}, siempre quedan ${q.reserve} para la cola)
      → caben <b>${q.topicsToday}</b> tema(s) más en ${(r.languages || []).length} idiomas.</div>` : `<div class="small muted mt-2">Sin claves de la API: no se puede medir.</div>`}
    <section class="mt-3"><div class="hb"><h2>Empezar</h2>${job("huecos-idiomas")}</div>${start}
      <div class="row mt-2"><input id="qhTopic" placeholder="Un tema, p. ej. «isla de las serpientes»" style="flex:1">
        <button onclick="post('/api/recomendaciones/idiomas',{topic:document.getElementById('qhTopic').value}).then(()=>queHacerPage())">Medir en todos los idiomas</button></div></section>
    <section class="mt-3"><div class="hb"><h2>Doblar</h2><span>${job("doblar")}
      <button onclick="post('/api/recomendaciones/doblar').then(()=>queHacerPage())">Medir otra vez</button></span></div>
      ${dub ? `<div class="tablewrap"><table class="small"><tr><th>Canal → idioma</th><th class="r">Nota</th><th>Hueco</th>
        <th class="r">Mediana allí</th><th class="r">Vídeos listos</th><th class="r">Coste</th><th>Material</th></tr>${dub}</table></div>`
        : `<div class="muted small mt-2">Sin medir todavía: dale a «Medir otra vez».</div>`}
      ${checks ? `<div class="small mt-2"><b>Comprobación con los canales ya doblados</b><ul>${checks}</ul></div>` : ""}
      ${(r.dubWaiting || []).length ? `<div class="small muted">Sin medir: ${r.dubWaiting.map(esc).join(" · ")}</div>` : ""}</section>
    <section class="mt-3"><h2>Dejar o cambiar</h2>${leave}</section>
    <section class="mt-3"><div class="hb"><h2>Canal desde 5-8 vídeos de referencia</h2>${job("formula")} ${job("formula-montaje")}</div>
      <div class="small muted">Se replica la fórmula (estructura, ritmo, tipo de imagen por frase), nunca el guion, los títulos ni los clips de un vídeo.</div>
      <textarea id="fxLinks" rows="4" style="width:100%" placeholder="Pega de 5 a 8 enlaces de YouTube del mismo nicho"></textarea>
      <div class="row"><input id="fxNiche" placeholder="Nombre del nicho" style="flex:1">
        <button onclick="post('/api/formula/analizar',{links:document.getElementById('fxLinks').value,niche:document.getElementById('fxNiche').value}).then(()=>queHacerPage())">Sacar la fórmula</button></div>
      ${(r.formulas || []).map(formulaCard).join("")}</section>
    ${learned ? `<section class="mt-3"><h2>¿Acertó la nota?</h2><div class="small muted">A los 30 días y 10 vídeos del canal empezado o doblado.</div>
      <div class="tablewrap"><table class="small"><tr><th>Recomendación</th><th>Fecha</th><th class="r">Previsto</th><th class="r">Real</th><th></th></tr>${learned}</table></div></section>` : ""}`);
}

function formulaCard(f) {
  const m = f.measured || {}, mo = m.montage, it = f.interpreted || {};
  const vids = (f.videos || []).map((v) => `<tr><td>${esc(v.name || "")}</td><td class="r">${v.ratio != null ? v.ratio + "x" : "—"}</td>
    <td class="r">${v.wpm ?? "—"}</td><td class="r">${Math.round((v.duration || 0) / 60)} min</td>
    <td class="r">${v.montage ? v.montage.cutSeconds + " s" : "—"}</td><td class="r">${v.montage ? v.montage.cardShare + " %" : "—"}</td></tr>`).join("");
  const pilot = f.pilot ? `<div class="small mt-2"><b>Piloto ${esc(f.pilot.slug)}</b>${f.pilot.seen ? " · visto" : ""}<table class="small">
    ${(f.pilot.table || []).map((p) => `<tr><td>${esc(p.name)}</td><td class="r">${p.cutSeconds ?? "—"} s/corte</td><td class="r">${p.firstImage ?? "—"} s</td>
    <td class="r">${p.textShare ?? "—"} % texto</td><td class="r">${p.cardShare ?? "—"} % tarjeta</td></tr>`).join("")}</table>
    ${f.pilot.seen ? "" : `<button onclick="post('/api/formula/visto',{key:${jsq(f.key)}}).then(()=>queHacerPage())">Lo he visto: puede entrar en el piloto automático</button>`}</div>` : "";
  return `<div class="card mt-2"><div class="hb"><b>${esc(f.niche || f.key)}</b><span class="small">${esc(f.date || "")}${f.channel ? ` · canal ${esc(f.channel)}` : ""}</span></div>
    <div class="small"><b>Medido</b>: ${esc(f.summary || "")} · títulos: ${(m.titleTraits || []).map(esc).join(", ") || "sin rasgo común"}
      · visitas ${m.ratio ?? "—"}x lo normal de su canal${mo ? ` · ${mo.firstImage} s hasta la 1.ª imagen · ${mo.textShare} % texto · ${mo.cardShare} % tarjeta` : ""}</div>
    <div class="small"><b>Interpretado por el modelo</b>: ${it.blocks ?? "—"} bloques · una promesa cada ${it.promisesEverySeconds ?? "—"} s
      · frases: ${Object.entries(it.sentenceKinds || {}).map(([k, v]) => `${esc(k)} ${v} %`).join(", ") || "—"}</div>
    ${(f.lonely || []).length ? `<div class="small muted">Solo en un vídeo (no es fórmula): ${f.lonely.map(esc).join(" · ")}</div>` : ""}
    ${(f.sources || []).length ? `<div class="small">Acreditan: ${f.sources.map(esc).join(", ")}</div>` : ""}
    <div class="tablewrap"><table class="small"><tr><th>Referencia</th><th class="r">Visitas/normal</th><th class="r">Pal./min</th><th class="r">Dura</th><th class="r">Corte</th><th class="r">Tarjeta</th></tr>${vids}</table></div>
    <div class="row mt-2">${mo ? "" : `<button onclick="formulaMontage(${jsq(f.key)})">Medir el montaje (~${f.montageMB} MB por el proxy)</button>`}
      ${f.channel ? `<input id="fxPilot-${esc(f.key)}" placeholder="vídeo piloto ya montado"><button onclick="post('/api/formula/piloto',{key:${jsq(f.key)},slug:document.getElementById('fxPilot-${esc(f.key)}').value}).then(()=>queHacerPage())">Medir el piloto</button>`
        : `<input id="fxName-${esc(f.key)}" placeholder="nombre del canal nuevo"><button onclick="post('/api/formula/crear',{key:${jsq(f.key)},name:document.getElementById('fxName-${esc(f.key)}').value}).then(()=>queHacerPage())">Crear canal</button>`}</div>${pilot}</div>`;
}

async function formulaMontage(key) {
  const asked = await post("/api/formula/montaje", {key});
  if (asked.needsConfirmation && !confirm(asked.message)) return;
  await post("/api/formula/montaje", {key, confirm: true});
  queHacerPage();
}

// «Material primero» (pipeline/expediente.py): first the real material of the topic is found and read, then the
// script is written from it. The list, a new one, and each video's case file.
async function materialPage() {
  const r = await api("/api/material-primero");
  const rows = (r.videos || []).map((v) => `<tr><td><a href="#/material/${encodeURIComponent(v.slug)}">${esc(v.title)}</a></td>
    <td>${esc(v.kind)}</td><td class="r">${v.count}</td><td>${v.expediente ? "expediente listo" : "investigando…"}${v.bloques ? " · guion por bloques" : ""}</td></tr>`).join("");
  show(`<h1>Material primero</h1>
    <div class="small muted">Primero se busca y se lee el material real del tema (fuentes, lo que dicen, quién habla); después se escribe
      el guion con lo encontrado. No baja vídeos: solo subtítulos.</div>
    <div class="card mt-3"><b>Nuevo</b>
      <input id="mfTitle" placeholder="Título, p. ej. «Top 5 persecuciones policiales más largas»" style="width:100%">
      <div class="row mt-2"><select id="mfKind"><option value="top">Top</option><option value="noticia">Noticia</option><option value="documental">Documental</option></select>
        <input id="mfCount" type="number" value="5" min="1" max="10" style="width:5em" title="puestos o partes">
        <input id="mfMinutes" type="number" value="6" min="2" max="30" style="width:5em" title="minutos">
        <select id="mfChannel"><option value="">sin canal</option>${(r.channels || []).map((c) => `<option>${esc(c)}</option>`).join("")}</select></div>
      <textarea id="mfLinks" rows="3" style="width:100%" placeholder="Opcional: un enlace de YouTube por puesto, en orden"></textarea>
      <button onclick="materialNew()">Investigar</button></div>
    ${rows ? `<div class="tablewrap mt-3"><table class="small"><tr><th>Vídeo</th><th>Tipo</th><th class="r">Puestos</th><th>Estado</th></tr>${rows}</table></div>` : ""}`);
  let pre = null;                            // coming from «Desde un título»: its title and links
  try { pre = JSON.parse(sessionStorage.getItem("materialPrefill") || "null"); sessionStorage.removeItem("materialPrefill"); } catch (e) {}
  if (pre) {
    document.getElementById("mfTitle").value = pre.title || "";
    document.getElementById("mfLinks").value = (pre.links || []).join("\n");
    if (pre.channel) document.getElementById("mfChannel").value = pre.channel;
  }
}

async function materialNew() {
  const v = (id) => document.getElementById(id).value;
  const res = await post("/api/material-primero/nuevo", {title: v("mfTitle"), kind: v("mfKind"), count: +v("mfCount"),
    minutes: +v("mfMinutes"), channel: v("mfChannel"), links: v("mfLinks").split(/\s+/).filter(Boolean)});
  location.hash = `#/material/${encodeURIComponent(res.slug)}`;
}

async function materialVideoPage(slug) {
  const r = await api(`/api/material-primero/${encodeURIComponent(slug)}`);
  const e = r.expediente, jobs = r.jobs || {}, st = r.state || {};
  const running = (jobs.expediente || {}).running;
  const STEP = {expediente: "investigar", bloques: "escribir el guion por bloques", montar: "montar"};
  const stepNote = !st.step ? "" : st.status === "pendiente" ? `<div class="notice mt-2">En cola para ${STEP[st.step]}${r.watcher ? "" : " (la cola del estudio lo empieza ahora)"}: la página se actualiza al recargar.</div>`
    : st.status === "haciendo" ? `<div class="notice mt-2">${st.step === "montar" ? "Montando… (bajar, comprobar, voz, render: puede tardar una hora)" : st.step === "bloques" ? "Escribiendo el guion por bloques…" : "Investigando… (recarga en un rato)"}</div>`
    : st.status === "interrumpido" ? `<div class="notice mt-2">Se cortó un reinicio mientras se hacía (${STEP[st.step]}): la cola lo retoma sola.</div>`
    : st.status === "error" ? `<div class="notice mt-2 t-bad">No se pudo ${STEP[st.step]}: ${esc(st.error || "falló")}</div>` : "";
  const t = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  const who = (sp) => !sp ? "" : `<b>${esc(sp.name || "")}</b>${sp.name ? " · " : ""}${esc(sp.role)} <span class="muted">(${esc(sp.evidence || "")},
    seguridad ${Math.round((sp.confidence || 0) * 100)} %)</span>${sp.droppedName ? ` <span class="t-bad" title="El modelo dio este nombre pero no está escrito ni dicho en la fuente: no saldrá">· nombre descartado: ${esc(sp.droppedName)}</span>` : ""}`;
  let segN = 0;                                    // the same ids as the blocks (t1, t2… in this order)
  const seg = (src, s) => `<tr><td class="nw muted">t${++segN}</td><td class="nw"><a href="${safeUrl(src.url)}&t=${Math.floor(s.start)}" target="_blank">${t(s.start)}-${t(s.end)}</a></td>
    <td>${esc(s.type)}</td><td>${esc(s.seen || "")}${s.fact ? `<div><b>dato:</b> ${esc(s.fact)}</div>` : ""}</td>
    <td>${s.said ? `«${esc(s.said.slice(0, 220))}${s.said.length > 220 ? "…" : ""}»` : ""}<div class="small">${who(s.speaker)}</div></td></tr>`;
  const items = !e ? "" : e.items.map((it) => `<section class="card mt-3"><div class="hb"><h2>${it.n}. ${esc(it.name)}</h2>
      <span class="small muted">${esc(it.whereWhen || "")}</span></div>
      ${it.sources.map((src) => `<div class="mt-2"><b><a href="${safeUrl(src.url)}" target="_blank">${esc(src.title || src.id)}</a></b>
        <span class="small"> · ${esc(src.channel || "")} · ${esc(src.kind || "")} · ${Math.round((src.duration || 0) / 60)} min
        · subtítulos: ${esc(src.subtitles || "no")}${src.eventMatch != null ? ` · de este suceso: ${Math.round(src.eventMatch * 100)} %` : ""}</span>
        ${src.note ? `<div class="small muted">${esc(src.note)}</div>` : ""}
        ${src.segments.length ? `<div class="tablewrap"><table class="small">${src.segments.map((s) => seg(src, s)).join("")}</table></div>` : ""}</div>`).join("")
      || `<div class="small muted">Ninguna fuente encontrada.</div>`}</section>`).join("");
  const sum = e ? e.summary.items.map((s) => `<tr><td>${s.n}. ${esc(s.name)}</td><td class="r">${s.sources}</td><td class="r">${s.statements}</td>
    <td class="r">${s.named}</td><td class="r">${s.footageSeconds} s</td><td class="r">${s.facts}</td></tr>`).join("") : "";
  show(`<h1>${esc(e ? e.title : slug)}</h1>
    <div class="row"><a href="#/material">← Material primero</a>
      <button onclick="post('/api/material-primero/${encodeURIComponent(slug)}/investigar').then(()=>materialVideoPage(${jsq(slug)}))">Investigar otra vez</button>
      ${e ? `<button onclick="post('/api/material-primero/${encodeURIComponent(slug)}/bloques').then(()=>materialVideoPage(${jsq(slug)}))">Escribir el guion por bloques</button>` : ""}</div>
    ${stepNote}
    ${e ? `<div class="tablewrap mt-3"><table class="small"><tr><th>Puesto</th><th class="r">Fuentes</th><th class="r">Declaraciones</th>
      <th class="r">…con nombre de la fuente</th><th class="r">Metraje</th><th class="r">Datos</th></tr>${sum}</table></div>
      ${e.summary.weak.length ? `<div class="small t-bad">Poco material: ${e.summary.weak.map(esc).join(", ")}</div>` : ""}
      ${(e.notes || []).length ? `<div class="small muted">${e.notes.map(esc).join(" · ")}</div>` : ""}
      <div class="small muted">Unidades de API: ${e.apiUnits}</div>` : (running ? "" : `<div class="muted mt-2">Aún no hay expediente.</div>`)}
    ${r.montaje ? `<div class="card mt-3"><b>Montado</b>: ${r.montaje.seconds} s · ${r.montaje.clips} tramos · gancho de ${r.montaje.hookCuts} cortes
      · declaraciones comprobadas: ${Object.values(r.montaje.statementsChecked || {}).filter((v) => v >= 0.55).length} de ${Object.keys(r.montaje.statementsChecked || {}).length}
      ${r.hasVideo ? ` · <a href="#/video/${encodeURIComponent(slug)}">ver el vídeo</a>` : ""}</div>` : ""}
    ${typeof bloquesView === "function" && r.bloques ? bloquesView(slug, r.bloques) : ""}
    ${items}`);
}

// The script by blocks (pipeline/bloques.py), seen and edited before any money goes to voice and downloads.
function bloquesView(slug, b) {
  const e = b.estimate || {};
  const label = {narrador: "Narrador", declaracion: "Declaración", secuencia: "Secuencia", tarjeta: "Tarjeta"};
  const act = (i, action) => `post('/api/material-primero/${encodeURIComponent(slug)}/bloque',{position:${i},action:'${action}'${action === "cambiar" ? `,ref:prompt('Id del tramo de la otra declaración (t1, t2…)')` : ""}}).then(()=>materialVideoPage('${esc(slug)}'))`;
  const body = (x) => x.type === "narrador" ? `${esc(x.text)} ${x.refs.length ? `<span class="muted">[${x.refs.map(esc).join(", ")}]</span>` : `<span class="muted">(conecta)</span>`}`
    : x.type === "tarjeta" ? `<b>${x.number != null ? `#${x.number} ` : ""}${esc(x.title || "")}</b>`
    : `<a href="${safeUrl(x.url)}&t=${Math.floor(x.start)}" target="_blank">${esc(x.channel || x.source)} ${Math.floor(x.start)}-${Math.floor(x.end)} s</a>`
      + (x.type === "declaracion" ? ` · <b>${esc(x.speaker || "")}</b>${x.speaker ? " · " : ""}${esc(x.role)}: «${esc(x.said)}»${x.translation ? `<div class="muted">${esc(x.translation)}</div>` : ""}` : "");
  return `<section class="card mt-3"><div class="hb"><h2>Guion por bloques</h2><span class="small">${e.minutes} min · voz ajena ${Math.round((e.otherVoiceShare || 0) * 100)} %
      · ${e.clips} tramos a bajar: <b>~${e.downloadMB} MB por el proxy</b></span></div>
    ${b.criterion ? `<div class="small">Orden: ${esc(b.criterion)}</div>` : ""}
    ${(b.notes || []).length ? `<div class="small t-bad">${b.notes.map(esc).join(" · ")}</div>` : ""}
    <div class="row mt-2"><button class="main" onclick="if(confirm('Va a bajar unos ${e.downloadMB} MB por el proxy y a gastar en la voz del narrador. ¿Seguimos?'))post('/api/material-primero/${encodeURIComponent(slug)}/montar',{confirm:true}).then(()=>materialVideoPage(${jsq(slug)}))">Montar el vídeo</button>
      <span class="small muted">Baja los tramos, comprueba cada declaración, pone la voz al narrador, monta el gancho y renderiza.</span></div>
    <div class="tablewrap"><table class="small">${(b.blocks || []).map((x, i) => `<tr><td class="nw">${label[x.type] || x.type}</td><td>${body(x)}</td>
      <td class="nw"><button class="small" onclick="${act(i, "quitar")}">Quitar</button>${x.type === "declaracion" ? ` <button class="small" onclick="${act(i, "cambiar")}">Cambiar</button>` : ""}</td></tr>`).join("")}</table></div></section>`;
}

// «Radar semanal» (pipeline/radar_semanal.py): new English channels that work, grouped into niche-formulas.
// What the model says (names, topic, title pattern, «sin cara») is marked apart from what the API measured.
async function radarSemanalPage() {
  const r = await api("/api/radar-semanal");
  const k = (n) => n == null ? "—" : n >= 1e6 ? `${(n / 1e6).toFixed(1)} M` : n >= 1e3 ? `${Math.round(n / 1e3)} mil` : String(n);
  const s = r.settings || {}, c = r.current || {}, w = r.week || {}, watch = r.watch || {};
  const job = r.job || {};
  const DAY = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"];
  const STATUS = {cuenta: "cuentan", exito_suelto: "un solo éxito", "pequeño": "aún pequeños", viejo: "viejos",
                  grande: "grandes", otro_idioma: "en otro idioma", nuevo: "sin medir", desaparecido: "ya no existen"};
  const trend = (t) => !t ? "" : t.label === "sube" ? `<span class="pill ok">sube${t.newChannels ? ` · +${t.newChannels} canal${t.newChannels > 1 ? "es" : ""}` : ""}${t.medianChange != null ? ` · mediana ${t.medianChange > 0 ? "+" : ""}${Math.round(t.medianChange * 100)} %` : ""}</span>`
    : t.label === "baja" ? `<span class="pill error">baja${t.medianChange != null ? ` · mediana ${Math.round(t.medianChange * 100)} %` : ""}</span>`
    : t.label === "nuevo" ? `<span class="pill">nuevo esta semana</span>` : `<span class="pill">estable</span>`;
  const chan = (id) => (w.channels || {})[id] || {id};
  const channelRow = (ch) => `<li><a href="https://www.youtube.com/channel/${esc(ch.id)}" target="_blank" rel="noopener"><b>${esc(ch.title || ch.id)}</b></a>
      <span class="small"> · desde ${esc((ch.created || "").slice(0, 10) || "?")} · ${ch.subscribers == null ? "subs ocultos" : k(ch.subscribers) + " subs"}
      · ${ch.long ?? "—"} vídeos largos · mediana <b>${k(ch.median)}</b>${ch.perWeek ? ` · ${ch.perWeek}/semana` : ""}${ch.minutes ? ` · ${ch.minutes} min` : ""}</span>
      <ul class="small m-0">${(ch.top || []).slice(0, 3).map((t) => `<li><a href="https://www.youtube.com/watch?v=${esc(t.id)}" target="_blank" rel="noopener">${esc(t.title)}</a> · ${k(t.views)}</li>`).join("")}</ul></li>`;
  const niches = (w.niches || []).map((n) => { const f = n.figures || {};
    return `<details class="card mt-2"><summary><b>${f.strong ? "★ " : ""}${esc(n.name)}</b> ${trend(n.trend)}
        <div class="small">${f.channelCount} canal${f.channelCount === 1 ? "" : "es"} · ${f.videos} vídeos largos · mediana <b>${k(f.median)}</b>
          (el mejor canal ${k(f.best)})${f.minutes ? ` · ${f.minutes} min` : ""}${f.perWeek ? ` · ${f.perWeek} vídeos/semana` : ""}</div>
        ${n.pattern || n.topic ? `<div class="small muted">Según el modelo: ${n.topic ? esc(n.topic) : ""}${n.pattern ? ` · fórmula «${esc(n.pattern)}»` : ""}${n.faceless ? ` · sin cara: ${esc(n.faceless)}` : ""}</div>` : ""}</summary>
      <ul class="mt-2">${n.channels.map((id) => channelRow(chan(id))).join("")}</ul></details>`; }).join("");
  const singles = (w.singles || []).map((x) => `<li><a href="https://www.youtube.com/channel/${esc(x.id)}" target="_blank" rel="noopener">${esc(x.title || x.id)}</a>
      <span class="small"> · ${x.long ?? 0} vídeo${x.long === 1 ? "" : "s"} largo${x.long === 1 ? "" : "s"} · el mejor ${k(x.max)}${(x.top || [])[0] ? ` · «${esc(x.top[0].title)}»` : ""}</span></li>`).join("");
  const counts = Object.entries(watch).map(([key, n]) => `${n} ${STATUS[key] || key}`).join(" · ");
  show(`<h1>Radar semanal</h1>
    <div class="small muted">Canales nuevos en inglés que funcionan (nacidos hace menos de ${esc(String(s.months))} meses, ${esc(String(s.minLong))}+ vídeos de ${esc(String(s.minMinutes))}+ min,
      mediana de ${k(s.minMedian)}+ visitas, menos de ${k(s.maxSubs)} suscriptores), agrupados en nichos-fórmula. Los números salen de la API de YouTube;
      los nombres, el tema, la fórmula y «sin cara» los pone un modelo. ★ = tres canales nuevos o más, o uno muy fuerte.</div>
    <div class="card mt-2 small">
      ${s.on ? `Corre solo cada ${DAY[+s.day] || esc(String(s.day))} desde las ${esc(String(s.hour))}:00, y sigue las noches siguientes si la cuota no llega.`
        : `Apagado: actívalo con <code>radar.semanal: true</code> en config.yaml, o haz una pasada a mano.`}
      ${c.week ? `<div>Semana ${esc(c.week)}: ${c.done ? "terminada" : `a medias, quedan <b>${c.left}</b> canales por medir`} · ${c.units ?? 0} de ${s.units} unidades de la semana
        · ${c.watched ?? 0} canales vigilados</div>` : "<div>Aún no ha corrido ninguna semana.</div>"}
      ${counts ? `<div class="muted">Lista de vigilancia: ${counts}${r.pending ? ` · ${r.pending} @canales por buscar` : ""}</div>` : ""}
      <div class="row mt-2"><button id="rsGo" onclick="post('/api/radar-semanal/ahora').then(()=>radarSemanalPage())" ${job.running ? "disabled" : ""}>${icon("refresh")} Pasada ahora</button>
        ${job.running ? `<span class="small">midiendo…</span>` : job.failed ? `<span class="small t-bad">la última pasada falló (out/_tareas/radar-semanal.log)</span>` : ""}</div></div>
    <section class="mt-3"><h2>Nichos-fórmula${w.week ? ` · ${esc(w.week)}` : ""}</h2>
      ${niches || `<div class="muted small">Aún no hay canales que cuenten. La lista crece cada semana; también puedes importar canales abajo.</div>`}</section>
    ${singles ? `<section class="mt-3"><h2>Un vídeo que explotó</h2><div class="small muted">Canales nuevos con un solo vídeo grande: se vigilan, aún no son un nicho.</div>
      <ul class="small">${singles}</ul></section>` : ""}
    <section class="mt-3"><h2>Añadir canales a la vigilancia</h2>
      <label class="small" for="rsImport">Pega canales (enlaces, @nombre o UC…) o el contenido de un CSV de tu herramienta de nichos: se miden en la próxima pasada.</label>
      <textarea id="rsImport" rows="4" placeholder="https://www.youtube.com/@DepthTheory"></textarea>
      <div class="row mt-2"><button onclick="post('/api/radar-semanal/importar',{text:document.getElementById('rsImport').value}).then((x)=>{toast(x.added+' canales nuevos de '+x.found);radarSemanalPage();}).catch(oops)">${icon("plus")} Añadir</button>
        <input type="file" id="rsFile" accept=".csv,.txt" aria-label="Importar un CSV" onchange="this.files[0]&&this.files[0].text().then((t)=>{document.getElementById('rsImport').value=t;})"></div></section>`);
  if (job.running) setTimeout(() => { if (location.hash === "#/radar-semanal") radarSemanalPage(); }, 8000);
}

// «Olas» (pipeline/olas.py), en modo «solo mirar»: lo que se dispara hoy en Wikipedia, a qué canal le toca y qué
// hay ya en YouTube. Nada avisa ni lanza vídeos. Todo el texto de fuera (Wikipedia, YouTube, el modelo) va por esc().
async function olasPage() {
  const r = await api("/api/olas");
  const s = r.settings || {}, d = r.latest || null, job = r.job || {};
  const k = (n) => n == null ? "—" : n >= 1e6 ? `${(n / 1e6).toFixed(1)} M` : n >= 1e3 ? `${Math.round(n / 1e3)} mil` : String(n);
  const TYPE = {ola: ["ola", "ok"], pico: ["pico", "warn"], marea: ["marea", ""]};
  const VERDICT = {canal: "", ninguno: "sin canal, se puede contar", descartar: "descartada", "sin clasificar": "sin clasificar"};
  const spark = (c) => {
    const v = (c || []).map(Number); if (v.length < 2) return "";
    const max = Math.max(...v, 1), W = 140, H = 28;
    const pts = v.map((x, i) => `${(i * W / (v.length - 1)).toFixed(1)},${(H - 2 - x / max * (H - 4)).toFixed(1)}`).join(" ");
    return `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Visitas diarias, 28 días"><polyline fill="none" stroke="currentColor" stroke-width="1.5" points="${pts}"/></svg>`;
  };
  const row = (w) => { const t = TYPE[w.type] || [w.type, ""], y = w.youtube;
    return `<tr class="${w.verdict === "descartar" ? "muted" : ""}">
      <td class="nw"><span class="pill ${t[1]}">${esc(t[0])}</span></td>
      <td><a href="${esc(w.url)}" target="_blank" rel="noopener"><b>${esc(w.title)}</b></a> <span class="small muted">${esc(w.lang)}.wikipedia</span>
        ${w.description ? `<div class="small muted">${esc(w.description)}</div>` : ""}
        ${(w.alsoIn || []).length ? `<div class="small">También sube en ${w.alsoIn.map((a) => `<a href="${esc(a.url)}" target="_blank" rel="noopener">${esc(a.lang)}</a> ×${esc(String(a.ratio))}`).join(" · ")}</div>` : ""}
        <div class="small">${esc(w.window || "")}${w.type !== "marea" ? ` · un vídeo largo tarda ~${esc(String(d.longVideoHours || 4))} h + revisión` : ""}</div></td>
      <td class="nw">${spark(w.curve)}<div class="small">ayer ${k(w.yesterday)} · ×${esc(String(w.ratio))} lo normal (${k(w.baseline)})
        ${w.days ? ` · ${w.days} día${w.days === 1 ? "" : "s"}` : ""}${w.type === "marea" ? ` · ${w.weeksUp} semanas subiendo` : ""}</div></td>
      <td>${w.channel ? `<b>${esc(w.channel)}</b>` : esc(VERDICT[w.verdict] ?? w.verdict ?? "")}
        <div class="small muted">${w.source === "entidad" ? "entidad del canal" : "nuevo en los más vistos"}${w.why ? ` · según el modelo: ${esc(w.why)}` : ""}</div></td>
      <td class="small">${y ? `${esc(y.text)}${y.best && y.best.id ? `<div><a href="https://www.youtube.com/watch?v=${esc(y.best.id)}" target="_blank" rel="noopener">${esc(y.best.title)}</a> · ${esc(y.best.channel)}</div>` : ""}`
        : esc(w.youtubeNote || "—")}</td>
      <td class="small nw">visto ${esc(w.firstSeen || "")}</td></tr>`; };
  const waves = (d && d.waves) || [];
  const src = d ? Object.entries(d.sources || {}).map(([a, b]) => `${esc(a)}: ${esc(b)}`).join(" · ") : "";
  const ents = Object.entries(r.entities || {}).map(([ch, e]) => `<details class="card mt-2"><summary><b>${esc(ch)}</b>
      <span class="small"> · ${(e.titles || []).length} artículos de ${esc(e.lang || "?")}.wikipedia${e.edited ? " · cambiados a mano" : " · los sacó el modelo"}</span></summary>
      ${(e.dropped || []).length ? `<div class="small muted">No existen en Wikipedia y se cayeron: ${e.dropped.map(esc).join(" · ")}</div>` : ""}
      <label class="small" for="ent-${esc(ch)}">Un artículo por línea (título exacto de Wikipedia). Guardar los comprueba la próxima pasada.</label>
      <textarea id="ent-${esc(ch)}" rows="6">${esc((e.titles || []).join("\n"))}</textarea>
      <div class="row mt-2"><button onclick="post('/api/olas/entidades',{channel:${jsq(ch)},titles:document.getElementById(${jsq("ent-" + ch)}).value.split('\\n').map(x=>x.trim()).filter(Boolean)}).then(()=>{toast('Guardado');olasPage();}).catch(oops)">Guardar</button></div></details>`).join("");
  const news = (r.news || []).map((n) => `<li>${esc(n.name)}<span class="small muted"> · ${n.channel ? esc(n.channel) : "general"} · ${esc(String(n.videos ?? 0))} vídeos</span></li>`).join("");
  show(`<h1>Olas</h1>
    <div class="small muted">Artículos de Wikipedia cuyas visitas se disparan: <b>pico</b> (más de ${esc(String(s.pico_veces))}× lo normal, 1-${esc(String(s.pico_dias_max))} días),
      <b>ola</b> (más de ${esc(String(s.ola_veces))}× lo normal ${esc(String(s.ola_dias_min))}+ días y aún subiendo), <b>marea</b> (${esc(String(s.marea_semanas))}+ semanas subiendo).
      Lo normal es la mediana de los 28 días anteriores; un artículo con menos de ${k(s.min_visitas)} visitas en su mejor día no cuenta.
      Las visitas son de Wikipedia, no de YouTube. Wikipedia va un día por detrás. <b>Solo mirar</b>: no avisa a nadie ni hace vídeos.</div>
    <div class="card mt-2 small">
      ${s.on ? `Corre sola cada día desde las ${esc(String(s.hour))}:00.` : `Apagado: actívalo con <code>olas.enabled: true</code> en config.yaml, o haz una pasada a mano.`}
      ${d ? `<div>Última pasada: ${esc(d.date)} (datos de ${esc(d.dataDate)}) · ${waves.length} artículos</div><div class="muted">${src}</div>` : "<div>Aún no ha corrido ninguna pasada.</div>"}
      <div class="row mt-2"><button onclick="post('/api/olas/ahora').then(()=>olasPage())" ${job.running ? "disabled" : ""}>${icon("refresh")} Pasada ahora</button>
        ${job.running ? `<span class="small">mirando…</span>` : job.failed ? `<span class="small t-bad">la última pasada falló (out/_tareas/olas.log)</span>` : ""}</div></div>
    <section class="mt-3"><h2>Hoy</h2>
      ${waves.length ? `<div class="tablewrap"><table class="small"><tr><th>Tipo</th><th>Tema</th><th>Curva (28 días)</th><th>Canal</th><th>En YouTube (3 días)</th><th></th></tr>
        ${waves.map(row).join("")}</table></div>` : `<div class="muted small">${d ? "Nada se dispara hoy con estos umbrales." : "Sin pasadas todavía."}</div>`}</section>
    ${news ? `<section class="mt-3"><h2>Noticias del día (YouTube)</h2><div class="small muted">Otra fuente, de la pasada de noticias del radar.</div><ul class="small">${news}</ul></section>` : ""}
    <section class="mt-3"><h2>Entidades de cada canal</h2>
      <div class="small muted">Los artículos de Wikipedia que se vigilan para cada canal. Si los cambias, ya no los regenera el modelo.</div>
      ${ents || `<div class="muted small">Se crean en la primera pasada.</div>`}</section>`);
  if (job.running) setTimeout(() => { if (location.hash === "#/olas") olasPage(); }, 8000);
}

// «Nichos» (pipeline/nichos.py): qué nichos-fórmula suben y en qué idioma abrirlos. Visual a propósito: las mejores
// parejas en tarjetas, un mapa nicho × idioma (interés relativo, el número siempre escrito) y cada nicho con sus
// curvas. Cada nota lleva sus cuatro partes a la vista y lo no medido se dice. Texto de fuera siempre por esc().
async function nichosPage() {
  const r = await api("/api/nichos");
  const d = r.latest || null, s = r.settings || {}, job = r.job || {}, list = r.list || null;
  const k = (n) => n == null ? "—" : n >= 1e9 ? `${(n / 1e9).toFixed(1)} mil M` : n >= 1e6 ? `${(n / 1e6).toFixed(1)} M` : n >= 1e3 ? `${Math.round(n / 1e3)} mil` : String(n);
  const names = (d && d.names) || {};
  const langName = (l) => names[l] || l;
  const TIDE = {sube: ["sube", "ok", "↗"], baja: ["baja", "error", "↘"], estable: ["estable", "", "→"], "sin medir": ["sin medir", "pausa", "·"]};
  const tidePill = (t) => { const x = TIDE[t] || [t, "", ""]; return `<span class="pill ${x[1]}">${x[2]} ${esc(x[0])}</span>`; };
  const PART = {demanda: "Demanda", hueco: "Hueco", paga: "Paga", facilidad: "Facilidad"};
  const bar = (v) => `<svg viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true"><rect class="track" width="100" height="8" rx="4"/>${v == null ? "" : `<rect class="fill" width="${Math.max(4, v * 10)}" height="8" rx="4"/>`}</svg>`;
  const partsGrid = (p) => `<div class="nx-parts">${Object.keys(PART).map((key) => `<span>${PART[key]}</span>${bar(p[key])}<b>${p[key] == null ? `<span class="muted">no medido</span>` : esc(String(p[key]))}</b>`).join("")}</div>`;
  const dots = (c) => { const on = Math.round((c || 0) * 4);
    return `<svg class="nx-dots" width="46" height="10" viewBox="0 0 46 10" role="img" aria-label="confianza ${on} de 4">${[0, 1, 2, 3].map((i) => `<circle cx="${5 + i * 12}" cy="5" r="4" class="${i < on ? "on" : ""}"/>`).join("")}</svg>`; };
  const spark = (vals, label) => { const v = (vals || []).map(Number); if (v.length < 2) return `<span class="small muted">${esc(label)}: aún sin curva</span>`;
    const max = Math.max(...v, 1), W = 160, H = 34;
    const pts = v.map((x, i) => `${(i * W / (v.length - 1)).toFixed(1)},${(H - 3 - x / max * (H - 6)).toFixed(1)}`).join(" ");
    return `<figure class="m-0"><svg class="nx-spark" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)}: ${v.map(k).join(", ")}"><title>${esc(label)}: ${v.map(k).join(" · ")}</title><line class="base" x1="0" y1="${H - 1}" x2="${W}" y2="${H - 1}"/><polyline points="${pts}"/></svg>
      <figcaption class="small muted">${esc(label)} · última ${k(v[v.length - 1])}</figcaption></figure>`; };
  const step = (i) => i == null ? 0 : i < 0.5 ? 1 : i < 0.8 ? 2 : i < 1.2 ? 3 : i < 2 ? 4 : 5;
  const open = (key) => `var e=document.getElementById(${jsq("nx-" + key)});if(e){e.open=true;e.scrollIntoView({block:'start'});}`;
  const niches = (d && d.niches) || [], langs = (d && d.languages) || [], cards = (d && d.cards) || {}, pairs = (d && d.pairs) || {};

  // 1 · the best pairs
  const best = ((d && d.best) || []).slice(0, 6).map((b) => `<div class="card click" role="button" tabindex="0" onclick="${open(b.key)}" onkeydown="if(event.key==='Enter'){${open(b.key)}}">
      <div class="row between"><div><b>${esc(b.name)}</b><div class="small">→ <b>${esc(b.langName)}</b> · ${tidePill(b.tide)}</div></div>
        <div class="nx-note">${esc(String(b.note))}<small>/10</small></div></div>
      ${partsGrid(b.parts || {})}
      <div class="row between mt-2 small"><span>confianza ${dots(b.confidence)}</span><span class="muted">${esc(b.verdict || "")}</span></div>
      ${b.format || b.pattern ? `<div class="small muted mt-1">${[b.format ? `formato: ${esc(b.format)}` : "", b.pattern ? `«${esc(b.pattern)}»` : ""].filter(Boolean).join(" · ")}</div>` : ""}</div>`).join("");

  // 2 · the map niche × language
  const cell = (n, l) => { const row = (n.langs || {})[l] || {}, dm = row.demand || {}, i = dm.index;
    const tip = `${n.name} en ${langName(l)}: ${i == null ? "interés relativo no medido" : `interés ×${i} de lo normal del idioma`} · ${dm.exist ?? 0} de ${dm.entities ?? 0} artículos existen${row.note != null ? ` · nota ${row.note}` : ""}${row.competition ? " · competencia medida" : ""}`;
    return `<td class="c hm${step(i)}" role="button" tabindex="0" title="${esc(tip)}" aria-label="${esc(tip)}" onclick="${open(n.key)}" onkeydown="if(event.key==='Enter'){${open(n.key)}}">${i == null ? "—" : `×${esc(String(i))}`}<span class="m">${row.note != null ? `nota ${esc(String(row.note))}${row.competition ? " ●" : ""}` : "&nbsp;"}</span></td>`; };
  const heat = niches.length && langs.length ? `<div class="tablewrap"><table class="hm"><tr><th class="n">Nicho</th>${langs.map((l) => `<th>${esc(langName(l))}</th>`).join("")}</tr>
      ${niches.map((n) => `<tr><td class="n"><b>${esc(n.name)}</b> ${tidePill(n.tide.label)}</td>${langs.map((l) => cell(n, l)).join("")}</tr>`).join("")}</table></div>
    <div class="hmkey mt-2">Interés relativo (visitas en el idioma ÷ inglés, frente a lo normal del idioma; 1 = lo que le toca):
      <span class="hm1">&lt; 0,5</span><span class="hm2">0,5-0,8</span><span class="hm3">0,8-1,2</span><span class="hm4">1,2-2</span><span class="hm5">≥ 2</span>
      <span class="hm0">sin medir</span> · ● competencia medida en YouTube</div>` : "";

  // 3 · each niche
  const SIG = {visitas: "Visitas ganadas por sus canales", wikipedia: "Visitas en Wikipedia a sus temas", trends: "Google Trends"};
  const signal = (key, x) => `<li><b>${SIG[key] || esc(key)}</b>: ${x.status === "medido" ? `${esc(x.text || "")} · ${x.change != null ? `${x.change > 0 ? "+" : ""}${Math.round(x.change * 100)} %` : ""} → ${esc(x.label || "")}` : `<span class="muted">no medido: ${esc(x.why || "")}</span>`}</li>`;
  const langRow = (n, l) => { const row = n.langs[l] || {}, dm = row.demand, c = row.competition;
    return `<tr><td class="nw"><b>${esc(langName(l))}</b>${row.query ? `<div class="small muted">«${esc(row.query)}»</div>` : ""}</td>
      <td>${dm ? `${dm.exist} de ${dm.entities} temas · ${k(dm.viewsLang)} visitas (90 d)${dm.index != null ? ` · <b>×${esc(String(dm.index))}</b>` : ""}` : `<span class="muted">sin entidades</span>`}
        ${row.suggestions && row.suggestions.length ? `<div class="small muted">la gente escribe: ${row.suggestions.slice(0, 3).map(esc).join(" · ")}</div>` : row.suggestions ? `<div class="small muted">sin sugerencias del autocompletado</div>` : ""}</td>
      <td>${c ? `${c.natives} vídeos nativos · ${c.recent} el último mes · mediana ${k(c.demand)}${row.gap ? ` · hueco ×${esc(String(row.gap))} frente al inglés` : ""}
          <div class="small muted">medido el ${esc(row.measuredOn || "?")}</div>` : `<span class="muted">sin medir${row.competitionError ? `: ${esc(row.competitionError)}` : ""}</span>`}
        ${(row.networks || []).length ? `<div class="small">redes de doblaje: ${row.networks.map((x) => `${esc(x.name)} (también en ${x.also.map(esc).join(", ")})`).join(" · ")}</div>` : ""}
        ${row.free ? `<div class="small t-ok">${esc(row.free)}</div>` : ""}${row.warning ? `<div class="small t-bad">${esc(row.warning)}</div>` : ""}</td>
      <td class="nw">${row.note != null ? `<b>${esc(String(row.note))}</b>/10 ${dots(row.confidence)}<div class="small muted">${esc(row.verdict || "")}</div>` : `<span class="muted">—</span>`}</td></tr>`; };
  const nicheCard = (n) => { const t = n.tide || {}, sg = t.signals || {}, f = n.figures || {};
    return `<details class="card mt-2" id="nx-${esc(n.key || "")}"><summary><b>${esc(n.name)}</b> ${tidePill(t.label)}
        <div class="small">${f.channelCount ?? n.channels.length} canal${(f.channelCount ?? n.channels.length) === 1 ? "" : "es"} nuevos en inglés · mediana <b>${k(f.median)}</b>${f.minutes ? ` · ${esc(String(f.minutes))} min` : ""}${n.format ? ` · formato <b>${esc(n.format.name)}</b>` : ""}</div></summary>
      <div class="grid2 mt-2"><div>
        ${n.pattern ? `<div class="small">Fórmula de título (según el modelo): «${esc(n.pattern)}»</div>` : ""}
        ${n.format ? `<div class="small">Formato que mejor lo cuenta (según el modelo): <b>${esc(n.format.name)}</b> — ${esc(n.format.description || "")}</div>` : `<div class="small muted">Ningún formato de formatos/ encaja (según el modelo).</div>`}
        ${n.material ? `<div class="small">Material: ${esc(n.material)} · ${esc(n.materialWhy || "")}</div>` : ""}
        <ul class="small mt-2">${Object.entries(sg).map(([key, x]) => signal(key, x)).join("")}</ul></div>
        <div class="row">${spark(((sg.wikipedia || {}).series) || [], "Wikipedia, visitas por semana")}${spark((((sg.visitas || {}).series) || []).map((g) => g.views), "Visitas ganadas por semana")}</div></div>
      <div class="small mt-2">Sus temas en Wikipedia:</div>
      <div class="nx-chips mt-1">${(n.entities || []).map((e) => `<a class="chip sm" href="https://en.wikipedia.org/wiki/${encodeURIComponent(e.replace(/ /g, "_"))}" target="_blank" rel="noopener">${esc(e)}</a>`).join("") || `<span class="small muted">ninguno: nicho de puro formato</span>`}</div>
      ${(n.dropped || []).length ? `<div class="small muted mt-1">No existen y se cayeron: ${n.dropped.map(esc).join(" · ")}</div>` : ""}
      <div class="small mt-2">Canales: ${n.channels.map((c) => `<a href="https://www.youtube.com/channel/${esc(c.id)}" target="_blank" rel="noopener">${esc(c.title || c.id)}</a> (${k(c.median)})`).join(" · ")}</div>
      <div class="tablewrap mt-2"><table class="small"><tr><th>Idioma</th><th>Demanda (Wikipedia, gratis)</th><th>Competencia (YouTube)</th><th>Nota</th></tr>
        ${langs.map((l) => langRow(n, l)).join("")}</table></div></details>`; };

  // 4 · the languages
  const maxSize = Math.max(1, ...Object.values(cards).map((c) => c.size || 0));
  const card = (l) => { const c = cards[l] || {}, nm = c.normal || {};
    const pop = Object.entries(c.popular || {}).map(([country, x]) => `${esc(country)} ${x.median != null ? k(x.median) : esc(x.why || "—")}`).join(" · ");
    return `<div class="card"><b>${esc(langName(l))}</b>
      <div class="nx-hbar mt-2"><span class="small nw" title="Visitas de personas a toda su Wikipedia en ${esc(c.month || "")}">Wikipedia ${esc(c.month || "")}</span><svg viewBox="0 0 100 14" preserveAspectRatio="none" aria-hidden="true"><rect class="track" width="100" height="14" rx="4"/><rect class="fill" width="${Math.max(2, 100 * (c.size || 0) / maxSize)}" height="14" rx="4"/></svg><b>${k(c.size)}</b></div>
      <div class="small mt-2">${c.sizeVsEn != null ? `${Math.round(c.sizeVsEn * 100)} % de la inglesa` : "tamaño frente al inglés: sin dato"} · lo normal: ${nm.ratio != null ? `×${esc(String(nm.ratio))} (${nm.articles} artículos de la cesta)` : `<span class="muted">sin medir${nm.why ? `, ${esc(nm.why)}` : ""}</span>`}</div>
      <div class="small">Más populares de ahora: ${pop || `<span class="muted">sin medir</span>`}</div>
      <div class="small">Paga: ${c.rpm != null ? `${esc(String(c.rpm))} $ por mil visitas (tu radar.rpm)` : `<span class="muted">sin dato (rellena radar.rpm)</span>`}</div></div>`; };

  // 5 · your list (CSV) by category, and the formats in use
  const cats = ((list && list.byCategory) || []).slice(0, 14), maxCat = Math.max(1, ...cats.map((g) => g.channels));
  const catBars = cats.map((g) => `<span>${esc(g.name)}</span><svg viewBox="0 0 100 14" preserveAspectRatio="none" aria-hidden="true"><rect class="track" width="100" height="14" rx="4"/><rect class="fill" width="${Math.max(2, 100 * g.channels / maxCat)}" height="14" rx="4"/></svg><span class="small">${g.channels} canales · mediana ${k(g.median)}</span>`).join("");
  const tags = ((list && list.byTag) || []).slice(0, 30).map((g) => `<span class="chip sm" title="${esc(`${g.channels} canales · mediana ${g.median}`)}">${esc(g.name)} · ${g.channels}</span>`).join("");
  const used = {}; niches.forEach((n) => { if (n.format) used[n.format.key] = (used[n.format.key] || 0) + 1; });
  const formats = (r.formats || []).map((f) => `<span class="chip sm${used[f.key] ? "" : " muted"}" title="${esc(f.description || "")}">${esc(f.name)}${used[f.key] ? ` · ${used[f.key]} nicho${used[f.key] > 1 ? "s" : ""}` : ""}</span>`).join("");

  show(`<h1>Nichos</h1>
    <div class="small muted">Los nichos-fórmula que funcionan en inglés (radar semanal), si suben, y en qué idioma abrirlos. La <b>demanda</b> sale gratis de
      Wikipedia (visitas reales); la <b>competencia</b>, de YouTube, solo para las mejores parejas que caben en la cuota de la semana. Cada nota es la media
      de sus partes a la vista; lo que no se midió baja la confianza (●), no la nota. Lo que dice el modelo (fórmula, formato, material) va marcado.</div>
    <div class="card mt-2 small">
      ${s.on ? `Corre sola una vez por semana desde las ${esc(String(s.hour))}:00.` : `Apagado: actívalo con <code>radar.idiomas_v2: true</code> en config.yaml, o haz una pasada a mano.`}
      ${d ? `<div>Semana ${esc(d.week)} (nichos del radar de ${esc(d.radarWeek || "?")}) · ${niches.length} nichos × ${langs.length} idiomas</div>
        <div class="muted">Competencia: ${pairs.measuredNow ?? 0} parejas medidas esta pasada, ${pairs.reused ?? 0} de semanas anteriores, <b>${pairs.leftOut ?? 0} fuera por cuota</b>
          de ${pairs.total ?? 0} · ${pairs.units ?? 0} de ${pairs.cap ?? s.unitsPerWeek} unidades de la semana${pairs.noApi ? " · sin clave de la API" : ""} · Trends: ${s.trends ? "encendido" : "apagado"}</div>`
        : `<div>Aún no ha corrido ninguna pasada${list ? "" : " (y el radar semanal tampoco)"}.</div>`}
      <div class="row mt-2"><button onclick="post('/api/nichos/ahora').then(()=>nichosPage())" ${job.running ? "disabled" : ""}>${icon("refresh")} Pasada ahora</button>
        ${job.running ? `<span class="small">midiendo…</span>` : job.failed ? `<span class="small t-bad">la última pasada falló (out/_tareas/nichos.log)</span>` : ""}</div></div>
    ${best ? `<section class="mt-3"><h2>Las mejores parejas nicho-idioma</h2><div class="cards mt-2">${best}</div></section>` : ""}
    ${heat ? `<section class="mt-3"><h2>Mapa: cada nicho en cada idioma</h2><div class="small muted">Pulsa una casilla para ver el detalle del nicho.</div>${heat}</section>` : ""}
    ${niches.length ? `<section class="mt-3"><h2>Cada nicho</h2>${niches.map(nicheCard).join("")}</section>` : ""}
    ${langs.length ? `<section class="mt-3"><h2>Cada idioma</h2><div class="small muted">Se mide una vez al mes. «Lo normal» es cuánto se lee una cesta fija de artículos en ese idioma frente al inglés.</div>
      <div class="cards sm mt-2">${langs.map(card).join("")}</div></section>` : ""}
    ${cats.length ? `<section class="mt-3"><h2>Tu lista de canales, por categoría</h2><div class="small muted">${esc(list.note || "")} Pasan ${list.passing} de ${list.rows}.</div>
      <div class="nx-hbar mt-2">${catBars}</div>${tags ? `<div class="small mt-2">Etiquetas con 3 canales o más:</div><div class="nx-chips mt-1">${tags}</div>` : ""}</section>` : ""}
    <section class="mt-3"><h2>Formatos</h2><div class="small muted">Los de formatos/; resaltados, los que el modelo eligió para algún nicho.</div><div class="nx-chips mt-2">${formats}</div></section>`);
  if (job.running) setTimeout(() => { if (location.hash === "#/nichos") nichosPage(); }, 8000);
}
