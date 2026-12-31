(() => {
  "use strict";

  const STORAGE_KEY = "atlasops.identity.v2";
  const CHAT_STORAGE_PREFIX = "atlasops.chat.v2::";
  const MAX_HISTORY = 10;
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

  const elements = {
    preset: $("#identityPreset"),
    tenant: $("#tenantId"),
    user: $("#userId"),
    groups: $("#userGroups"),
    role: $("#userRole"),
    connection: $("#connectionChip"),
    views: $$(".view"),
    navItems: $$(".nav-item"),
    form: $("#qaForm"),
    input: $("#questionInput"),
    topK: $("#topK"),
    ask: $("#askButton"),
    messages: $("#messages"),
    clear: $("#clearChat"),
    evidenceList: $("#evidenceList"),
    evidenceEmpty: $("#evidenceEmpty"),
    evidenceCount: $("#evidenceCount"),
    toast: $("#toast"),
  };

  const initialWelcome = elements.messages.innerHTML;
  let questionHistory = [];
  let savedTurns = [];
  let docsController = null;

  function escapeHtml(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#039;");
  }

  function toast(message, kind = "info") {
    elements.toast.textContent = message;
    elements.toast.classList.toggle("is-error", kind === "error");
    elements.toast.classList.add("is-visible");
    window.clearTimeout(toast.timer);
    toast.timer = window.setTimeout(
      () => elements.toast.classList.remove("is-visible"),
      3200,
    );
  }

  function identityHeaders() {
    const tenant = elements.tenant.value.trim();
    const user = elements.user.value.trim();
    const groups = elements.groups.value.trim();
    const role = elements.role?.value || "employee";
    if (!tenant || !user) {
      throw new Error("请先填写 Tenant 和 User 开发身份。");
    }
    return {
      "X-Atlas-Tenant-Id": tenant,
      "X-Atlas-User-Id": user,
      "X-Atlas-Groups": groups,
      "X-Atlas-Role": role,
    };
  }

  function chatStorageKey() {
    return `${CHAT_STORAGE_PREFIX}${elements.tenant.value.trim()}::${elements.user.value.trim()}`;
  }

  function persistChat() {
    try {
      localStorage.setItem(
        chatStorageKey(),
        JSON.stringify({
          history: questionHistory.slice(-MAX_HISTORY),
          turns: savedTurns.slice(-MAX_HISTORY),
        }),
      );
    } catch {
      // ignore quota errors
    }
  }

  function restoreChatForIdentity() {
    elements.messages.innerHTML = initialWelcome;
    elements.evidenceList.replaceChildren();
    elements.evidenceEmpty.hidden = false;
    elements.evidenceCount.textContent = "0";
    questionHistory = [];
    savedTurns = [];
    try {
      const raw = localStorage.getItem(chatStorageKey());
      if (!raw) return;
      const parsed = JSON.parse(raw);
      if (!parsed || !Array.isArray(parsed.turns)) return;
      questionHistory = Array.isArray(parsed.history) ? parsed.history.slice(-MAX_HISTORY) : [];
      savedTurns = parsed.turns.slice(-MAX_HISTORY);
      for (const turn of savedTurns) {
        addUserMessage(turn.question);
        const article = createStreamingMessage();
        finalizeMessage(article, turn.answer);
      }
      if (savedTurns.length) {
        renderEvidence(savedTurns[savedTurns.length - 1].answer);
      }
    } catch {
      localStorage.removeItem(chatStorageKey());
    }
  }

  async function apiRequest(url, options = {}) {
    const headers = { ...identityHeaders(), ...(options.headers || {}) };
    const response = await fetch(url, { ...options, headers });
    const contentType = response.headers.get("content-type") || "";
    const payload = contentType.includes("application/json")
      ? await response.json()
      : await response.text();
    if (!response.ok) {
      const detail =
        typeof payload === "object" && payload
          ? payload.detail || JSON.stringify(payload)
          : payload;
      throw new Error(detail || `请求失败（${response.status}）`);
    }
    return payload;
  }

  async function checkHealth() {
    try {
      const response = await fetch("/health", { cache: "no-store" });
      if (!response.ok) throw new Error("offline");
      elements.connection.className = "connection-chip is-online";
      $("span", elements.connection).textContent = "服务在线";
    } catch {
      elements.connection.className = "connection-chip is-offline";
      $("span", elements.connection).textContent = "服务离线";
    }
  }

  function saveIdentity() {
    const payload = {
      preset: elements.preset.value,
      tenant: elements.tenant.value.trim(),
      user: elements.user.value.trim(),
      groups: elements.groups.value.trim(),
      role: elements.role?.value || "employee",
    };
    localStorage.setItem(STORAGE_KEY, JSON.stringify(payload));
  }

  function restoreIdentity() {
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEY));
      if (!saved) return;
      elements.preset.value = saved.preset || "custom";
      elements.tenant.value = saved.tenant || "tenant-acme";
      elements.user.value = saved.user || "acme-ops-1";
      elements.groups.value = saved.groups || "all,ops,payments";
      if (elements.role && saved.role) elements.role.value = saved.role;
    } catch {
      localStorage.removeItem(STORAGE_KEY);
    }
  }

  function applyPreset() {
    const value = elements.preset.value;
    if (value === "custom") return;
    const [tenant, user, groups, role] = value.split("|");
    elements.tenant.value = tenant;
    elements.user.value = user;
    elements.groups.value = groups;
    if (elements.role && role) elements.role.value = role;
    saveIdentity();
    restoreChatForIdentity();
    docsController?.refresh();
  }

  function setView(name) {
    elements.views.forEach((view) => {
      view.classList.toggle("is-active", view.id === `${name}View`);
    });
    elements.navItems.forEach((item) => {
      item.classList.toggle("is-active", item.dataset.view === name);
    });
    if (name === "chat") window.setTimeout(() => elements.input.focus(), 50);
    if (name === "documents") docsController?.refresh();
  }

  function scrollMessages() {
    elements.messages.scrollTop = elements.messages.scrollHeight;
  }

  function addUserMessage(question) {
    const article = document.createElement("article");
    article.className = "message user";
    article.innerHTML = `
      <div class="message-body">
        <div class="message-meta"><span>你</span></div>
        <p>${escapeHtml(question)}</p>
      </div>`;
    elements.messages.append(article);
    scrollMessages();
  }

  function createStreamingMessage() {
    const article = document.createElement("article");
    article.className = "message assistant";
    article.innerHTML = `
      <div class="avatar">A</div>
      <div class="message-body">
        <div class="message-meta">
          <strong>AtlasOps</strong>
          <span class="status-pill" data-role="status">检索与生成中</span>
          <span data-role="model"></span>
        </div>
        <p data-role="text"><span class="typing-dots"><i></i><i></i><i></i></span></p>
        <div class="trace-line" data-role="trace">⏱ 等待阶段事件…</div>
        <div data-role="extra"></div>
      </div>`;
    elements.messages.append(article);
    scrollMessages();
    return article;
  }

  function statusClass(answer) {
    if (answer.status === "answered") return "status-pill";
    if (answer.status === "insufficient_evidence") return "status-pill warn";
    return "status-pill error";
  }

  function statusLabel(answer) {
    const labels = {
      answered: "已引用回答",
      insufficient_evidence: "证据不足 · 已拒答",
      citation_validation_failed: "引用校验失败",
      request_failed: "请求失败",
    };
    return labels[answer.status] || answer.status;
  }

  function formatCitationText(text) {
    return escapeHtml(text).replace(
      /\[(S\d+)\]/g,
      '<button type="button" class="citation-chip" data-citation="$1">$&</button>',
    );
  }

  function formatTrace(spans) {
    return spans
      .map((span) => `${escapeHtml(span.stage)} ${Number(span.duration_ms).toFixed(1)}ms`)
      .join(" · ");
  }

  function finalizeMessage(article, answer) {
    const statusEl = $('[data-role="status"]', article);
    const modelEl = $('[data-role="model"]', article);
    const textEl = $('[data-role="text"]', article);
    const traceEl = $('[data-role="trace"]', article);
    const extraEl = $('[data-role="extra"]', article);

    statusEl.className = statusClass(answer);
    statusEl.textContent = statusLabel(answer);
    modelEl.textContent = answer.model || "";
    textEl.innerHTML = formatCitationText(answer.answer);

    const traceParts = [];
    const traceText = formatTrace(answer.trace || []);
    if (traceText) traceParts.push(`⏱ ${traceText}`);
    if (answer.ttft_ms != null) traceParts.push(`TTFT ${Number(answer.ttft_ms).toFixed(0)}ms`);
    if (answer.usage?.total_tokens) traceParts.push(`${answer.usage.total_tokens} tok`);
    traceEl.textContent = traceParts.join(" · ");
    traceEl.hidden = !traceParts.length;

    const parts = [];
    if (answer.resolution && answer.resolution !== "unchanged" && answer.resolved_query) {
      parts.push(
        `<p class="evidence-meta">多轮消解：${escapeHtml(answer.resolved_query)}</p>`,
      );
    }
    if (answer.validation_errors?.length) {
      parts.push(
        `<p class="evidence-meta">校验信息：${escapeHtml(answer.validation_errors.join(", "))}</p>`,
      );
    }
    const citations = (answer.citations || [])
      .map(
        (citation) =>
          `<button type="button" class="citation-chip" data-citation="${escapeHtml(citation.source_id)}" title="跳转到 ${escapeHtml(citation.logical_document_id)}">${escapeHtml(citation.source_id)} · ${escapeHtml(citation.logical_document_id)}</button>`,
      )
      .join("");
    if (citations) {
      parts.push(`<div class="citation-row">${citations}</div>`);
    }
    extraEl.innerHTML = parts.join("");
    scrollMessages();
  }

  function highlightQuote(text, quote) {
    const safeText = String(text ?? "");
    const safeQuote = String(quote ?? "").trim();
    if (!safeQuote) return escapeHtml(safeText);
    const index = safeText.indexOf(safeQuote);
    if (index < 0) return escapeHtml(safeText);
    return (
      escapeHtml(safeText.slice(0, index)) +
      `<mark>${escapeHtml(safeText.slice(index, index + safeQuote.length))}</mark>` +
      escapeHtml(safeText.slice(index + safeQuote.length))
    );
  }

  function renderEvidence(answer) {
    const evidence = answer.evidence || [];
    const citations = new Map(
      (answer.citations || []).map((citation) => [citation.source_id, citation]),
    );
    elements.evidenceList.replaceChildren();
    elements.evidenceCount.textContent = String(evidence.length);
    elements.evidenceEmpty.hidden = evidence.length > 0;
    if (!evidence.length) return;

    evidence.forEach((item) => {
      const citation = citations.get(item.source_id);
      const card = document.createElement("article");
      card.className = `evidence-card${item.cited ? " is-cited" : ""}`;
      card.id = `evidence-${item.source_id}`;
      card.dataset.sourceId = item.source_id;
      const pages = item.page_start
        ? `p.${item.page_start}${item.page_end && item.page_end !== item.page_start ? `–${item.page_end}` : ""}`
        : "page n/a";
      const heading = (item.heading_path || []).join(" / ") || "未命名章节";
      card.innerHTML = `
        <div class="evidence-top">
          <span class="source-tag">${escapeHtml(item.source_id)}</span>
          ${item.cited ? '<span class="status-pill">已引用</span>' : ""}
          <span class="evidence-meta">score ${Number(item.score).toFixed(3)}</span>
        </div>
        <h3>${escapeHtml(heading)}</h3>
        <div class="evidence-meta">
          <span>${escapeHtml(item.logical_document_id)}</span>
          <span>· ${escapeHtml(item.revision_id)}</span>
          <span>· ${escapeHtml(pages)}</span>
        </div>
        <p class="evidence-text">${highlightQuote(item.text, citation?.quote)}</p>`;
      elements.evidenceList.append(card);
    });
  }

  function focusEvidence(sourceId) {
    const card = $(`#evidence-${CSS.escape(sourceId)}`);
    if (!card) {
      toast(`当前回答没有 ${sourceId} 对应的证据。`, "error");
      return;
    }
    $$(".evidence-card").forEach((item) => item.classList.remove("is-focused"));
    card.classList.add("is-focused");
    card.scrollIntoView({ behavior: "smooth", block: "center" });
    card.focus?.({ preventScroll: true });
  }

  function parseSseBlock(block) {
    let eventName = "message";
    const dataLines = [];
    for (const rawLine of block.split(/\r?\n/)) {
      if (rawLine.startsWith("event:")) eventName = rawLine.slice(6).trim();
      else if (rawLine.startsWith("data:")) dataLines.push(rawLine.slice(5).trim());
    }
    if (!dataLines.length) return null;
    return { event: eventName, data: JSON.parse(dataLines.join("\n")) };
  }

  async function streamQuestion(question, history, topK, handlers) {
    const response = await fetch("/api/v1/qa/stream", {
      method: "POST",
      headers: {
        ...identityHeaders(),
        "Content-Type": "application/json",
        Accept: "text/event-stream",
      },
      body: JSON.stringify({ question, history, top_k: topK }),
    });
    if (!response.ok) {
      const text = await response.text();
      let detail = text;
      try {
        const parsed = JSON.parse(text);
        detail = parsed.detail || text;
      } catch {
        // plain error text
      }
      throw new Error(detail || `请求失败（${response.status}）`);
    }
    if (!response.body) throw new Error("浏览器不支持流式响应。");
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      if (value) buffer += decoder.decode(value, { stream: !done });
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() || "";
      for (const block of blocks) {
        if (!block.trim()) continue;
        const parsed = parseSseBlock(block);
        if (parsed) handlers(parsed.event, parsed.data);
      }
      if (done) break;
    }
    if (buffer.trim()) {
      const parsed = parseSseBlock(buffer);
      if (parsed) handlers(parsed.event, parsed.data);
    }
  }

  async function submitQuestion(event) {
    event.preventDefault();
    const question = elements.input.value.trim();
    if (!question || elements.ask.disabled) return;
    try {
      identityHeaders();
    } catch (error) {
      toast(error.message, "error");
      return;
    }
    const history = questionHistory.slice(-MAX_HISTORY);
    addUserMessage(question);
    elements.input.value = "";
    elements.ask.disabled = true;

    const article = createStreamingMessage();
    const textEl = $('[data-role="text"]', article);
    const traceEl = $('[data-role="trace"]', article);
    const liveSpans = [];
    let streamedText = "";
    let finalAnswer = null;
    let streamError = null;

    try {
      await streamQuestion(question, history, Number(elements.topK.value), (evt, data) => {
        if (evt === "trace") {
          liveSpans.push(data);
          traceEl.textContent = `⏱ ${formatTrace(liveSpans)}`;
          scrollMessages();
        } else if (evt === "token") {
          if (!streamedText) {
            const statusEl = $('[data-role="status"]', article);
            if (statusEl) statusEl.textContent = "流式生成中";
          }
          streamedText += data.text || "";
          textEl.textContent = streamedText;
          scrollMessages();
        } else if (evt === "answer") {
          finalAnswer = data;
          finalizeMessage(article, data);
          renderEvidence(data);
        } else if (evt === "error") {
          streamError = data.detail || "流式生成失败";
        }
      });
      if (streamError) throw new Error(streamError);
      if (!finalAnswer) throw new Error("未收到完整回答事件。");
      questionHistory.push(question);
      savedTurns.push({ question, answer: finalAnswer });
      if (questionHistory.length > MAX_HISTORY) {
        questionHistory = questionHistory.slice(-MAX_HISTORY);
        savedTurns = savedTurns.slice(-MAX_HISTORY);
      }
      persistChat();
    } catch (error) {
      finalizeMessage(article, {
        status: "request_failed",
        answer: `请求失败：${error.message}`,
        citations: [],
        evidence: [],
        trace: liveSpans,
        validation_errors: ["request_failed"],
      });
      toast(error.message, "error");
    } finally {
      elements.ask.disabled = false;
      elements.input.focus();
    }
  }

  function resetChat() {
    elements.messages.innerHTML = initialWelcome;
    elements.evidenceList.replaceChildren();
    elements.evidenceEmpty.hidden = false;
    elements.evidenceCount.textContent = "0";
    questionHistory = [];
    savedTurns = [];
    localStorage.removeItem(chatStorageKey());
  }

  function bindEvents() {
    elements.preset.addEventListener("change", applyPreset);
    [elements.tenant, elements.user, elements.groups, elements.role]
      .filter(Boolean)
      .forEach((input) => {
        input.addEventListener("change", () => {
          elements.preset.value = "custom";
          saveIdentity();
          restoreChatForIdentity();
          docsController?.refresh();
        });
      });
    elements.navItems.forEach((item) => {
      item.addEventListener("click", () => setView(item.dataset.view));
    });
    elements.form.addEventListener("submit", submitQuestion);
    elements.input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        elements.form.requestSubmit();
      }
    });
    elements.clear.addEventListener("click", resetChat);
    elements.messages.addEventListener("click", (event) => {
      const prompt = event.target.closest("[data-question]");
      if (prompt) {
        elements.input.value = prompt.dataset.question;
        elements.form.requestSubmit();
        return;
      }
      const citation = event.target.closest("[data-citation]");
      if (citation) focusEvidence(citation.dataset.citation);
    });
  }

  restoreIdentity();
  bindEvents();
  checkHealth();
  setView("chat");
  window.AtlasCore = Object.freeze({
    $,
    escapeHtml,
    identityHeaders,
    apiRequest,
    toast,
    setView,
  });
  window.AtlasUpload.init();
  docsController = window.AtlasDocuments?.init() || null;
  restoreChatForIdentity();
})();
