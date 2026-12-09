"use strict";
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const read = p => fs.readFileSync(path.join(root, p), "utf8");

test("Batch A: unified blink loading (no spinners), Vue transitions, and heart spring pop", () => {
  const css = read("frontend/src/styles/ux-overhaul.css");
  const idx = read("frontend/src/styles/index.css");
  assert.match(idx, /ux-overhaul\.css/);
  assert.match(css, /\.is-loading::before[\s\S]*display:\s*none\s*!important/);
  assert.match(css, /button\[aria-busy="true"\][\s\S]*notice-blink/);
  assert.match(css, /@keyframes heart-pop/);
  assert.match(css, /button:active:not\(:disabled\)[\s\S]*scale\(0\.97\)/);
  assert.match(read("frontend/src/views/Workspace.vue"), /<Transition name="view-fade"/);
  assert.match(read("frontend/src/views/PlayView.vue"), /<TransitionGroup tag="ol" name="queue-list"/);
  assert.match(read("frontend/src/components/LyricsPanel.vue"), /<Transition name="lyrics-slide"/);
  assert.match(read("frontend/src/components/Preferences.vue"), /<Transition name="glass-pop"/);
  assert.match(css, /\.header-search-popover[\s\S]*glass-appear/);
  assert.match(read("frontend/src/components/PlaybackBar.vue"), /<Transition name="glass-pop"/);
});

test("Batch B: decluttered NextTrack, collapsible Activity, and removed manual refresh buttons", () => {
  const next = read("frontend/src/components/NextTrack.vue");
  const play = read("frontend/src/views/PlayView.vue");
  const lib = read("frontend/src/views/LibraryView.vue");
  const pop = read("frontend/src/views/PopularView.vue");
  const admin = read("frontend/src/views/AdminView.vue");
  assert.doesNotMatch(next, /player\.nextHint/);
  assert.doesNotMatch(play, /class="queue-head"/);
  assert.doesNotMatch(play, /id="history-refresh"/);
  assert.doesNotMatch(lib, /id="library-refresh"/);
  assert.doesNotMatch(pop, /id="popular-refresh"/);
  assert.match(play, /<details class="card activity activity-collapsible">/);
  assert.doesNotMatch(admin, /<h3 id="vote_skip-heading">/);
});

test("Batch C: mobile scroll-hide header, locked landscape player, iPad drawer and asymmetric grid", () => {
  const css = read("frontend/src/styles/ux-overhaul.css");
  const ws = read("frontend/src/views/Workspace.vue");
  const hdr = read("frontend/src/components/PageHeader.vue");
  assert.match(ws, /mobile-header-hidden/);
  assert.match(hdr, /id="sidebar-drawer-toggle"/);
  assert.match(css, /@media \(min-width: 761px\) and \(max-width: 1024px\) and \(orientation: portrait\)/);
  assert.match(css, /@media \(min-width: 1024px\) and \(max-width: 1439px\)/);
  assert.match(css, /@media \(orientation: landscape\) and \(max-height: 500px\)/);
});

test("Batch D: search clear button, playlist mode badge, and bar-title link icon", () => {
  const search = read("frontend/src/components/HeaderSearch.vue");
  const bar = read("frontend/src/components/PlaybackBar.vue");
  assert.match(search, /id="header-query-clear"/);
  assert.match(search, /search-mode-badge/);
  assert.match(bar, /bar-title-link-icon/);
});

test("Post-deploy UX fixes: mobile .page-tabs preserved, circular radio, pill segmented control, instant playlist import", () => {
  const css = read("frontend/src/styles/ux-overhaul.css");
  const ws = read("frontend/src/views/Workspace.vue");
  const modal = read("frontend/src/components/PlaylistPreviewModal.vue");
  assert.doesNotMatch(css, /#dashboard\.mobile-header-hidden\s+\.sidebar/);
  assert.match(css, /\.header-playlist-import\s+\.import-mode\s+input\[type="radio"\][\s\S]*border-radius:\s*50%/);
  assert.match(css, /\.queue-filters\s+button\s*\{[\s\S]*border-radius:\s*999px/);
  assert.match(ws, /document\.documentElement\.scrollHeight/);
  assert.match(modal, /libraryNeedsLoad/);
  assert.match(modal, /library\.payload\.value\.revision !== props\.song\.save_revision/);
});
