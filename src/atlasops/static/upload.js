(() => {
  "use strict";

  function init() {
    const {
      $,
      escapeHtml,
      identityHeaders,
      apiRequest,
      toast,
      setView,
    } = window.AtlasCore;
    const elements = {
      form: $("#uploadForm"),
      button: $("#uploadButton"),
      fileInput: $("#documentFile"),
      dropzone: $("#dropzone"),
      fileLabel: $("#fileLabel"),
      logicalId: $("#logicalDocumentId"),
      title: $("#documentTitle"),
      acl: $("#aclGroups"),
      placeholder: $("#uploadPlaceholder"),
      result: $("#uploadResult"),
    };
    let pollTimer = null;

    function setFile(file) {
      if (!file) {
        elements.fileLabel.textContent = "选择或拖入文档";
        return;
      }
      elements.fileLabel.textContent = file.name;
      const base = file.name
        .replace(/\.[^.]+$/, "")
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "-");
      if (!elements.logicalId.value) elements.logicalId.value = base;
      if (!elements.title.value) elements.title.value = base.replaceAll("-", " ");
    }

    function handleDrop(event) {
      event.preventDefault();
      elements.dropzone.classList.remove("is-dragging");
      const [file] = event.dataTransfer.files;
      if (!file) return;
      const transfer = new DataTransfer();
      transfer.items.add(file);
      elements.fileInput.files = transfer.files;
      setFile(file);
    }

    function stepHtml(status) {
      const order = ["queued", "running", "succeeded"];
      const labels = ["排队", "摄取", "完成"];
      const failed = status === "failed";
      return `<div class="job-steps">${labels
        .map((label, index) => {
          let className = "job-step";
          if (failed && index === 2) className += " is-failed";
          else if (
            status === "succeeded" ||
            order.indexOf(status) > index
          ) {
            className += " is-done";
          } else if (order[index] === status) {
            className += " is-current";
          }
          return `<div class="${className}">${label}</div>`;
        })
        .join("")}</div>`;
    }

    function renderUpload(upload, job = null) {
      elements.placeholder.hidden = true;
      elements.result.hidden = false;
      const status = job?.status || upload.status || "queued";
      const error = job?.error_message
        ? `<div class="job-detail">失败原因：${escapeHtml(job.error_message)}</div>`
        : "";
      const counts = `${upload.parent_count} parent · ${upload.child_count} child`;
      elements.result.innerHTML = `
        <div class="summary-grid">
          <div class="summary-item"><span>Revision</span><strong>${escapeHtml(upload.revision_id)}</strong></div>
          <div class="summary-item"><span>Job</span><strong>${escapeHtml(upload.job_id || "n/a")}</strong></div>
          <div class="summary-item"><span>Logical document</span><strong>${escapeHtml(upload.logical_document_id)}</strong></div>
          <div class="summary-item"><span>Media type</span><strong>${escapeHtml(upload.media_type)}</strong></div>
          <div class="summary-item"><span>Checksum</span><strong>${escapeHtml(upload.checksum.slice(0, 16))}…</strong></div>
          <div class="summary-item"><span>Chunks</span><strong>${escapeHtml(counts)}</strong></div>
        </div>
        ${upload.deduplicated ? '<div class="job-detail">SHA-256 去重命中：复用已有 revision 与摄取任务。</div>' : ""}
        ${stepHtml(status)}
        <div class="job-detail">状态：<strong>${escapeHtml(status)}</strong>${job ? ` · attempts ${job.attempts}${job.duration_ms != null ? ` · ${job.duration_ms} ms` : ""}` : ""}</div>
        ${error}
        <div class="job-actions">
          ${status === "failed" && upload.job_id ? '<button class="ghost-button" id="retryJob" type="button">重试摄取</button>' : ""}
          <button class="ghost-button" id="backToChat" type="button">前往问答</button>
        </div>`;
      $("#retryJob")?.addEventListener("click", () =>
        retryJob(upload.job_id, upload),
      );
      $("#backToChat")?.addEventListener("click", () => setView("chat"));
    }

    async function pollJob(jobId, upload) {
      window.clearTimeout(pollTimer);
      try {
        const job = await apiRequest(
          `/api/v1/ingestion-jobs/${encodeURIComponent(jobId)}`,
        );
        renderUpload(upload, job);
        if (job.status === "queued" || job.status === "running") {
          pollTimer = window.setTimeout(() => pollJob(jobId, upload), 1000);
        }
      } catch (error) {
        toast(`任务状态读取失败：${error.message}`, "error");
      }
    }

    async function retryJob(jobId, upload) {
      try {
        const job = await apiRequest(
          `/api/v1/ingestion-jobs/${encodeURIComponent(jobId)}/retry`,
          { method: "POST" },
        );
        renderUpload(upload, job);
        pollJob(jobId, upload);
      } catch (error) {
        toast(`重试失败：${error.message}`, "error");
      }
    }

    async function submitUpload(event) {
      event.preventDefault();
      if (elements.button.disabled) return;
      try {
        identityHeaders();
      } catch (error) {
        toast(error.message, "error");
        return;
      }
      if (!elements.fileInput.files.length) {
        toast("请选择要上传的文档。", "error");
        return;
      }
      const body = new FormData();
      body.append("file", elements.fileInput.files[0]);
      body.append("logical_document_id", elements.logicalId.value.trim());
      body.append("title", elements.title.value.trim());
      body.append("acl_groups", elements.acl.value.trim());
      elements.button.disabled = true;
      elements.button.textContent = "上传中…";
      try {
        const upload = await apiRequest("/api/v1/documents/uploads", {
          method: "POST",
          body,
        });
        renderUpload(upload);
        toast(
          upload.deduplicated
            ? "去重命中，已复用现有任务。"
            : "文档已上传并进入摄取队列。",
        );
        if (upload.job_id) pollJob(upload.job_id, upload);
      } catch (error) {
        toast(`上传失败：${error.message}`, "error");
        elements.placeholder.hidden = false;
        elements.result.hidden = true;
      } finally {
        elements.button.disabled = false;
        elements.button.textContent = "上传并开始摄取";
      }
    }

    elements.fileInput.addEventListener("change", () =>
      setFile(elements.fileInput.files[0]),
    );
    elements.dropzone.addEventListener("dragover", (event) => {
      event.preventDefault();
      elements.dropzone.classList.add("is-dragging");
    });
    elements.dropzone.addEventListener("dragleave", () =>
      elements.dropzone.classList.remove("is-dragging"),
    );
    elements.dropzone.addEventListener("drop", handleDrop);
    elements.form.addEventListener("submit", submitUpload);
  }

  window.AtlasUpload = { init };
})();
