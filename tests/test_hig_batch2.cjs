"use strict";
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const read = (p) => fs.readFileSync(path.join(root, p), "utf8");

test("HIG Batch 2 stylesheet is imported after Batch 1 in index.css", () => {
  const index = read("frontend/src/styles/index.css");
  const idx1 = index.indexOf("hig-batch1.css");
  const idx2 = index.indexOf("hig-batch2.css");
  assert.ok(idx1 >= 0 && idx2 > idx1, "hig-batch2.css must be imported after hig-batch1.css");
});

test("M1: mobile portrait floating dock keeps clearance above bottom nav and full-width progress", () => {
  const css = read("frontend/src/styles/hig-batch2.css");
  assert.match(css, /@media \(max-width: 760px\)/);
  assert.match(css, /\.playback-bar\s*\{[\s\S]*bottom:\s*calc\(max\(12px,\s*var\(--safe-bottom\)\)\s*\+\s*68px\)/);
  assert.match(css, /\.playback-bar \.progress-row\s*\{[\s\S]*margin-right:\s*0/);
});

test("W3: wide-screen desktop (>= 1440px) uses asymmetric 2-column grid for Next Track and Queue", () => {
  const css = read("frontend/src/styles/hig-batch2.css");
  assert.match(css, /@media \(min-width: 1440px\)/);
  assert.match(css, /#play-view\s*\{[\s\S]*grid-template-columns:\s*minmax\(340px,\s*0\.72fr\)\s*minmax\(0,\s*1\.28fr\)/);
});

test("C2: PlaybackBar binds reactive --range-pct and hig-batch2 styles scrubber, cover framing, and reduced motion", () => {
  const vue = read("frontend/src/components/PlaybackBar.vue");
  const css = read("frontend/src/styles/hig-batch2.css");
  assert.match(vue, /progressPct/);
  assert.match(vue, /volumePct/);
  assert.match(vue, /--range-pct['"]?\s*:\s*progressPct/);
  assert.match(vue, /--range-pct['"]?\s*:\s*volumePct/);
  assert.match(css, /font-variant-numeric:\s*tabular-nums/);
  assert.match(css, /::-webkit-slider-runnable-track/);
  assert.match(css, /::-moz-range-progress/);
  assert.match(css, /prefers-reduced-motion:\s*no-preference/);
});

test("M1 regression: mobile playback-bar preserves 5-column grid so text never overlaps mini-art", () => {
  const css = read("frontend/src/styles/hig-batch2.css");
  assert.match(css, /grid-template-columns:\s*42px\s+minmax\(0,\s*1fr\)\s+44px\s+50px\s+44px/);
  assert.doesNotMatch(css, /\.playback-bar\s*\{[\s\S]*grid-template-columns:\s*minmax\(0,\s*1fr\)\s+auto/);
});
