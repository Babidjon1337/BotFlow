// Run from the repository root with existing frontend dependencies; no browser or network.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const root = path.resolve(__dirname, "../..");
const ts = require(path.join(root, "frontend/node_modules/typescript"));
const code = fs.readFileSync(path.join(root, "frontend/src/utils/tariffDeliveryLabels.ts"), "utf8");
const {outputText} = ts.transpileModule(code, {
  compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020},
});
const labels = {};
new Function("exports", outputText)(labels);

test("MAX group never inherits Telegram's one-entrance label", () => {
  const prior = {type:"group", chatType:"group", accessNote:"Персональная ссылка (1 вход)"};
  assert.equal(labels.tariffDeliveryBadge(prior, "max"), "Автодобавление в группу (MAX)");
  assert.equal(labels.tariffDeliveryBadge(prior, "telegram"), "1 вход");
  assert.equal(labels.tariffDeliveryBadge(prior), "1 вход");
  assert.equal(labels.tariffDeliveryBadge({type:"group"}, "max"), "Автодобавление в группу (MAX)");
  assert.match(labels.MAX_GROUP_DELIVERY_HELP, /подтверждения оплаты.*проверит участие/);
  assert.match(labels.MAX_GROUP_DELIVERY_HELP, /При отказе выдача не завершится/);
});

test("MAX configured links are ordinary; old channel types are not advertised as supported", () => {
  assert.equal(labels.tariffDeliveryBadge({type:"link"}, "max"), "Обычная ссылка");
  assert.equal(labels.tariffDeliveryBadge({type:"link"}, "telegram"), undefined);
  for (const old of [{type:"channel"}, {type:"group", chatType:"channel"}]) {
    assert.equal(labels.tariffDeliveryBadge(old, "max"), "Автовыдача в канал MAX недоступна");
  }
  assert.match(labels.MAX_LINK_DELIVERY_HELP, /можно переслать/);
  assert.match(labels.MAX_LINK_DELIVERY_HELP, /заявками.*снимайте доступ.*вручную/);
  assert.match(labels.MAX_LINK_DELIVERY_HELP, /ссылка придёт только после подтверждения участия, а не вместо него/);
});

test("MAX receipt is not a membership receipt; Telegram and missing metadata remain unchanged", () => {
  const name = "Тестовый тариф";
  const max = labels.confirmedPaymentNotice(name, "max");
  assert.match(max, /Платёж за тариф.*подтверждён.*Результат выдачи.*сообщениях бота/);
  assert.doesNotMatch(max, /активирован|доступ открыт|вступлени.*подтверждено/i);
  const old = 'Тариф «Тестовый тариф» уже активирован. Электронный чек отправлен на указанную почту.';
  assert.equal(labels.confirmedPaymentNotice(name, "telegram"), old);
  assert.equal(labels.confirmedPaymentNotice(name), old);
});
