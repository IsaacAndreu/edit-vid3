// The studio paints at once what it had the last time and says «Actualizando…» until the new answer is there.
//   node fresh.js [http://127.0.0.1:8099]
const {chromium} = require("playwright"), assert = require("assert"), mock = require("./mock");
const BASE = process.argv[2] || "http://127.0.0.1:8099";
(async () => {
  const b = await chromium.launch(), p = await b.newPage(), errors = [];
  p.on("pageerror", (e) => errors.push(e.message));
  await mock.install(p, {origin: BASE});
  let mode = "", asked = 0, body = null;
  await p.route("**/api/overview*", async (route) => {
    asked++;
    if (mode === "slow") await new Promise((r) => setTimeout(r, 1500));
    if (mode === "down") return route.abort();
    if (mode === "old" && asked <= 2) {                       // twice the old answer, with its header; then the new one
      return route.fulfill({status: 200, contentType: "application/json", headers: {"X-Estudio-Anterior": "1"}, body: JSON.stringify({...body, n: asked})});
    }
    if (body) return route.fulfill({status: 200, contentType: "application/json", body: JSON.stringify(body)});
    return route.fallback();
  });
  const on = () => p.evaluate(() => { const f = document.querySelector("#fresh"); return f.classList.contains("on") ? f.textContent : ""; });
  const copies = () => p.evaluate(() => Object.keys(localStorage).filter((k) => k.startsWith("estudio:copia")).length);
  const age = () => p.evaluate(() => { for (const k of Object.keys(localStorage)) if (k.startsWith("estudio:copia"))
    localStorage[k] = localStorage[k].replace(/"at":(\d+)/, (_, n) => `"at":${n - 600000}`); });
  const painted = () => p.waitForFunction(() => document.querySelectorAll("#app .pcard").length > 0, null, {timeout: 5000});

  await p.goto(BASE + "/#/"); await painted(); await p.waitForTimeout(3300);
  body = await p.evaluate(() => apiCache.get("/api/overview").body);
  assert(await copies() > 0, "a copy is kept");

  await age(); mode = "slow"; await p.reload(); await painted();
  assert.equal(await on(), "Actualizando…");
  await p.waitForFunction(() => !document.querySelector("#fresh").classList.contains("on"), null, {timeout: 6000});
  await p.waitForTimeout(3300);                               // the copy is written when the page is idle

  await age(); mode = "down"; await p.reload(); await painted(); await p.waitForTimeout(600);
  assert.match(await on(), /Sin respuesta del servidor/);

  await p.evaluate(() => dropCopies()); mode = "old"; asked = 0; await p.reload(); await painted();
  await p.waitForFunction(() => document.querySelector("#fresh").classList.contains("on"), null, {timeout: 3000});
  await p.waitForFunction(() => !renewing.size && !document.querySelector("#fresh").classList.contains("on"), null, {timeout: 15000});
  assert(asked >= 3, `asks until the answer is the new one (${asked})`);

  await p.evaluate(() => post("/api/logout", {}).catch(() => {})); await p.waitForTimeout(3300);
  assert.equal(await copies(), 0, "nothing kept after a change or leaving");
  assert.deepEqual(errors, []);
  console.log("fresh.js OK"); await b.close();
})().catch((e) => { console.error(e); process.exit(1); });
