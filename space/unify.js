/* Source-owned, optional presentation enhancement. One read-only identity query,
 * manual refresh and an in-memory appearance preference. No execution calls,
 * analytics, storage, automatic polling or external network requests.
 * SPDX-License-Identifier: Apache-2.0 */
(function () {
  "use strict";
  const appearance = document.getElementById("appearance");
  const appearanceLabel = document.getElementById("appearance-label");
  const refresh = document.getElementById("refresh-identity");
  const state = document.getElementById("identity-state");
  const detail = document.getElementById("identity-detail");
  const revision = document.getElementById("identity-revision");

  appearance.hidden = false;
  appearance.addEventListener("click", function () {
    const light = document.documentElement.dataset.surface !== "light";
    document.documentElement.dataset.surface = light ? "light" : "dark";
    appearanceLabel.textContent = light ? "Dark appearance" : "Light appearance";
    appearance.setAttribute("aria-label", light ? "Use dark appearance" : "Use light appearance");
  });

  const MAX_IDENTITY_BYTES = 65536;
  const MAX_IDENTITY_CHUNKS = 4096;
  const IDENTITY_TIMEOUT_MS = 5000;

  function checkDeadline(controller, deadline) {
    if (controller.signal.aborted || performance.now() >= deadline) throw new Error("Identity deadline");
  }

  async function boundedIdentity(response, controller, deadline) {
    checkDeadline(controller, deadline);
    const contentType = (response.headers.get("Content-Type") || "").split(";")[0].trim().toLowerCase();
    if (contentType !== "application/json") throw new Error("Identity content type");
    const length = response.headers.get("Content-Length");
    let declared = null;
    if (length !== null) {
      if (!/^(0|[1-9][0-9]{0,4})$/.test(length)) throw new Error("Identity framing");
      declared = Number(length);
      if (declared > MAX_IDENTITY_BYTES) throw new Error("Identity limit");
    }
    // Fetch supplies decoded body bytes. Wire length need not equal decoded
    // length if an intermediary applies content encoding.
    const encoded = (response.headers.get("Content-Encoding") || "").trim().toLowerCase();
    const comparableLength = encoded === "" || encoded === "identity";
    if (!response.body || typeof response.body.getReader !== "function") throw new Error("Identity stream unavailable");
    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8", { fatal: true });
    let bytes = 0;
    let chunks = 0;
    let complete = false;
    let body = "";
    try {
      while (true) {
        checkDeadline(controller, deadline);
        const chunk = await reader.read();
        checkDeadline(controller, deadline);
        if (chunk.done) break;
        if (++chunks > MAX_IDENTITY_CHUNKS) throw new Error("Identity chunk limit");
        if (!(chunk.value instanceof Uint8Array) || chunk.value.byteLength > MAX_IDENTITY_BYTES - bytes) {
          throw new Error("Identity limit");
        }
        bytes += chunk.value.byteLength;
        if (comparableLength && declared !== null && bytes > declared) throw new Error("Identity framing");
        body += decoder.decode(chunk.value, { stream: true });
      }
      if (comparableLength && declared !== null && bytes !== declared) throw new Error("Identity framing");
      body += decoder.decode();
      checkDeadline(controller, deadline);
      complete = true;
      return JSON.parse(body);
    } finally {
      if (!complete) {
        controller.abort();
        // Do not let a slow cancellation keep the refresh control disabled.
        try { Promise.resolve(reader.cancel()).catch(function () {}); } catch (_) {}
      }
      reader.releaseLock();
    }
  }

  async function readIdentity() {
    if (refresh.disabled) return;
    refresh.disabled = true;
    state.textContent = "Checking source binding";
    detail.textContent = "Reading this container’s locally checked build identity.";
    revision.hidden = true;
    revision.removeAttribute("href");
    const controller = new AbortController();
    const deadline = performance.now() + IDENTITY_TIMEOUT_MS;
    const timer = setTimeout(function () { controller.abort(); }, IDENTITY_TIMEOUT_MS);
    try {
      const response = await fetch("./api/build-info", { method: "GET", credentials: "omit", cache: "no-store", redirect: "error", signal: controller.signal });
      if (!response.ok) throw new Error("Identity unavailable");
      const value = await boundedIdentity(response, controller, deadline);
      checkDeadline(controller, deadline);
      const sha = value.source_revision;
      if (value.schema !== "szl.build-info/v1" || value.source_repository !== "szl-holdings/holographic-unify" ||
          typeof sha !== "string" || !/^[a-f0-9]{40}$/.test(sha) || /^0{40}$/.test(sha) || value.state !== "LOCAL_BYTES_VERIFIED" ||
          value.build?.state !== "OBSERVED" || value.build?.revision !== sha || value.receipt_minted !== false ||
          value.signature !== "UNSIGNED-honest") throw new Error("Identity contract mismatch");
      state.textContent = "Local source bytes verified";
      detail.textContent = "The container’s files match its deployment document. This is unsigned source identity, not a model-quality or execution-authority verdict.";
      revision.textContent = "Source " + sha;
      revision.href = "https://github.com/szl-holdings/holographic-unify/tree/" + sha;
      revision.hidden = false;
    } catch (_) {
      controller.abort();
      state.textContent = "Source binding unavailable";
      detail.textContent = "A valid local source binding was not returned. The source declarations remain readable; this page does not substitute a success claim.";
    } finally {
      clearTimeout(timer);
      refresh.disabled = false;
    }
  }
  refresh.hidden = false;
  refresh.addEventListener("click", readIdentity);
  readIdentity();
}());
