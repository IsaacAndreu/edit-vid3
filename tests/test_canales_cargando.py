"""«Canales» on a busy server (21-12): the page says it is loading instead of staying blank, and a filter or the sort
paints the last answer at once instead of asking /api/canales again (9-36 s each time). Run in node with the studio's
helpers stubbed: what is shown, and which requests are made."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

HARNESS = r"""
const vm = require("vm"), fs = require("fs");
const shown = [], asked = [], timers = [];
let answer = null;                                       // the server's answer: a promise the test resolves
const ctx = {
  show: (html) => shown.push(html), schedule: (fn, ms) => timers.push(ms), quiet: false, studioChannel: "",
  apiCache: new Map(), esc: (s) => String(s), jsq: (s) => JSON.stringify(s), avatar: () => "", icon: () => "",
  chColor: () => "#000", kfmt: (n) => String(n), fmt: (n) => String(n), DAY: (d) => d, empty: (a, b) => `<p>${b}</p>`,
  api: (path) => { asked.push(path); return answer; },
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8") + "\nthis.page = canalesPage; this.setFilter = (k) => { chanFilter = k; canalesPaint(); };", ctx);
const channel = (name, gaps, extra = {}) => ({channel: name, kind: "metraje", publishes: true, days: [1, 3], time: "18:00", late: 0,
  errors: 0, gaps, reserve: 2, buffer: 3, making: 1, queued: 0, missing: 0, views: 1200, trend: null, weeks: [0, 0, 0, 0, 0, 0, 0, 5],
  next: [{date: "2026-12-22", kind: gaps ? "gap" : "ok"}], ...extra});
(async () => {
  let resolve, reject;
  answer = new Promise((ok, no) => { resolve = ok; reject = no; });
  const first = ctx.page();
  const loading = shown[shown.length - 1];
  resolve({weekdays: ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"],
           channels: [channel("aviacion", 2), channel("atletismo", 0, {trend: -0.4}), channel("gimnasia", 1, {reserve: null})]});
  await first;
  const loaded = shown[shown.length - 1];
  const before = asked.length;
  ctx.setFilter("huecos");
  const filtered = shown[shown.length - 1], askedOnFilter = asked.length - before;
  answer = Promise.reject(new Error("tiempo agotado"));  // the next refresh fails: the last answer stays
  await ctx.page();
  const afterError = shown[shown.length - 1];
  process.stdout.write(JSON.stringify({loading, loaded, filtered, afterError, askedOnFilter, timers}));
})().catch((e) => { process.stdout.write(JSON.stringify({error: String(e.stack || e)})); });
"""


def _run(tmp_path):
    if not shutil.which("node"):
        pytest.skip("sin node")
    script = tmp_path / "h.js"
    script.write_text(HARNESS, encoding="utf-8")
    done = subprocess.run(["node", str(script), str(ROOT / "pipeline" / "web_static" / "js" / "canales.js")],
                          capture_output=True, text=True, timeout=60)
    out = json.loads(done.stdout or "{}")
    assert "error" not in out, out.get("error") or done.stderr
    return out


def test_the_first_visit_says_it_is_loading_and_the_options_are_there(tmp_path):
    out = _run(tmp_path)
    assert "<h1>Canales</h1>" in out["loading"] and 'role="status"' in out["loading"] and "Cargando los canales" in out["loading"]
    assert out["loading"].count("disabled") == 5                  # the four filters and the sort, visible but waiting
    assert "Cargando" not in out["loaded"] and out["loaded"].count('class="card chcard"') == 3


def test_a_filter_paints_the_last_answer_without_asking_again(tmp_path):
    out = _run(tmp_path)
    assert out["askedOnFilter"] == 0
    assert out["filtered"].count('class="card chcard"') == 2 and 'class="on" aria-pressed="true"' in out["filtered"]


def test_a_failed_refresh_keeps_what_was_on_screen(tmp_path):
    out = _run(tmp_path)
    assert out["afterError"].count('class="card chcard"') == 2 and "No se pudieron" not in out["afterError"]
    assert out["timers"] and set(out["timers"]) == {60000}
