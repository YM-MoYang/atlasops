(() => {
  "use strict";

  function init() {
    const { $, escapeHtml, apiRequest, toast } = window.AtlasCore;
    const elements = {
      list: $("#documentsList"),
      audit: $("#auditList"),
      refreshDocs: $("#refreshDocs"),
      reconcile: $("#reconcileIndex"),
      refreshAudit: $("#refreshAudit"),
    };

    function formatTime(value) {
      if (!value) return "—";
      try {
        return new Date(value).toLocaleString("zh-CN", { hour12: false });
      } catch {
        return String(value);
      }
    }

    async function activateRevision(logicalId, revisionId) {
      try {
        const res = await apiRequest(
          `/api/v1/documents/${encodeURIComponent(logicalId)}/revisions/${encodeURIComponent(revisionId)}/activate`,
          { method: "POST" },
        );
        toast(`已切换 ${res.logical_document_id} 当前版本为 ${res.revision_id}（索引 ${res.indexed_chunks} 块）。`);
        await refresh();
      } catch (error) {
        toast(`版本切换失败：${error.message}`, "error");
      }
    }

    async function deleteDocument(logicalId) {
      if (!window.confirm(`确认删除逻辑文档「${logicalId}」及其所有历史版本与向量索引？`)) {
        return;
      }
      try {
        const res = await apiRequest(
          `/api/v1/documents/${encodeURIComponent(logicalId)}`,
          { method: "DELETE" },
        );
        toast(`已删除 ${res.logical_document_id}（${res.deleted_revisions} 个版本，${res.deleted_chunks} 个块）。`);
        await refresh();
      } catch (error) {
        toast(`删除失败：${error.message}`, "error");
      }
    }

    async function reconcileIndex() {
      elements.reconcile.disabled = true;
      try {
        const res = await apiRequest("/api/v1/admin/reconcile", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ repair: true }),
        });
        toast(
          res.drift_detected
            ? `对账完成并修复：补建 ${res.reindexed_revisions} 个版本，清理 ${res.deleted_stale_revisions} 个旧版本。`
            : `对账一致：${res.db_current_revisions} 个生效版本（${res.db_child_chunks} 子块）与 Qdrant 同步。`,
        );
        await refresh();
      } catch (error) {
        toast(`索引对账失败：${error.message}`, "error");
      } finally {
        elements.reconcile.disabled = false;
      }
    }

    async function loadDocuments() {
      elements.list.innerHTML = '<div class="status-placeholder"><p>正在加载授权文档…</p></div>';
      try {
        const docs = await apiRequest("/api/v1/documents");
        if (!docs.length) {
          elements.list.innerHTML =
            '<div class="status-placeholder"><strong>当前身份下没有可访问文档</strong><p>请切换具备对应 ACL 组的身份，或在「文档上传」页导入新文档。</p></div>';
          return;
        }
        elements.list.innerHTML = docs
          .map((doc) => {
            const aclPills = (doc.acl_groups || [])
              .map((g) => `<span class="acl-pill">${escapeHtml(g)}</span>`)
              .join("");
            const revRows = (doc.revisions || [])
              .map(
                (rev) => `
                  <div class="revision-row${rev.is_current ? " is-current" : ""}">
                    <div>
                      <code>${escapeHtml(rev.revision_id)}</code>
                      ${rev.is_current ? '<span class="status-pill">当前版本</span>' : '<span class="status-pill warn">历史版本</span>'}
                      <span class="evidence-meta">${rev.chunk_count} chunks · ${escapeHtml(formatTime(rev.created_at))}</span>
                    </div>
                    ${
                      doc.can_manage && !rev.is_current
                        ? `<button type="button" class="ghost-button" data-activate-doc="${escapeHtml(doc.logical_document_id)}" data-activate-rev="${escapeHtml(rev.revision_id)}">回切为此版本</button>`
                        : ""
                    }
                  </div>`,
              )
              .join("");
            return `
              <article class="doc-card">
                <div class="doc-card-head">
                  <div>
                    <h3>${escapeHtml(doc.title)}</h3>
                    <div class="evidence-meta">
                      <code>${escapeHtml(doc.logical_document_id)}</code>
                      <span>· ${doc.revisions.length} 个版本</span>
                    </div>
                  </div>
                  <div class="doc-card-actions">
                    <div class="acl-row">${aclPills}</div>
                    ${
                      doc.can_manage
                        ? `<button type="button" class="danger-button" data-delete-doc="${escapeHtml(doc.logical_document_id)}">删除</button>`
                        : ""
                    }
                  </div>
                </div>
                <div class="revision-list">${revRows}</div>
              </article>`;
          })
          .join("");
      } catch (error) {
        elements.list.innerHTML = `<div class="status-placeholder"><strong>文档加载失败</strong><p>${escapeHtml(error.message)}</p></div>`;
      }
    }

    async function loadAuditEvents() {
      elements.audit.innerHTML = '<div class="status-placeholder"><p>正在加载审计日志…</p></div>';
      try {
        const events = await apiRequest("/api/v1/admin/audit-events?limit=25");
        if (!events.length) {
          elements.audit.innerHTML =
            '<div class="status-placeholder"><strong>暂无审计记录</strong><p>上传、版本切换、删除或索引对账后将在此留痕。</p></div>';
          return;
        }
        elements.audit.innerHTML = events
          .map(
            (ev) => `
              <article class="audit-row">
                <div class="evidence-top">
                  <span class="source-tag">${escapeHtml(ev.action)}</span>
                  <span class="status-pill${ev.outcome === "denied" ? " error" : ""}">${escapeHtml(ev.outcome)}</span>
                </div>
                <div class="evidence-meta">
                  <code>${escapeHtml(ev.resource_id)}</code>
                  <span>· ${escapeHtml(ev.user_id)} (${escapeHtml(ev.role)})</span>
                </div>
                <div class="evidence-meta">${escapeHtml(formatTime(ev.created_at))}</div>
              </article>`,
          )
          .join("");
      } catch (error) {
        elements.audit.innerHTML = `<div class="status-placeholder"><strong>仅租户管理员可查看审计日志</strong><p>${escapeHtml(error.message)}</p></div>`;
      }
    }

    async function refresh() {
      await Promise.all([loadDocuments(), loadAuditEvents()]);
    }

    elements.refreshDocs.addEventListener("click", loadDocuments);
    elements.refreshAudit.addEventListener("click", loadAuditEvents);
    elements.reconcile.addEventListener("click", reconcileIndex);
    elements.list.addEventListener("click", (event) => {
      const actBtn = event.target.closest("[data-activate-rev]");
      if (actBtn) {
        activateRevision(actBtn.dataset.activateDoc, actBtn.dataset.activateRev);
        return;
      }
      const delBtn = event.target.closest("[data-delete-doc]");
      if (delBtn) deleteDocument(delBtn.dataset.deleteDoc);
    });

    return { refresh };
  }

  window.AtlasDocuments = { init };
})();
