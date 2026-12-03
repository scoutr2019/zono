"use strict";
const path = require("node:path");
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const test = require("node:test");
const source = fs.readFileSync(path.resolve(__dirname, "../../webos/js/native.js"), "utf8");

function setup(tagged) {
  const calls = [];
  const bridge = {
    load: (url) => calls.push(["load", url]),
    stop: () => calls.push(["stop"]),
    play: () => calls.push(["play"]),
    pause: () => calls.push(["pause"]),
    seek: (ms) => calls.push(["seek", ms]),
  };
  if (tagged) bridge.loadTagged = (url, id) => calls.push(["loadTagged", url, id]);
  const window = { ZonoAndroid: bridge };
  vm.runInNewContext(source, { window, document: { documentElement: { classList: { add() {} } } } });
  return { calls, video: window.ZonoNativeVideo, report: window.ZonoVideoEvent };
}

test("late error, time, metadata and ended events cannot mutate or advance the next channel", () => {
  const { calls, video, report } = setup(true);
  const events = [];
  for (const type of ["playing", "error", "timeupdate", "loadedmetadata", "ended"]) {
    video.addEventListener(type, (e) => events.push(e.type));
  }
  video.src = "first";
  const first = calls.at(-1)[2];
  video.src = "second";
  const second = calls.at(-1)[2];
  assert.ok(second > first);
  report("error", 15, 50, true, 4, first);
  report("timeupdate", 15, 50, true, 0, first);
  report("loadedmetadata", 15, 50, true, 0, first);
  report("ended", 50, 50, true, 0, first);
  assert.deepEqual(events, []);
  assert.equal(video.currentTime, 0);
  assert.equal(video.error, null);
  report("playing", 1, -1, false, 0, second);
  assert.deepEqual(events, ["playing"]);
  assert.equal(video.currentTime, 1);
});

test("explicit retry tags the same stream anew, and closing silences queued events", () => {
  const { calls, video, report } = setup(true);
  let errors = 0;
  video.addEventListener("error", () => errors++);
  video.src = "channel";
  const first = calls.at(-1)[2];
  report("error", 0, 0, true, 4, first);
  assert.equal(errors, 1);
  assert.equal(video.error.code, 4);
  video.load();
  assert.equal(video.error, null);
  const retry = calls.at(-1)[2];
  assert.ok(retry > first);
  report("error", 0, 0, true, 4, first);
  assert.equal(errors, 1);
  video.removeAttribute("src");
  assert.deepEqual(calls.at(-1), ["stop"]);
  report("error", 1, 0, true, 4, retry);
  assert.equal(errors, 1);
  assert.equal(video.currentTime, 0);
});

test("legacy bridges still load and report events while a source is open", () => {
  const { calls, video, report } = setup(false);
  video.src = "legacy";
  assert.deepEqual(calls.at(-1), ["load", "legacy"]);
  report("loadedmetadata", 2, 45, false, 0);
  assert.equal(video.currentTime, 2);
  assert.equal(video.duration, 45);
  video.removeAttribute("src");
  report("timeupdate", 20, 45, false, 0);
  assert.equal(video.currentTime, 0);
});
