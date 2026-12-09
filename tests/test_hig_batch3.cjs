"use strict";
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const read = (p) => fs.readFileSync(path.join(root, p), "utf8");

test("HIG Batch 3 stylesheet is imported after Batch 2 in index.css", () => {
  const index = read("frontend/src/styles/index.css");
  const idx2 = index.indexOf("hig-batch2.css");
  const idx3 = index.indexOf("hig-batch3.css");
  assert.ok(idx2 >= 0 && idx3 > idx2, "hig-batch3.css must be imported after hig-batch2.css");
});

test("P1: Preferences palette swatches match WCAG AA Noir and Iris accents", () => {
  const pref = read("frontend/src/components/Preferences.vue");
  assert.match(pref, /noir:\s*'#D32F2F'/);
  assert.match(pref, /iris:\s*'#4F46E5'/);
});

test("K1: keyboard slash shortcut focuses #header-query first", () => {
  const dlg = read("frontend/src/components/Dialogs.vue");
  assert.match(dlg, /getElementById\('header-query'\)\|\|document\.getElementById\('query'\)/);
});

test("L1 & P1: hig-batch3 enforces semantic login error color, 100dvh safe-area login, and contrast rules", () => {
  const css = read("frontend/src/styles/hig-batch3.css");
  assert.match(css, /\.login-screen\s*\{[\s\S]*min-height:\s*100dvh/);
  assert.match(css, /\.login-card \.error\s*\{[\s\S]*color:\s*var\(--error\)/);
  assert.match(css, /#shortcuts-dialog kbd/);
  assert.match(css, /@media \(prefers-contrast: more\)/);
  assert.match(css, /@media \(prefers-reduced-transparency: reduce\)/);
});
