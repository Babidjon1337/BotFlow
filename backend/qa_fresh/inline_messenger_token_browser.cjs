/* Run from frontend with built dist. The browser never contacts a real server. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const pw = require(process.argv[2] || "playwright");
const root = path.resolve("dist");
const types = { ".html": "text/html", ".js": "application/javascript", ".css": "text/css",
  ".png": "image/png", ".jpg": "image/jpeg", ".svg": "image/svg+xml" };
const secret = "7654321:synthetic-only-token";

async function check(browser, width, height, platform, admin, signedScope = true) {
  const page = await browser.newPage({ viewport: { width, height }, reducedMotion: "reduce",
    serviceWorkers: "block" });
  page.setDefaultTimeout(7500);
  const max = platform === "max";
  const label = max ? "MAX" : "Telegram";
  const scope = admin && signedScope ? { id: 22, username: "test_owner" } : undefined;
  const bot = { id: 401, displayName: "Исходный бот", platform, username: null, status: "draft",
    mediaSyncDone: false, usersCount: 0, hasPaymentCredentials: false };
  const own = admin ? { ...bot, id: 300, displayName: "Свой бот администратора" } : bot;
  const data = { ...bot, adminIntegrationOwner: scope };
  const account = { telegram_id: admin ? 61010 : 61022, first_name: "Synthetic",
    subscription_status: "none", is_admin: admin, is_platform_admin: admin, billing_enabled: false };
  const callEndpoint = admin
    ? "/api/admin/users/22/bots/401/integrations" + (max ? "/max" : "")
    : "/api/bots/401" + (max ? "/max" : "");
  const serverCalls = [], errors = [], invalidWrites = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.addInitScript(({ forged }) => {
    localStorage.setItem("botflow_route_v1", JSON.stringify({ level: "bot", view: "integrations" }));
    localStorage.setItem("bot_father_activeBotId", "401");
    if (forged) localStorage.setItem("bot_father_adminOrigin", "true");
    window.Telegram = { WebApp: { initData: "offline-only", platform: "ios",
      expand() {}, ready() {}, openLink() {}, openTelegramLink() {},
      BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} },
      HapticFeedback: { notificationOccurred() {} },
    }};
  }, { forged: admin && !signedScope });
  await page.route("**/*", async (route) => {
    const req = route.request(), url = new URL(req.url()), p = url.pathname;
    if (url.hostname !== "127.0.0.1") return route.abort();
    const json = (obj, status = 200) => route.fulfill({ status, json: obj });
    if (p === "/api/auth") return json({ status: "ok", user: account, bots: [own] });
    if (p === "/api/bots" && req.method() === "GET") return json({ bots: [own] });
    if (p === "/api/bots/401" && req.method() === "GET") return json(data);
    if (p === "/api/billing/status") return json(account);
    if (p === "/api/billing/catalog") return json({ products: [] });
    if (/^\/api\/bots\/(300|401)\/funnel$/.test(p)) return json({ version: 2, nodes: [], funnelComplete: false });
    if (p === "/api/events") return route.fulfill({ status: 200, body: "", contentType: "text/event-stream" });
    if (p === callEndpoint && req.method() === (max ? "POST" : "PATCH")) {
      serverCalls.push({ path: p, body: req.postDataJSON() });
      if (serverCalls.length === 1) return json({ detail: "Проверьте токен." }, 400);
      const requestBot = serverCalls.length === 2 ? 300 : bot.id;
      if (max) return json({ connected: true, botId: requestBot, maxBotId: "9002",
        username: "fixture_bot", botUrl: "https://max.ru/fixture_bot" });
      return json({ ...bot, id: requestBot, username: "fixture_bot" });
    }
    if (p.startsWith("/api/")) {
      if (req.method() !== "GET") invalidWrites.push([req.method(), p]);
      return json({});
    }
    const file = path.resolve(root, "." + (p === "/" ? "/index.html" : decodeURIComponent(p)));
    if (!file.startsWith(root + path.sep) || !fs.existsSync(file)) return route.abort();
    return route.fulfill({ path: file, contentType: types[path.extname(file)] });
  });

  try {
    await page.goto("http://127.0.0.1/");
    const card = page.getByRole("region", { name: label, exact: true });
    await card.getByText("Не подключён", { exact: true }).waitFor();
    if (!signedScope) {
      assert.equal(await card.getByRole("button", { name: `Подключить ${label}` }).count(), 0);
      await card.getByText("Токен этого бота недоступен для изменения.").waitFor();
      assert.equal(serverCalls.length, 0);
      console.log(width + "px: fake local storage route state does not grant token access");
      return;
    }
    if (admin) await card.getByText(/Владелец: @test_owner/).waitFor();
    assert.equal(await page.getByRole("region", { name: max ? "Telegram" : "MAX", exact: true }).count(), 0);
    const button = card.getByRole("button", { name: `Подключить ${label}` });
    await button.click();
    const input = card.locator("#bot-platform-token");
    await input.waitFor();
    assert.equal(await input.getAttribute("type"), "password");
    assert.equal(await page.locator("#bot-platform-token").count(), 1);
    assert.ok(await input.evaluate((field) => field.closest("section")?.getAttribute("aria-labelledby") ===
      "bot-integration-platform"));
    await input.fill(secret);
    await card.getByRole("button", { name: "Отмена", exact: true }).click();
    await button.click();
    assert.equal(await input.inputValue(), "");
    await input.fill(secret);
    await input.press("Enter");
    await card.getByRole("alert").filter({ hasText: "Проверьте токен." }).waitFor();
    await input.press("Enter");
    await card.getByRole("alert").filter({ hasText: /настройки другого бота/ }).waitFor();
    await card.getByText("Не подключён", { exact: true }).waitFor();
    await input.press("Enter");
    await card.getByText(max ? "Подключён" : "Ожидает /start", { exact: true }).waitFor();
    assert.equal(await input.count(), 0);
    assert.equal(serverCalls.length, 3);
    assert.ok(serverCalls.every((record) => record.path === callEndpoint && record.body.token === secret));
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
    assert.ok(await page.evaluate((token) => !JSON.stringify(localStorage).includes(token)
      && !JSON.stringify(sessionStorage).includes(token), secret));
    assert.deepEqual(invalidWrites, []);
    assert.deepEqual(errors, []);
    console.log(`${width}px ${label} ${admin ? "foreign-admin" : "owner"}: inline, reset, invalid, wrong ID, correct save`);
  } catch (e) {
    console.error(width, label, admin, e.message, (await page.locator("body").innerText()).slice(0, 1300));
    throw e;
  } finally { await page.close(); }
}

(async () => {
  const browserType = pw[process.env.QA_BROWSER || "chromium"];
  const browser = await browserType.launch({ headless: true,
    executablePath: process.env.QA_BROWSER_EXECUTABLE || undefined });
  try {
    for (const [width, height] of [[320, 568], [390, 844], [1440, 900]]) {
      for (const platform of ["max", "telegram"]) {
        for (const admin of [true, false]) await check(browser, width, height, platform, admin);
      }
    }
    await check(browser, 390, 844, "max", true, false);
  } finally { await browser.close(); }
})().catch(err => { console.error(err.message); process.exitCode = 1; });
