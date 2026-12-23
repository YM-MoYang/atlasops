(() => {
  "use strict";

  const STORAGE_KEY = "atlasops.identity.v1";
  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

  const elements = {
    preset: $("#identityPreset"),
    tenant: $("#tenantId"),
    user: $("#userId"),
    groups: $("#userGroups"),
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
  let focusedSourceId = null;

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
    if (!tenant || !user) {
      throw new Error("请先填写 Tenant 和 User 开发身份。");
    }
    return {
      "X-Atlas-Tenant-Id": tenant,
      "X-Atlas-User-Id": user,
      "X-Atlas-Groups": groups,
    };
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
    } catch {
      localStorage.removeItem(STORAGE_KEY);
    }
  }

  function applyPreset() {
    const value = elements.preset.value;
    if (value === "custom") return;
    const [tenant, user, groups] = value.split("|");
    elements.tenant.value = tenant;
    elements.user.value = user;
    elements.groups.value = groups;
    saveIdentity();
  }

  function setView(name) {
    elements.views.forEach((view) => {
      view.classList.toggle("is-active", view.id === `${name}View`);
    });
    elements.navItems.forEach((item) => {
      item.classList.toggle("is-active", item.dataset.view === name);
    });
    if (name === "chat") window.setTimeout(() => elements.input.focus(), 50);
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

  function addLoadingMessage() {
    const article = document.createElement("article");
    article.className = "message assistant";
    article.id = "loadingMessage";
    article.innerHTML = `
      <div class="avatar">A</div>
      <div class="message-body">
        <div class="message-meta"><strong>AtlasOps</strong><span>检索与校验中</span></div>
        <div class="typing-dots"><i></i><i></i><i></i></div>
      </div>`;
    elements.messages.append(article);
    scrollMessages();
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
    };
    return labels[answer.status] || answer.status;
  }

  function formatCitationText(text) {
    return escapeHtml(text).replace(
      /\[(S\d+)\]/g,
      '<button type="button" class="citation-chip" data-citation="$1">$&</button>',
    );
  }

  function addAssistantMessage(answer) {
    $("#loadingMessage")?.remove();
    const article = document.createElement("article");
    article.className = "message assistant";
    const citations = (answer.citations || [])
      .map(
        (citation) =>
          `<button type="button" class="citation-chip" data-citation="${escapeHtml(citation.source_id)}" title="跳转到 ${escapeHtml(citation.logical_document_id)}">${escapeHtml(citation.source_id)} · ${escapeHtml(citation.logical_document_id)}</button>`,
      )
      .join("");
    const details = answer.validation_errors?.length
      ? `<p class="evidence-meta">校验信息：${escapeHtml(answer.validation_errors.join(", "))}</p>`
      : "";
    const trace = (answer.trace || [])
      .map((span) => `${escapeHtml(span.stage)} ${Number(span.duration_ms).toFixed(1)}ms`)
      .join(" · ");
    article.innerHTML = `
      <div class="avatar">A</div>
      <div class="message-body">
        <div class="message-meta">
          <strong>AtlasOps</strong>
          <span class="${statusClass(answer)}">${escapeHtml(statusLabel(answer))}</span>
          ${answer.model ? `<span>${escapeHtml(answer.model)}</span>` : ""}
        </div>
        <p>${formatCitationText(answer.answer)}</p>
        ${trace ? `<div class="trace-line">⏱ ${trace}</div>` : ""}
        ${details}
        ${citations ? `<div class="citation-row">${citations}</div>` : ""}
      </div>`;
    elements.messages.append(article);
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
    focusedSourceId = null;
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
    focusedSourceId = sourceId;
    card.scrollIntoView({ behavior: "smooth", block: "center" });
    card.focus?.({ preventScroll: true });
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
    addUserMessage(question);
    elements.input.value = "";
    elements.ask.disabled = true;
    addLoadingMessage();
    try {
      const answer = await apiRequest("/api/v1/qa/answer", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, top_k: Number(elements.topK.value) }),
      });
      addAssistantMessage(answer);
      renderEvidence(answer);
    } catch (error) {
      $("#loadingMessage")?.remove();
      addAssistantMessage({
        status: "request_failed",
        answer: `请求失败：${error.message}`,
        citations: [],
        evidence: [],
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
    focusedSourceId = null;
  }

  function bindEvents() {
    elements.preset.addEventListener("change", applyPreset);
    [elements.tenant, elements.user, elements.groups].forEach((input) => {
      input.addEventListener("input", () => {
        elements.preset.value = "custom";
        saveIdentity();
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
})();
