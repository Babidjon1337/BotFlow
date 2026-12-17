/* Built-surface audit of admin owner binding and hard deletion, all HTTP intercepted. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require(process.argv[2] || "playwright");
const root = path.resolve("dist");
const fileTypes = { ".html": "text/html", ".js": "application/javascript", ".css": "text/css", ".png": "image/png", ".jpg": "image/jpeg", ".svg": "image/svg+xml" };
const fixtureUser = (id, username) => ({ id, username, telegram_id: 62000 + id, bots_count: 2, lifetime_slots: 0, is_disabled: false, created_at: "2026-01-01T00:00:00Z" });
const account = { telegram_id: 62000, first_name: "Synthetic", subscription_status: "none", is_admin: true, is_platform_admin: true, billing_enabled: false };
const fixtureBot = (id, owner_id, display_name, platform = "telegram") => ({
  id, owner_id, owner_telegram_id: 62000 + owner_id, display_name, status: "draft", platform,
  users_count: 0, funnel_complete: false, created_at: "2026-01-01T00:00:00Z",
});
const initial = { id: 1001, displayName: "Свой бот администратора", platform: "telegram", username: "self",
  status: "active", mediaSyncDone: true, usersCount: 0, sales: 0, revenue: 0, hasPaymentCredentials: false };
const delayed = () => { let finish; const done = new Promise((resolve) => { finish = resolve; }); return { done, finish }; };

(async () => {
  const browser = await chromium.launch({ headless: true, executablePath: process.env.QA_BROWSER_EXECUTABLE || undefined });
  try {
    for (const [width, height] of [[320, 568], [390, 844], [1440, 900]]) {
      const page = await browser.newPage({ viewport: { width, height }, reducedMotion: "reduce", serviceWorkers: "block" });
      page.setDefaultTimeout(7500);
      const users = [fixtureUser(11, "first_owner"), fixtureUser(22, "selected_owner")];
      let bots = [fixtureBot(55, 11, "Сосед"), fixtureBot(57, 22, "Платный")];
      let createTries = 0;
      const deletes = [];
      const errors = [];
      const firstProfile = delayed();
      const firstRequested = delayed();
      const firstCreate = delayed();
      const createRequested = delayed();
      page.on("pageerror", (e) => errors.push(e.message));
      await page.addInitScript(() => {
        sessionStorage.setItem("botflow_admin_section", "users");
        const handlers = new Set();
        window.triggerSyntheticBack = () => [...handlers].forEach((fn) => fn());
        window.Telegram = { WebApp: {
          platform: "ios", initData: "offline-only", initDataUnsafe: { user: { id: 62000, first_name: "Synthetic" } },
          expand() {}, ready() {}, openLink() {}, openTelegramLink() {},
          BackButton: { show() {}, hide() {}, onClick(fn) { handlers.add(fn); }, offClick(fn) { handlers.delete(fn); } },
          HapticFeedback: { notificationOccurred() {} },
        }};
      });
      await page.route("**/*", async (route) => {
        const req = route.request(), url = new URL(req.url()), p = url.pathname;
        if (url.hostname !== "127.0.0.1") return route.abort();
        const json = (obj, status = 200) => route.fulfill({ status, json: obj });
        if (p === "/api/auth") return json({ status: "ok", user: account, bots: [initial] });
        if (p === "/api/bots") {
          assert.equal(req.method(), "GET", "admin can't use generic bot creation");
          return json({ bots: [initial] });
        }
        if (p === "/api/bots/1001") return json(initial);
        if (p === "/api/bots/1001/funnel") return json({ version: 2, nodes: [], funnelComplete: false });
        if (p === "/api/billing/status") return json(account);
        if (p === "/api/billing/catalog") return json({ products: [] });
        if (p === "/api/events") return route.fulfill({ status: 200, body: "", contentType: "text/event-stream" });
        if (p === "/api/admin/users") return json({ users, total: users.length, page: 1, limit: 25 });
        const profile = p.match(/^\/api\/admin\/users\/(11|22)$/);
        if (profile) {
          const id = Number(profile[1]);
          if (id === 11) { firstRequested.finish(); await firstProfile.done; }
          return json({ user: users.find((x) => x.id === id), bots: bots.filter((x) => x.owner_id === id) });
        }
        if (p === "/api/admin/users/22/bots" && req.method() === "POST") {
          assert.deepEqual(req.postDataJSON(), { displayName: "Тест MAX", platform: "max" });
          createTries++;
          if (createTries === 1) {
            createRequested.finish();
            await firstCreate.done;
            return json({ detail: "Профиль недоступен. Повторите после восстановления." }, 409);
          }
          const made = fixtureBot(61, 22, "Тест MAX", "max");
          bots.push(made);
          return json(made, 201);
        }
        const deletion = p.match(/^\/api\/admin\/users\/22\/bots\/(57|61)\/delete$/);
        if (deletion && req.method() === "POST") {
          const id = Number(deletion[1]);
          assert.deepEqual(req.postDataJSON(), { confirmBotId: id });
          deletes.push(id);
          if (id === 57) return json({ detail: "Финансовая история должна сохраниться." }, 409);
          bots = bots.filter((x) => x.id !== id);
          return json({ status: "ok", botId: id, message: "Бот удалён из BotFlow." });
        }
        if (p.startsWith("/api/")) return json({});
        const file = path.resolve(root, "." + (p === "/" ? "/index.html" : decodeURIComponent(p)));
        if (!file.startsWith(root + path.sep) || !fs.existsSync(file)) return route.abort();
        return route.fulfill({ path: file, contentType: fileTypes[path.extname(file)] });
      });

      try {
        const checkWidth = async () => assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
        await page.goto("http://127.0.0.1/");
        await page.getByRole("button", { name: "Админка", exact: true }).filter({ visible: true }).first().click();
        await page.locator('[aria-label="Открыть профиль @first_owner"]').filter({ visible: true }).click();
        await firstRequested.done;
        await page.getByRole("button", { name: "Пользователи", exact: true }).filter({ visible: true }).last().click();
        await page.locator('[aria-label="Открыть профиль @selected_owner"]').filter({ visible: true }).click();
        await page.getByRole("heading", { name: "Платный", exact: true }).waitFor();
        firstProfile.finish();
        await page.getByRole("button", { name: "Добавить бота" }).click();
        const confirmation = page.getByRole("alertdialog", { name: "Создать бота для пользователя?" });
        await confirmation.getByText(/@selected_owner/).waitFor();
        await confirmation.getByRole("button", { name: "К настройке" }).click();
        const form = page.getByRole("dialog", { name: "Создать бота" });
        const make = form.locator("button[type=submit]");
        await form.getByRole("textbox", { name: "Название бота" }).fill("Тест MAX");
        assert.ok(await make.isDisabled());
        await form.getByText("MAX", { exact: true }).click();
        assert.ok(await make.isEnabled());
        await checkWidth();
        await make.click();
        await createRequested.done;
        await page.evaluate(() => window.triggerSyntheticBack());
        await form.waitFor();
        assert.ok(await make.isDisabled());
        firstCreate.finish();
        await form.getByRole("alert").getByText(/Профиль недоступен/).waitFor();
        assert.equal(await form.getByRole("textbox", { name: "Название бота" }).inputValue(), "Тест MAX");
        await make.click();
        await page.getByRole("heading", { name: "Тест MAX", exact: true }).waitFor();
        assert.equal(createTries, 2);

        async function openDelete(name) {
          const row = page.locator("article").filter({ has: page.getByRole("heading", { name, exact: true }) });
          await row.getByRole("button", { name: "Дополнительные действия" }).click();
          await row.getByRole("button", { name: "Удалить бота навсегда…" }).click();
          const ask = page.getByRole("alertdialog", { name: "Удалить бота навсегда?" });
          await ask.getByText(/@selected_owner/).waitFor();
          await checkWidth();
          return ask;
        }
        let ask = await openDelete("Тест MAX");
        await ask.getByRole("button", { name: "Отмена" }).click();
        assert.deepEqual(deletes, []);
        ask = await openDelete("Платный");
        await ask.getByRole("button", { name: "Удалить навсегда" }).click();
        const blocked = page.getByRole("dialog", { name: "Бот не удалён" });
        await blocked.getByText("Финансовая история должна сохраниться.").waitFor();
        await blocked.getByRole("button", { name: "ОК" }).click();
        await page.getByRole("heading", { name: "Платный", exact: true }).waitFor();
        ask = await openDelete("Тест MAX");
        await ask.getByRole("button", { name: "Удалить навсегда" }).click();
        await page.getByRole("heading", { name: "Тест MAX", exact: true }).waitFor({ state: "detached" });
        await page.getByRole("heading", { name: "Платный", exact: true }).waitFor();
        assert.deepEqual(deletes, [57, 61]);
        assert.deepEqual(errors, []);
        console.log(width + "px: owner pin / retry / mobile Back / paid refusal / confirmed deletion passed");
      } catch (e) {
        console.error(width + "px", e.message, errors, (await page.locator("body").innerText()).slice(0, 950));
        throw e;
      } finally {
        firstProfile.finish();
        firstCreate.finish();
        await page.close();
      }
    }
  } finally { await browser.close(); }
})().catch((err) => { console.error(err.message); process.exitCode = 1; });
