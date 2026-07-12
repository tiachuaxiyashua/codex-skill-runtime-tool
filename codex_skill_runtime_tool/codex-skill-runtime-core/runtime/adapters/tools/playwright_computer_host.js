"use strict";

const readline = require("readline");
const { createRequire } = require("module");

const playwrightCli = process.env.SKILL_RUNTIME_PLAYWRIGHT_CLI;
if (!playwrightCli) {
  throw new Error("SKILL_RUNTIME_PLAYWRIGHT_CLI is required");
}
const requireFromPlaywright = createRequire(playwrightCli);
const { chromium } = requireFromPlaywright("playwright");

let browser = null;
let context = null;
let page = null;
const consoleErrors = [];

async function ensurePage() {
  if (page) return page;
  browser = await chromium.launch({ headless: process.env.SKILL_RUNTIME_COMPUTER_HEADLESS !== "0" });
  context = await browser.newContext({ viewport: { width: 1024, height: 768 } });
  page = await context.newPage();
  page.on("console", message => {
    if (["error", "warning"].includes(message.type())) consoleErrors.push(`${message.type()}: ${message.text()}`);
  });
  page.on("pageerror", error => consoleErrors.push(`pageerror: ${String(error)}`));
  return page;
}

function scope(active, args) {
  return args.frame_selector ? active.frameLocator(String(args.frame_selector)) : active;
}

async function observe(args = {}) {
  const active = await ensurePage();
  const target = scope(active, args);
  return {
    url: active.url(),
    title: await active.title(),
    text: await target.locator("body").innerText().catch(() => ""),
    viewport: active.viewportSize(),
    console_errors: [...consoleErrors],
  };
}

async function handle(request) {
  const active = await ensurePage();
  const args = request.arguments || {};
  if (request.name === "health") {
    return { backend: "playwright-chromium", status: "ready", version: requireFromPlaywright("playwright/package.json").version };
  }
  if (request.name === "open") {
    await active.goto(String(args.url), { waitUntil: "domcontentloaded", timeout: Number(args.timeout_ms || 30000) });
  } else if (request.name === "create_window") {
    await active.setViewportSize({ width: Number(args.width || 1024), height: Number(args.height || 768) });
    await active.setContent(`<title>${String(args.title || "Window")}</title><main></main>`);
  } else if (request.name === "click") {
    if (args.selector) await scope(active, args).locator(String(args.selector)).click();
    else await active.mouse.click(Number(args.x), Number(args.y));
  } else if (request.name === "type") {
    if (args.selector) await scope(active, args).locator(String(args.selector)).fill(String(args.text || ""));
    else await active.keyboard.type(String(args.text || ""));
  } else if (request.name === "press") {
    await active.keyboard.press(String(args.key));
  } else if (request.name === "wait") {
    const target = scope(active, args);
    let locator = args.selector ? target.locator(String(args.selector)) : target.getByText(String(args.text));
    if (args.selector && args.text) locator = locator.filter({ hasText: String(args.text) });
    await locator.waitFor({ state: "visible", timeout: Number(args.timeout_ms || 30000) });
  } else if (request.name === "screenshot") {
    await active.screenshot({ path: String(args.path), fullPage: args.full_page !== false });
  } else if (request.name !== "observe") {
    throw new Error(`unknown computer tool: ${request.name}`);
  }
  return observe(args);
}

async function shutdown() {
  if (context) await context.close().catch(() => {});
  if (browser) await browser.close().catch(() => {});
  context = null;
  browser = null;
  page = null;
}

const input = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
input.on("line", async (line) => {
  let request;
  try {
    request = JSON.parse(line);
    if (request.name === "close") {
      await shutdown();
      process.stdout.write(`${JSON.stringify({ id: request.id, ok: true, output: {} })}\n`);
      process.exit(0);
    }
    const output = await handle(request);
    process.stdout.write(`${JSON.stringify({ id: request.id, ok: true, output })}\n`);
  } catch (error) {
    process.stdout.write(`${JSON.stringify({ id: request && request.id, ok: false, error: String(error && error.stack || error) })}\n`);
  }
});

process.on("SIGTERM", async () => {
  await shutdown();
  process.exit(0);
});
