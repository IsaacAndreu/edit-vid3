"""Calendario, Inicio and the other pages on a busy server (21-12: /api/agenda 41 s, /api/overview 30 s): while the
answer is on its way the page says «Cargando…» in words (grey boxes alone looked like a page with no options), and
after 8 s that it is still loading and there is no need to reload. Coming back to the calendar paints the last one at
once, and a failed refresh keeps it. Run in node with the studio's helpers stubbed."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[1] / "pipeline" / "web_static" / "js"

ROUTER = r"""
const vm = require("vm"), fs = require("fs");
const timers = [];
let clock = 0;
const el = () => ({classList: {add() {}, remove() {}, toggle() {}, contains: () => false}, setAttribute() {}, removeAttribute() {},
  firstElementChild: null, textContent: "", title: "", _hash: undefined});
const app = el(), note = el(), nodes = {"#app": app};
const ctx = {
  location: {hash: "#/calendario"}, history: {replaceState() {}}, window: {scrollTo() {}}, quiet: false, data: null,
  timer: 0, navId: 0, navStop: null, AbortController: class { abort() {} },
  setTimeout: (fn, ms) => { timers.push({at: clock + ms, fn}); return timers.length; },
  clearTimeout: (n) => { if (n) timers[n - 1].fn = null; },
  document: {addEventListener() {}, querySelectorAll: () => [], body: {classList: {remove() {}, toggle() {}, contains: () => false}}, title: ""},
  $: (q) => nodes[q] || (q === "#loadingNote" ? (app.firstElementChild ? note : null) : el()),
  paint: (target, html) => { target.html = html; target.firstElementChild = {}; if (html.includes('id="loadingNote"')) note.textContent = "Cargando…"; },
  syncChannelFilters() {}, openMenuSection() {}, partnerMay: () => true, show() {}, esc: (s) => String(s),
};
let release;
ctx.calendarPage = () => new Promise((ok) => { release = ok; });
vm.createContext(ctx);
const src = fs.readFileSync(process.argv[2], "utf8").replace(/\nstart\(\);\s*$/, "\n");
vm.runInContext(src, ctx);
const advance = (ms) => { clock += ms; for (const t of timers) if (t.fn && t.at <= clock) { const f = t.fn; t.fn = null; f(); } };
(async () => {
  const done = ctx.route();
  advance(200);
  const at200 = {html: app.html || "", note: note.textContent};
  advance(8000);
  const at8 = note.textContent;
  release();
  await done;
  advance(20000);
  process.stdout.write(JSON.stringify({at200, at8, left: timers.filter((t) => t.fn).length}));
})().catch((e) => process.stdout.write(JSON.stringify({error: String(e.stack || e)})));
"""

CALENDAR = r"""
const vm = require("vm"), fs = require("fs");
const shown = [];
let answer = null;
const ctx = {
  location: {hash: "#/calendario"}, quiet: false, studioChannel: "", window: {}, apiCache: new Map(),
  show: (html) => shown.push(html), paint: (t, html) => shown.push(html), $: () => ({}), esc: (s) => String(s),
  jsq: (s) => JSON.stringify(s), icon: () => "", field: (a, b) => b, avatar: () => "", chColor: () => "#000",
  api: () => answer, schedule() {}, toast() {}, document: {addEventListener() {}},
};
// any other helper of the studio (dot, DAY, chip…): a stub that draws nothing
const world = new Proxy(ctx, {has: () => true, get: (t, k) => k in t ? t[k] : k in globalThis ? globalThis[k]
  : typeof k === "string" ? () => "" : undefined});
vm.createContext(world);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8") + "\nthis.page = calendarPage;", world);
const cal = {settings: {schedule: {motor: {days: [1], time: "18:00", enabled: true}}, lead_hours: 36, buffer: 2, morning_hour: 9, assigned: {}, ideas: []},
  weekdays: ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"], reserve: {motor: 1}, videos: [],
  plan: [{date: "2026-12-22", time: "18:00", channel: "motor", video: null, ok: false, gap: true, late: false, past: false, deadline: "2026-12-21T06:00"}]};
(async () => {
  answer = Promise.resolve(cal);
  await world.page();
  const first = shown.length;
  let resolve;
  answer = new Promise((ok) => { resolve = ok; });
  const again = world.page();
  const atOnce = shown.length - first;                  // painted before the answer came
  resolve(cal);
  await again;
  const before = shown.length;
  answer = Promise.reject(new Error("tiempo agotado"));
  let failed = null;
  try { await world.page(); } catch (e) { failed = e.message; }
  process.stdout.write(JSON.stringify({first, atOnce, failed, last: shown[shown.length - 1] || "", paintedOnError: shown.length - before}));
})().catch((e) => process.stdout.write(JSON.stringify({error: String(e.stack || e)})));
"""


def _node(tmp_path, harness: str, file: str) -> dict:
    if not shutil.which("node"):
        pytest.skip("sin node")
    script = tmp_path / "h.js"
    script.write_text(harness, encoding="utf-8")
    done = subprocess.run(["node", str(script), str(JS / file)], capture_output=True, text=True, timeout=60)
    out = json.loads(done.stdout or "{}")
    assert "error" not in out, out.get("error") or done.stderr
    return out


def test_a_slow_page_says_it_is_loading_in_words(tmp_path):
    out = _node(tmp_path, ROUTER, "app.js")
    assert 'role="status"' in out["at200"]["html"] and "Cargando…" in out["at200"]["html"]
    assert 'class="skel"' in out["at200"]["html"]


def test_after_eight_seconds_it_says_the_server_is_busy(tmp_path):
    out = _node(tmp_path, ROUTER, "app.js")
    assert "Sigue cargando" in out["at8"] and "no hace falta recargar" in out["at8"]
    assert out["left"] == 0                                  # no timer left behind once the page is there


def test_back_on_the_calendar_the_last_one_at_once_and_kept_on_error(tmp_path):
    out = _node(tmp_path, CALENDAR, "plan.js")
    assert out["first"] >= 1
    assert out["atOnce"] == 1
    assert out["failed"] is None and out["paintedOnError"] == 1 and "<h1>Calendario</h1>" in out["last"]
