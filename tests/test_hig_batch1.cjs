'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const root = path.resolve(__dirname, '..');
const css = fs.readFileSync(path.join(root, 'frontend/src/styles/hig-batch1.css'), 'utf8');
const palettes = fs.readFileSync(path.join(root, 'frontend/src/styles/palettes.css'), 'utf8');
const indexCss = fs.readFileSync(path.join(root, 'frontend/src/styles/index.css'), 'utf8');
const historyCss = fs.readFileSync(path.join(root, 'frontend/src/styles/history-actions-icons.css'), 'utf8');
const pageHeader = fs.readFileSync(path.join(root, 'frontend/src/components/PageHeader.vue'), 'utf8');

test('HIG Batch 1 stylesheet is imported last in index.css', () => {
  assert.ok(indexCss.indexOf('hig-batch1.css') > indexCss.indexOf('r24-layout.css'));
});

test('W1/W2: desktop centering and playback-bar max-width cap are defined', () => {
  assert.match(css, /--main-cap:.*1760px/);
  assert.match(css, /\.playback-bar\s*\{[\s\S]*max-width:\s*1680px/);
});

test('A1/A3/C1: 12px floor, 44px touch targets, and desktop sidebar single-glass rule', () => {
  assert.match(css, /min-width:\s*44px;[\s\S]*min-height:\s*44px;/);
  assert.match(css, /font-size:\s*0\.75rem/);
  assert.match(css, /\.sidebar \.page-tabs\.mobile-glass\s*\{[\s\S]*backdrop-filter:\s*none/);
});

test('A2/A4: accessible Noir/Iris palette tokens and aria-label hygiene', () => {
  assert.ok(palettes.includes('--green:#D32F2F'));
  assert.ok(palettes.includes('--green:#4F46E5'));
  assert.ok(palettes.includes('--muted:#475569'));
  assert.ok(!historyCss.includes('font-size: 0'));
  assert.ok(pageHeader.includes(':aria-label="t(\x27m0243\x27)"'));
  assert.ok(pageHeader.includes(':aria-label="t(\x27m0244\x27)"'));
});
