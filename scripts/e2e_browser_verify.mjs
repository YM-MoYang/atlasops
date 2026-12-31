/**
 * Real browser E2E verification and live WebM recorder over Chrome DevTools Protocol.
 * Requires a live AtlasOps server (default http://127.0.0.1:8011) and headless Edge/Chrome.
 */
import fs from "node:fs";
import path from "node:path";

const APP_URL = process.env.ATLASOPS_E2E_URL || "http://127.0.0.1:8011";
const CDP_URL = process.env.ATLASOPS_CDP_URL || "http://127.0.0.1:9231";
const RECORD_OUT = process.env.ATLASOPS_DEMO_OUT || "";

class CdpSession {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.listeners = new Map();
  }

  async connect() {
    this.ws.onmessage = (event) => {
      const msg = JSON.parse(event.data);
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(JSON.stringify(msg.error)));
        else resolve(msg.result);
      } else if (msg.method && this.listeners.has(msg.method)) {
        for (const fn of this.listeners.get(msg.method)) fn(msg.params);
      }
    };
    await new Promise((resolve, reject) => {
      this.ws.onopen = resolve;
      this.ws.onerror = reject;
    });
  }

  on(method, fn) {
    if (!this.listeners.has(method)) this.listeners.set(method, []);
    this.listeners.get(method).push(fn);
  }

  send(method, params = {}) {
    const id = this.nextId++;
    this.ws.send(JSON.stringify({ id, method, params }));
    return new Promise((resolve, reject) => this.pending.set(id, { resolve, reject }));
  }

  async eval(expression) {
    const res = await this.send("Runtime.evaluate", {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    if (res.exceptionDetails) {
      throw new Error(`JS error: ${JSON.stringify(res.exceptionDetails)}`);
    }
    return res.result?.value;
  }

  close() {
    this.ws.close();
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitFor(cdp, jsCondition, { timeoutMs = 45000, label = "condition" } = {}) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const ok = await cdp.eval(`Boolean(${jsCondition})`);
    if (ok) return;
    await sleep(250);
  }
  throw new Error(`Timed out waiting for: ${label}`);
}

async function openTarget(url) {
  const encoded = encodeURIComponent(url);
  const res = await fetch(`${CDP_URL}/json/new?${encoded}`, { method: "PUT" });
  if (!res.ok) throw new Error(`Failed to open CDP target: ${res.status}`);
  return res.json();
}

const targets = await (await fetch(`${CDP_URL}/json/list`)).json();
const appTarget = targets.find((t) => t.type === "page");
if (!appTarget) throw new Error("No browser page target found");

const appCdp = new CdpSession(appTarget.webSocketDebuggerUrl);
await appCdp.connect();
await appCdp.send("Page.enable");
await appCdp.send("Runtime.enable");
await appCdp.send("Emulation.setDeviceMetricsOverride", {
  width: 1280,
  height: 720,
  deviceScaleFactor: 1,
  mobile: false,
});

let recCdp = null;
let frameCount = 0;
if (RECORD_OUT) {
  const recorderHtml = `<!doctype html><html><body><canvas id="c" width="1280" height="720"></canvas><script>
    const canvas = document.getElementById("c");
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#102a43"; ctx.fillRect(0, 0, 1280, 720);
    const stream = canvas.captureStream(15);
    const mime = MediaRecorder.isTypeSupported("video/webm;codecs=vp9")
      ? "video/webm;codecs=vp9" : "video/webm;codecs=vp8";
    const chunks = [];
    const rec = new MediaRecorder(stream, { mimeType: mime, videoBitsPerSecond: 1800000 });
    rec.ondataavailable = (e) => { if (e.data && e.data.size > 0) chunks.push(e.data); };
    rec.start(250);
    window.__drawFrame = (b64) => new Promise((resolve) => {
      const img = new Image();
      img.onload = () => { ctx.drawImage(img, 0, 0, 1280, 720); resolve(true); };
      img.onerror = () => resolve(false);
      img.src = "data:image/jpeg;base64," + b64;
    });
    window.__finishRec = () => new Promise((resolve) => {
      rec.onstop = async () => {
        const blob = new Blob(chunks, { type: mime });
        const buf = await blob.arrayBuffer();
        const bytes = new Uint8Array(buf);
        let bin = "";
        for (let i = 0; i < bytes.length; i += 0x8000) {
          bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
        }
        resolve({ mime, size: bytes.length, base64: btoa(bin) });
      };
      rec.stop();
    });
  </script></body></html>`;
  const recTarget = await openTarget("data:text/html;charset=utf-8," + encodeURIComponent(recorderHtml));
  recCdp = new CdpSession(recTarget.webSocketDebuggerUrl);
  await recCdp.connect();
  await recCdp.send("Runtime.enable");
  await sleep(300);

  let drawing = Promise.resolve();
  appCdp.on("Page.screencastFrame", (params) => {
    frameCount++;
    appCdp.send("Page.screencastFrameAck", { sessionId: params.sessionId }).catch(() => {});
    drawing = drawing.then(() =>
      recCdp.eval(`window.__drawFrame(${JSON.stringify(params.data)})`).catch(() => {}),
    );
  });
  await appCdp.send("Page.startScreencast", {
    format: "jpeg",
    quality: 86,
    maxWidth: 1280,
    maxHeight: 720,
    everyNthFrame: 1,
  });
}

const checks = [];
async function recordStep(name, fn) {
  const t0 = Date.now();
  const detail = await fn();
  checks.push({ step: name, passed: true, duration_ms: Date.now() - t0, detail });
}

try {
  await recordStep("load_app_and_health", async () => {
    await appCdp.send("Page.navigate", { url: APP_URL });
    await waitFor(appCdp, 'document.querySelector("#connectionChip.is-online")', {
      label: "service online chip",
    });
    await appCdp.eval("localStorage.clear();");
    await appCdp.send("Page.reload");
    await waitFor(appCdp, 'document.querySelector("#connectionChip.is-online")', {
      label: "service online after clean storage",
    });
    await sleep(900);
    return "online";
  });

  await recordStep("chinese_streaming_qa_and_citation_jump", async () => {
    await appCdp.eval(`(() => {
      const input = document.querySelector("#questionInput");
      input.value = "Acme 生产环境备份保留多久？";
      document.querySelector("#qaForm").requestSubmit();
    })()`);
    await waitFor(
      appCdp,
      'document.querySelectorAll(".message.assistant:not(.welcome-message)").length >= 1 && !document.querySelector("#askButton").disabled',
      { timeoutMs: 60000, label: "first streaming answer" },
    );
    await sleep(600);
    const info = await appCdp.eval(`(() => {
      const msg = [...document.querySelectorAll(".message.assistant:not(.welcome-message)")].at(-1);
      const status = msg.querySelector('[data-role="status"]')?.textContent || "";
      const model = msg.querySelector('[data-role="model"]')?.textContent || "";
      const text = msg.querySelector('[data-role="text"]')?.textContent || "";
      const trace = msg.querySelector('[data-role="trace"]')?.textContent || "";
      const citeBtn = msg.querySelector("[data-citation]");
      if (citeBtn) citeBtn.click();
      return { status, model, text, trace, hasCite: Boolean(citeBtn) };
    })()`);
    await sleep(1000);
    const focused = await appCdp.eval(
      'Boolean(document.querySelector(".evidence-card.is-focused") && document.querySelector(".evidence-card.is-focused mark"))',
    );
    if (info.status !== "已引用回答" || !info.text.includes("35") || !focused) {
      throw new Error(`Unexpected Turn 1 result: ${JSON.stringify({ info, focused })}`);
    }
    return { status: info.status, model: info.model, trace: info.trace, focused };
  });

  await recordStep("chinese_multiturn_coreference", async () => {
    await appCdp.eval(`(() => {
      const input = document.querySelector("#questionInput");
      input.value = "它的恢复演练周期是多久？";
      document.querySelector("#qaForm").requestSubmit();
    })()`);
    await waitFor(
      appCdp,
      'document.querySelectorAll(".message.assistant:not(.welcome-message)").length >= 2 && !document.querySelector("#askButton").disabled',
      { timeoutMs: 60000, label: "second multi-turn answer" },
    );
    await sleep(1000);
    const info = await appCdp.eval(`(() => {
      const msg = [...document.querySelectorAll(".message.assistant:not(.welcome-message)")].at(-1);
      return {
        status: msg.querySelector('[data-role="status"]')?.textContent || "",
        text: msg.querySelector('[data-role="text"]')?.textContent || "",
        extra: msg.querySelector('[data-role="extra"]')?.textContent || "",
      };
    })()`);
    if (info.status !== "已引用回答" || !info.extra.includes("多轮消解")) {
      throw new Error(`Unexpected Turn 2 result: ${JSON.stringify(info)}`);
    }
    return { status: info.status, resolved_shown: info.extra.includes("多轮消解") };
  });

  await recordStep("chat_history_persists_across_reload", async () => {
    await appCdp.send("Page.reload");
    await waitFor(
      appCdp,
      'document.querySelectorAll(".message.assistant:not(.welcome-message)").length === 2',
      { label: "persisted chat history after reload" },
    );
    await sleep(900);
    return { restored_turns: 2 };
  });

  await recordStep("acl_refusal_as_acme_sales", async () => {
    await appCdp.eval(`(() => {
      const preset = document.querySelector("#identityPreset");
      preset.value = "tenant-acme|acme-sales-1|all,sales|employee";
      preset.dispatchEvent(new Event("change"));
      const input = document.querySelector("#questionInput");
      input.value = "Acme 生产环境备份保留多久？";
      document.querySelector("#qaForm").requestSubmit();
    })()`);
    await waitFor(
      appCdp,
      'document.querySelectorAll(".message.assistant:not(.welcome-message)").length >= 1 && !document.querySelector("#askButton").disabled',
      { timeoutMs: 45000, label: "ACL refusal answer" },
    );
    await sleep(1200);
    const info = await appCdp.eval(`(() => {
      const msg = [...document.querySelectorAll(".message.assistant:not(.welcome-message)")].at(-1);
      return {
        status: msg.querySelector('[data-role="status"]')?.textContent || "",
        evidenceCount: document.querySelector("#evidenceCount")?.textContent || "",
      };
    })()`);
    if (!info.status.includes("已拒答") || info.evidenceCount !== "0") {
      throw new Error(`ACL refusal failed: ${JSON.stringify(info)}`);
    }
    return info;
  });

  await recordStep("document_management_reconcile_and_audit_log", async () => {
    await appCdp.eval(`(() => {
      const preset = document.querySelector("#identityPreset");
      preset.value = "tenant-acme|acme-ops-1|all,ops,payments|tenant_admin";
      preset.dispatchEvent(new Event("change"));
      document.querySelector('.nav-item[data-view="documents"]').click();
    })()`);
    await waitFor(appCdp, 'document.querySelectorAll("#documentsList .doc-card").length >= 3', {
      label: "documents list populated",
    });
    await sleep(1000);
    await appCdp.eval('document.querySelector("#reconcileIndex").click();');
    await waitFor(appCdp, 'document.querySelectorAll("#auditList .audit-row").length >= 1', {
      label: "audit row after reconcile",
    });
    await sleep(1400);
    const summary = await appCdp.eval(`(() => ({
      docs: document.querySelectorAll("#documentsList .doc-card").length,
      revisions: document.querySelectorAll("#documentsList .revision-row").length,
      auditRows: document.querySelectorAll("#auditList .audit-row").length,
      firstAudit: document.querySelector("#auditList .audit-row .source-tag")?.textContent || "",
    }))()`);
    if (summary.docs < 3 || summary.auditRows < 1 || summary.firstAudit !== "reconcile_index") {
      throw new Error(`Document management check failed: ${JSON.stringify(summary)}`);
    }
    return summary;
  });
} finally {
  if (recCdp && RECORD_OUT) {
    await sleep(500);
    await appCdp.send("Page.stopScreencast").catch(() => {});
    const video = await recCdp.eval("window.__finishRec()");
    const outPath = path.resolve(RECORD_OUT);
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    fs.writeFileSync(outPath, Buffer.from(video.base64, "base64"));
    checks.push({
      step: "save_live_demo_webm",
      passed: video.size > 20000,
      detail: { output: outPath, mime: video.mime, size: video.size, frames: frameCount },
    });
    recCdp.close();
  }
  appCdp.close();
}

console.log(JSON.stringify({ app_url: APP_URL, passed: true, checks }, null, 2));
