/* SPDX-License-Identifier: Apache-2.0 */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const script = fs.readFileSync(path.join(__dirname, "../space/unify.js"), "utf8");
const MAX = 65536;
const SHA = "a".repeat(40);
const identity = {
  schema: "szl.build-info/v1",
  source_repository: "szl-holdings/holographic-unify",
  source_revision: SHA,
  build: { state: "OBSERVED", revision: SHA },
  receipt_minted: false,
  state: "LOCAL_BYTES_VERIFIED",
  signature: "UNSIGNED-honest",
};
const bytes = new TextEncoder().encode(JSON.stringify(identity));

function harness(chunks, opts = {}) {
  const stats = { fetches: 0, reads: 0, cancels: 0, textCalls: 0, aborted: false };
  const nodes = {};
  for (const key of ["appearance","appearance-label","refresh-identity","identity-state","identity-detail","identity-revision"]) {
    nodes[key] = {
      hidden: true, disabled: false, listeners: {}, attrs: {},
      addEventListener(k, v) { this.listeners[k] = v; },
      setAttribute(k, v) { this.attrs[k] = v; },
      removeAttribute(k) { if (k === "href") delete this.href; delete this.attrs[k]; },
    };
  }
  let timer;
  const document = {
    documentElement: { dataset: { surface: "dark" } },
    getElementById(name) { return nodes[name]; },
  };
  const context = {
    document, AbortController, TextDecoder, Uint8Array,
    performance: { now: opts.now || (() => 0) },
    setTimeout(fn) { timer = fn; return 1; },
    clearTimeout() {},
    async fetch(url, options) {
      stats.fetches++;
      assert.equal(url, "./api/build-info");
      assert.equal(options.credentials, "omit");
      assert.equal(options.redirect, "error");
      assert.equal(options.cache, "no-store");
      options.signal.addEventListener("abort", () => { stats.aborted = true; });
      if (opts.timeout) {
        return new Promise((_, reject) => {
          options.signal.addEventListener("abort", () => reject(new Error("synthetic abort")));
        });
      }
      let index = 0;
      return {
        ok: opts.ok !== false,
        headers: { get(name) {
          const values = {"content-type": opts.type === undefined ? "application/json" : opts.type,
                          "content-length": opts.length === undefined ? null : opts.length,
                          "content-encoding": opts.encoding || null};
          return values[name.toLowerCase()] ?? null;
        }},
        body: opts.noStream ? null : { getReader() {
          return {
            async read() {
              stats.reads++;
              if (index >= chunks.length) return { done: true };
              return { done: false, value: chunks[index++] };
            },
            cancel() { stats.cancels++; return Promise.resolve(); },
            releaseLock() {},
          };
        }},
        async text() {
          stats.textCalls++;
          return Buffer.concat(chunks.map(x => Buffer.from(x))).toString("utf8");
        },
      };
    },
  };
  vm.runInNewContext(script, context, { filename: "unify.js" });
  return { stats, nodes, fireTimer: () => timer() };
}

async function settle(h) {
  for (let i=0; i<30 && h.nodes["refresh-identity"].disabled; i++) {
    await new Promise(resolve => setImmediate(resolve));
  }
  assert.equal(h.nodes["refresh-identity"].disabled, false, "refresh must recover");
  assert.equal(h.stats.fetches, 1, "one read-only request");
}
function unavailable(h) {
  assert.equal(h.nodes["identity-state"].textContent, "Source binding unavailable");
  assert.equal(h.nodes["identity-revision"].hidden, true);
  assert.equal(h.nodes["identity-revision"].href, undefined);
}

(async function main() {
  const good = harness([bytes.slice(0,40), bytes.slice(40)], { length: String(bytes.length) });
  await settle(good);
  assert.equal(good.nodes["identity-state"].textContent, "Local source bytes verified");
  assert.equal(good.nodes["identity-revision"].href, "https://github.com/szl-holdings/holographic-unify/tree/" + SHA);
  assert.equal(good.stats.textCalls, 0);
  assert.equal(good.stats.reads, 3);

  const oversize = harness([new Uint8Array(MAX / 2), new Uint8Array(MAX / 2 + 1), bytes]);
  await settle(oversize);
  unavailable(oversize);
  assert.equal(oversize.stats.reads, 2, "stop before consuming next chunk");
  assert.equal(oversize.stats.textCalls, 0);
  assert.equal(oversize.stats.cancels, 1);
  assert.equal(oversize.stats.aborted, true);

  for (const options of [{length: String(MAX + 1)}, {length: "1, 1"},
                         {type: "text/html"}, {noStream: true}, {ok: false}]) {
    const h = harness([bytes], options);
    await settle(h);
    unavailable(h);
    assert.equal(h.stats.reads, 0, "reject preflight before reading body");
    assert.equal(h.stats.textCalls, 0);
  }
  const emptyFlood = harness(Array.from({ length: 4098 }, () => new Uint8Array(0)).concat([bytes]));
  await settle(emptyFlood);
  unavailable(emptyFlood);
  assert.equal(emptyFlood.stats.reads, 4097, "empty chunks bounded before consuming remainder");
  assert.equal(emptyFlood.stats.cancels, 1);

  let readsClock = 0;
  const late = harness([bytes], { now: () => ++readsClock >= 4 ? 5000 : 0 });
  await settle(late);
  unavailable(late);
  assert.equal(late.stats.aborted, true);

  const malformed = harness([new Uint8Array([0xff, 0xfe])]);
  await settle(malformed);
  unavailable(malformed);
  const short = harness([bytes], {length: String(bytes.length + 1)});
  await settle(short);
  unavailable(short);
  const wrong = harness([new TextEncoder().encode(JSON.stringify({...identity, receipt_minted: true}))]);
  await settle(wrong);
  unavailable(wrong);

  // A decoded body may differ from compressed declared wire length; the
  // streamed decoded-byte cap still applies and no source proof is inferred.
  const compressed = harness([bytes], {length: "12", encoding: "gzip"});
  await settle(compressed);
  assert.equal(compressed.nodes["identity-state"].textContent, "Local source bytes verified");

  const timeout = harness([], { timeout: true });
  timeout.fireTimer();
  await settle(timeout);
  unavailable(timeout);
  assert.equal(timeout.stats.aborted, true);
  console.log("identity stream guards: PASS (synthetic no-network actual UI code)");
})().catch(error => { console.error(error); process.exitCode = 1; });
