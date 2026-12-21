/* Production-built UI, synthetic account and intercept-only HTTP. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require(process.argv[2] || "playwright");
const root = path.resolve("dist");
const fileTypes = { ".html": "text/html", ".js": "application/javascript", ".css": "text/css",
  ".png": "image/png", ".jpg": "image/jpeg", ".svg": "image/svg+xml" };

const user = (is_admin) => ({ telegram_id: is_admin ? 61010 : 61022, first_name: "Synthetic",
  subscription_status: "none", is_admin, is_platform_admin: is_admin, billing_enabled: false });
const max = { id: 401, displayName: "MAX клиента", platform: "max", username: null,
  status: "draft", mediaSyncDone: false, usersCount: 0, sales: 0, revenue: 0, hasPaymentCredentials: false };
const telegram = { ...max, id: 300, displayName: "Свой бот", platform: "telegram" };
const owner = { id: 22, telegram_id: 61022, username: "test_owner", bots_count: 1,
  lifetime_slots: 0, is_disabled: false, created_at: "2026-01-01T00:00:00Z" };
const row = { id: max.id, owner_id: owner.id, owner_telegram_id: owner.telegram_id, display_name: max.displayName,
  platform: "max", status: "draft", users_count: 0, is_token_locked: false, has_lifetime_license: false,
  funnel_complete: false, media_sync_done: false, has_payment_credentials: false, created_at: null };
const maxToken = "synthetic_mock_max_value", cashierSecret = "synthetic_mock_cashier_value";

async function check(browser, width, height, admin) {
  const page = await browser.newPage({ viewport: { width, height }, reducedMotion: "reduce", serviceWorkers: "block" });
  page.setDefaultTimeout(7500);
  const own = admin ? telegram : max;
  const calls = [];
  let reads = 0, successfulConnection = false;
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.addInitScript(({ admin, id }) => {
    sessionStorage.setItem("botflow_admin_section", "users");
    localStorage.setItem("botflow_route_v1", JSON.stringify(admin ? { level: "account", tab: "admin" }
      : { level: "bot", view: "integrations" }));
    localStorage.setItem("bot_father_activeBotId", String(id));
    window.Telegram = { WebApp: { initData: "offline-only", platform: "ios",
      expand() {}, ready() {}, openLink() {}, openTelegramLink() {},
      BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} },
      HapticFeedback: { notificationOccurred() {} },
    }};
  }, { admin, id: own.id });
  await page.route("**/*", async (route) => {
    const req = route.request(), url = new URL(req.url()), p = url.pathname;
    if (url.hostname !== "127.0.0.1") return route.abort();
    const json = (obj, status = 200) => route.fulfill({ status, json: obj });
    if (p === "/api/auth") return json({ status: "ok", user: user(admin), bots: [own] });
    if (p === "/api/bots" && req.method() === "GET") return json({ bots: [own] });
    if (p === "/api/bots/300" && req.method() === "GET") return json(telegram);
    if (p === "/api/bots/401" && req.method() === "GET") {
      reads++;
      return successfulConnection ? json({ detail: "Бот не найден" }, 404)
        : json({ ...max, adminIntegrationOwner: { id: owner.id, username: owner.username } });
    }
    if (/^\/api\/bots\/(300|401)\/funnel$/.test(p)) return json({ version: 2, nodes: [], funnelComplete: false });
    if (p === "/api/billing/status") return json(user(admin));
    if (p === "/api/billing/catalog") return json({ products: [] });
    if (p === "/api/events") return route.fulfill({ status: 200, body: "", contentType: "text/event-stream" });
    if (p === "/api/admin/users") return json({ users: [owner], total: 1, page: 1, limit: 25 });
    if (p === "/api/admin/users/22") return json({ user: owner, bots: [row] });
    const target = "/api/admin/users/22/bots/401/integrations";
    if (p === target+"/max" || p === "/api/bots/401/max") {
      calls.push(p);
      assert.equal(req.method(), "POST");
      assert.deepEqual(req.postDataJSON(), { token: maxToken });
      if (calls.length === 1) return json({ detail: "Токен MAX недействителен. Скопируйте действующий токен из настроек бота." }, 400);
      successfulConnection = true;
      return json({ connected: true, botId: max.id, maxBotId: "987654", username: "fixture_bot", botUrl: "https://max.ru/fixture_bot" });
    }
    if (p === target && req.method() === "PATCH") {
      calls.push(p);
      assert.deepEqual(req.postDataJSON(), { paymentProvider: "yookassa",
        paymentCreds: { shop_id: "456", secret_key: cashierSecret } });
      return json({ ...max, username: "fixture_bot", mediaSyncDone: true, hasPaymentCredentials: true,
        paymentProvider: "yookassa", botUrl: "https://max.ru/fixture_bot" });
    }
    if (p.startsWith("/api/")) return json({});
    const file = path.resolve(root, "." + (p === "/" ? "/index.html" : decodeURIComponent(p)));
    if (!file.startsWith(root + path.sep) || !fs.existsSync(file)) return route.abort();
    return route.fulfill({ path: file, contentType: fileTypes[path.extname(file)] });
  });

  try {
    await page.goto("http://127.0.0.1/");
    if (admin) {
      await page.locator('[aria-label="Открыть профиль @test_owner"]').filter({ visible: true }).click();
      const botRow = page.locator("article").filter({ has: page.getByRole("heading", { name: max.displayName, exact: true }) });
      await botRow.getByRole("button", { name: "Дополнительные действия" }).click();
      await botRow.getByRole("button", { name: "Платёжка и токен" }).click();
      await page.getByText(/Владелец: @test_owner/).waitFor();
    }
    const card = page.getByRole("region", { name: "MAX", exact: true });
    const originalReads = reads;
    await card.getByRole("button", { name: "Подключить MAX" }).click();
    const key = page.getByLabel("Токен бота MAX");
    await key.fill(maxToken);
    assert.equal(await key.getAttribute("type"), "password");
    await page.getByRole("button", { name: "Подключить бота", exact: true }).click();
    await page.getByText(/Токен MAX недействителен/).waitFor();
    await card.getByText("Не подключён", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Подключить бота", exact: true }).click();
    await card.getByText("Подключён", { exact: true }).waitFor();
    assert.equal(await card.getByRole("link", { name: "Открыть бота" }).getAttribute("href"), "https://max.ru/fixture_bot");
    assert.equal(await key.count(), 0);
    assert.equal(reads, originalReads, "A separate GET must not determine MAX success");
    assert.ok(!(await page.getByText("Бот не найден", { exact: true }).count()));
    if (admin) {
      await page.getByRole("button", { name: /ЮKassa/ }).click();
      await page.locator("#cashier-shop_id").fill("456");
      const secret = page.locator("#cashier-secret_key");
      assert.equal(await secret.getAttribute("type"), "password");
      await secret.fill(cashierSecret);
      await page.getByRole("button", { name: "Подключить кассу", exact: true }).click();
      await page.getByText("Касса «ЮKassa» успешно подключена", { exact: true }).waitFor();
      assert.equal(await secret.count(), 0);
    }
    const endpoint = admin ? "/api/admin/users/22/bots/401/integrations/max" : "/api/bots/401/max";
    assert.deepEqual(calls, admin ? [endpoint, endpoint, "/api/admin/users/22/bots/401/integrations"] : [endpoint, endpoint]);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
    assert.deepEqual(errors, []);
    console.log(width + "px " + (admin ? "administrator" : "owner") + ": MAX failure/retry, scoped update, no follow-up GET passed");
  } catch (e) {
    console.error(width + "px " + (admin ? "administrator" : "owner"), e.message,
      (await page.locator("body").innerText()).slice(0, 1300));
    throw e;
  } finally { await page.close(); }
}

(async () => {
  const browser = await chromium.launch({ headless: true, executablePath: process.env.QA_BROWSER_EXECUTABLE || undefined });
  try {
    for (const [width, height] of [[320, 568], [390, 844], [1440, 900]]) {
      for (const admin of [true, false]) await check(browser, width, height, admin);
    }
  } finally { await browser.close(); }
})().catch(err => { console.error(err.message); process.exitCode = 1; });
