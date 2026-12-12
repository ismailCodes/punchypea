(() => {
  const root = document.getElementById("drive-indexer-root");
  if (!root) return;

  const csrfToken = root.dataset.csrfToken || "";
  const urls = {
    status: root.dataset.statusUrl,
    folders: root.dataset.foldersUrl,
    estimate: root.dataset.estimateUrl,
    estimateStart: root.dataset.estimateStartUrl,
    estimateStatusTpl: root.dataset.estimateStatusUrlTemplate,
    start: root.dataset.startUrl,
    jobs: root.dataset.jobsUrl,
    jobTpl: root.dataset.jobUrlTemplate,
    cancelTpl: root.dataset.cancelUrlTemplate,
    resumeTpl: root.dataset.resumeUrlTemplate,
    resumeColabTpl: root.dataset.resumeColabUrlTemplate,
    syncColabTpl: root.dataset.syncColabUrlTemplate,
    colabStatusTpl: root.dataset.colabStatusUrlTemplate,
    colabNotebook: root.dataset.colabNotebookUrl,
    importBundle: root.dataset.importBundleUrl,
    search: root.dataset.searchUrl,
    importClip: root.dataset.importUrl,
  };

  const selectedFolders = new Map();
  let currentParentId = "root";
  let currentFolder = { id: "root", name: "My Drive", hasSubfolders: true, directVideoCount: 0 };
  let visibleFolders = [];
  let currentFolderCheckboxes = [];
  let currentJobId = null;
  let pollTimer = null;
  let estimatePollTimer = null;
  let colabPollTimer = null;
  let colabAutoSynced = new Set();

  function getTargetFolderIds() {
    if (selectedFolders.size > 0) return Array.from(selectedFolders.keys());
    if (!currentFolder.hasSubfolders && currentFolder.id && currentFolder.id !== "root") {
      return [currentFolder.id];
    }
    return [];
  }

  function getTargetFolderNames() {
    if (selectedFolders.size > 0) {
      return Array.from(selectedFolders.values()).map((v) => v.name);
    }
    if (!currentFolder.hasSubfolders && currentFolder.id && currentFolder.id !== "root") {
      return [currentFolder.name];
    }
    return [];
  }

  function switchTab(tabName) {
    const tabs = ["folders", "jobs", "colab"];
    for (const t of tabs) {
      const panel = el(`di-tab-${t}`);
      const btn = el(`di-tab-btn-${t}`);
      if (panel) panel.classList.toggle("hidden", t !== tabName);
      if (btn) {
        if (t === tabName) {
          btn.classList.add("border-indigo-600", "text-indigo-600");
          btn.classList.remove("border-transparent", "text-stone-500");
        } else {
          btn.classList.remove("border-indigo-600", "text-indigo-600");
          btn.classList.add("border-transparent", "text-stone-500");
        }
      }
    }
    if (tabName === "jobs") refreshJobsList();
  }

  const el = (id) => document.getElementById(id);

  function showBanner(msg, isError) {
    const box = el("di-banner");
    if (!msg) {
      box.classList.add("hidden");
      box.textContent = "";
      return;
    }
    box.className = isError
      ? "rounded-xl border border-rose-200 bg-rose-50 text-rose-800 px-4 py-3 text-xs font-medium"
      : "rounded-xl border border-emerald-200 bg-emerald-50 text-emerald-800 px-4 py-3 text-xs font-medium";
    box.textContent = msg;
  }

  async function apiFetch(url, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (options.method && options.method !== "GET") {
      headers["X-CSRFToken"] = csrfToken;
      if (!headers["Content-Type"]) headers["Content-Type"] = "application/json";
    }
    const resp = await fetch(url, { ...options, headers });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.error || data.detail || `Request failed (${resp.status})`);
    }
    return data;
  }

  async function refreshStatus() {
    try {
      const d = await apiFetch(urls.status);
      showBanner("", false);
      el("di-backend").textContent =
        d.backend === "firebase" ? `Firebase (${d.firebase_project_id || "connected"})` : "Local Store";
      el("di-counts").textContent = `${d.clip_count || 0} clips · ${d.frame_count || 0} frames`;
      el("di-writes").textContent = `${(d.daily_writes_used || 0).toLocaleString()} / 20,000 (${d.spark_daily_write_pct || 0}%)`;
      el("di-storage").textContent = `${d.estimated_storage_mb || 0} / 1024 MB`;

      const sel = el("di-folder-filter");
      const prev = sel.value;
      sel.innerHTML = "";
      const allOpt = document.createElement("option");
      allOpt.value = "";
      allOpt.textContent = "All Indexed Folders";
      sel.appendChild(allOpt);
      for (const f of d.indexed_folders || []) {
        const opt = document.createElement("option");
        opt.value = f.folder_id;
        opt.textContent = `${f.path} (${f.clip_count})`;
        sel.appendChild(opt);
      }
      sel.value = prev;

      const jobs = d.jobs || [];
      renderJobsList(jobs);
      if (!pollTimer) {
        const activeJob = jobs.find((j) => j.status === "running" || j.status === "scanning");
        if (activeJob) attachToJob(activeJob);
      }
    } catch (err) {
      el("di-backend").textContent = "Offline";
      showBanner(err.message, true);
    }
  }

  function syncSelectAllState() {
    const cbAll = el("di-select-all-cb");
    if (!cbAll || !visibleFolders.length) return;
    const selectedCount = visibleFolders.filter((f) => selectedFolders.has(f.id)).length;
    cbAll.checked = selectedCount === visibleFolders.length;
    cbAll.indeterminate = selectedCount > 0 && selectedCount < visibleFolders.length;
  }

  function renderSelectedChips() {
    const box = el("di-selected-chips");
    box.innerHTML = "";
    if (selectedFolders.size === 0) {
      const hint = document.createElement("span");
      hint.className = "text-xs text-stone-500";
      if (!currentFolder.hasSubfolders && currentFolder.id && currentFolder.id !== "root") {
        hint.textContent = `Targeting current folder: ${currentFolder.name} (${currentFolder.directVideoCount} direct video(s))`;
      } else {
        hint.textContent = "Check folders above or drill into a leaf folder to target it automatically.";
      }
      box.appendChild(hint);
      syncSelectAllState();
      return;
    }
    for (const [fid, info] of selectedFolders.entries()) {
      const chip = document.createElement("span");
      chip.className = "inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-indigo-50 border border-indigo-200 text-xs font-medium text-indigo-800";
      const label = document.createElement("span");
      label.textContent = info.name;
      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "text-indigo-500 hover:text-indigo-900 cursor-pointer";
      rm.textContent = "×";
      rm.addEventListener("click", () => {
        selectedFolders.delete(fid);
        renderSelectedChips();
        loadFolder(currentParentId);
      });
      chip.appendChild(label);
      chip.appendChild(rm);
      box.appendChild(chip);
    }
    if (selectedFolders.size > 1) {
      const clearBtn = document.createElement("button");
      clearBtn.type = "button";
      clearBtn.className = "text-xs font-medium text-stone-500 hover:text-stone-900 underline underline-offset-2 ml-1 cursor-pointer";
      clearBtn.textContent = "Clear all";
      clearBtn.addEventListener("click", () => {
        selectedFolders.clear();
        renderSelectedChips();
        loadFolder(currentParentId);
      });
      box.appendChild(clearBtn);
    }
    syncSelectAllState();
  }

  async function loadFolder(parentId) {
    currentParentId = parentId;
    const box = el("di-folder-list");
    const selectAllBar = el("di-select-all-bar");
    if (selectAllBar) selectAllBar.classList.add("hidden");
    visibleFolders = [];
    currentFolderCheckboxes = [];
    box.innerHTML = '<div class="p-3 text-xs text-stone-500">Loading Google Drive folders...</div>';
    try {
      const d = await apiFetch(`${urls.folders}?parent_id=${encodeURIComponent(parentId)}`);
      const folders = d.child_folders || [];
      visibleFolders = folders;
      const directCount = Number(d.direct_video_count || 0);
      currentFolder = {
        id: (d.folder && d.folder.id) || parentId,
        name: (d.folder && d.folder.name) || parentId,
        hasSubfolders: folders.length > 0,
        directVideoCount: directCount,
      };
      const bc = el("di-breadcrumbs");
      bc.innerHTML = "";
      (d.breadcrumbs || []).forEach((b, idx) => {
        if (idx > 0) {
          const sep = document.createElement("span");
          sep.textContent = "/";
          bc.appendChild(sep);
        }
        const a = document.createElement("button");
        a.type = "button";
        a.className = "text-indigo-600 hover:underline font-medium cursor-pointer";
        a.textContent = b.name;
        a.addEventListener("click", () => loadFolder(b.id));
        bc.appendChild(a);
      });
      const countSpan = document.createElement("span");
      countSpan.className = "ml-auto text-stone-500";
      countSpan.textContent = `${directCount} direct videos`;
      bc.appendChild(countSpan);

      box.innerHTML = "";
      if (!folders.length) {
        if (selectAllBar) selectAllBar.classList.add("hidden");
        const emptyWrap = document.createElement("div");
        emptyWrap.className = "h-full flex flex-col items-center justify-center p-4 text-center text-xs text-stone-500 gap-1";
        const line1 = document.createElement("div");
        line1.className = "font-medium text-stone-700";
        line1.textContent = `No subfolders inside "${currentFolder.name}" (${directCount} direct video(s)).`;
        const line2 = document.createElement("div");
        line2.textContent =
          selectedFolders.size > 0
            ? "Checked folders are selected, or clear them to target this folder."
            : "Click Estimate Job or Start Indexing below to target this folder directly.";
        emptyWrap.appendChild(line1);
        emptyWrap.appendChild(line2);
        box.appendChild(emptyWrap);
        renderSelectedChips();
        return;
      }

      if (selectAllBar) {
        selectAllBar.classList.remove("hidden");
        const allLbl = el("di-select-all-label");
        if (allLbl) allLbl.textContent = `Select all (${folders.length})`;
      }

      for (const f of folders) {
        const row = document.createElement("div");
        row.className = "flex items-center gap-2.5 px-3 py-2 text-xs hover:bg-white";
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.checked = selectedFolders.has(f.id);
        cb.className = "rounded border-stone-300 cursor-pointer";
        cb.addEventListener("change", () => {
          if (cb.checked) selectedFolders.set(f.id, { id: f.id, name: f.name });
          else selectedFolders.delete(f.id);
          renderSelectedChips();
        });
        currentFolderCheckboxes.push(cb);
        const nameBtn = document.createElement("button");
        nameBtn.type = "button";
        nameBtn.className = "text-left text-stone-800 hover:text-indigo-600 font-medium cursor-pointer flex-1 truncate";
        nameBtn.textContent = f.name;
        nameBtn.addEventListener("click", () => loadFolder(f.id));
        row.appendChild(cb);
        row.appendChild(nameBtn);
        box.appendChild(row);
      }

      renderSelectedChips();
    } catch (err) {
      if (selectAllBar) selectAllBar.classList.add("hidden");
      box.innerHTML = `<div class="p-3 text-xs text-rose-600">${err.message}</div>`;
    }
  }

  function formatDuration(seconds) {
    if (seconds == null || Number.isNaN(Number(seconds))) return "--";
    const s = Math.max(0, Math.round(Number(seconds)));
    if (s < 60) return `${s}s`;
    if (s < 3600) {
      const m = Math.floor(s / 60);
      const remS = s % 60;
      return remS ? `${m}m ${remS}s` : `${m}m`;
    }
    if (s < 86400) {
      const h = Math.floor(s / 3600);
      const remM = Math.floor((s % 3600) / 60);
      return remM ? `${h}h ${remM}m` : `${h}h`;
    }
    const d = Math.floor(s / 86400);
    const remH = Math.floor((s % 86400) / 3600);
    return remH ? `${d}d ${remH}h` : `${d}d`;
  }

  function renderEstimateResult(d) {
    el("di-estimate-loading").classList.add("hidden");
    const grid = el("di-estimate-grid");
    grid.innerHTML = "";
    const cards = [
      ["Videos (New / Total)", `${Number(d.active_videos || 0).toLocaleString()} / ${Number(d.total_videos || 0).toLocaleString()} (${d.total_gb} GB)`],
      ["Est. Frames", `${Number(d.estimated_frames || 0).toLocaleString()} (~${formatDuration(d.estimated_seconds)})`],
      ["Spark DB Cost", `${Number(d.firestore_writes || 0).toLocaleString()} writes (${d.firestore_mb} MB)`],
      ["Drive Thumb / Range", `${Number(d.drive_thumb_ready || 0).toLocaleString()} / ${Number(d.sony_or_raw_count || 0).toLocaleString()}`],
      ["Projected Daily Quota", `${d.spark_daily_write_pct}% of 20k`],
      ["Projected Storage", `${d.spark_storage_pct}% of 1 GB`],
    ];
    for (const [lbl, val] of cards) {
      const card = document.createElement("div");
      card.className = "rounded-lg border border-stone-200 bg-stone-50 px-3 py-2";
      const l = document.createElement("div");
      l.className = "text-[11px] text-stone-500";
      l.textContent = lbl;
      const v = document.createElement("div");
      v.className = "text-xs font-bold text-stone-900 mt-0.5";
      v.textContent = val;
      card.appendChild(l);
      card.appendChild(v);
      grid.appendChild(card);
    }
    const warnBox = el("di-estimate-warnings");
    warnBox.innerHTML = "";
    for (const w of d.warnings || []) {
      const item = document.createElement("div");
      item.className = "rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] text-amber-900";
      item.textContent = w;
      warnBox.appendChild(item);
    }
  }

  function stopEstimatePolling() {
    if (estimatePollTimer) {
      clearInterval(estimatePollTimer);
      estimatePollTimer = null;
    }
  }

  async function runEstimate() {
    const ids = getTargetFolderIds();
    if (!ids.length) {
      showBanner("Select at least one Drive folder first (or open a leaf folder).", true);
      return;
    }
    stopEstimatePolling();
    const estBtn = el("di-estimate-btn");
    const estBox = el("di-estimate-box");
    const estLoading = el("di-estimate-loading");
    const estLoadingTxt = el("di-estimate-loading-text");
    estBtn.disabled = true;
    estBtn.textContent = "Estimating...";
    showBanner("", false);
    estBox.classList.remove("hidden");
    estLoading.classList.remove("hidden");
    estLoadingTxt.textContent = "Scanning Google Drive folders...";
    el("di-estimate-grid").innerHTML = "";
    el("di-estimate-warnings").innerHTML = "";

    try {
      const mode = el("di-mode").value;
      const startUrl = urls.estimateStart || urls.estimate;
      const est = await apiFetch(startUrl, {
        method: "POST",
        body: JSON.stringify({ folder_ids: ids, mode, step_s: 3.0 }),
      });

      if (!est.estimate_id) {
        renderEstimateResult(est);
        estBtn.disabled = false;
        estBtn.textContent = "Estimate Job";
        return;
      }

      if (est.status === "completed" && est.result) {
        renderEstimateResult(est.result);
        estBtn.disabled = false;
        estBtn.textContent = "Estimate Job";
        return;
      }

      const pollUrl = urls.estimateStatusTpl.replace("__EST_ID__", encodeURIComponent(est.estimate_id));
      estimatePollTimer = setInterval(async () => {
        try {
          const cur = await apiFetch(pollUrl);
          if (cur.status === "scanning") {
            const folderSuffix = cur.current_folder ? ` · ${cur.current_folder}` : "";
            estLoadingTxt.textContent = `Scanning Google Drive... ${cur.folders_scanned || 0} folders · ${cur.videos_found || 0} videos (${formatDuration(cur.elapsed_s || 0)})${folderSuffix}`;
            return;
          }
          stopEstimatePolling();
          estBtn.disabled = false;
          estBtn.textContent = "Estimate Job";
          if (cur.status === "completed" && cur.result) {
            renderEstimateResult(cur.result);
          } else {
            estLoading.classList.add("hidden");
            showBanner(cur.error || "Estimate failed.", true);
          }
        } catch (err) {
          stopEstimatePolling();
          estLoading.classList.add("hidden");
          estBtn.disabled = false;
          estBtn.textContent = "Estimate Job";
          showBanner(err.message, true);
        }
      }, 400);
    } catch (err) {
      stopEstimatePolling();
      estLoading.classList.add("hidden");
      estBtn.disabled = false;
      estBtn.textContent = "Estimate Job";
      showBanner(err.message, true);
    }
  }

  function updateJobUI(j) {
    el("di-progress-box").classList.remove("hidden");
    el("di-prog-fill").style.width = `${j.progress_pct || 0}%`;
    const eta = j.eta_s != null ? formatDuration(j.eta_s) : "--";
    el("di-prog-stage").textContent = `Status: ${j.status} · ${j.current_stage}${j.current_clip ? ` (${j.current_clip})` : ""}`;
    el("di-prog-meta").textContent = `${j.progress_pct || 0}% · ${(j.completed_clips || 0) + (j.skipped_clips || 0)}/${j.total_clips || 0} clips · ${j.frames_indexed || 0} frames · ETA ${eta}`;
    const logs = el("di-logs");
    logs.textContent = (j.logs || []).join("\n");
    logs.scrollTop = logs.scrollHeight;
  }

  function attachToJob(job) {
    const startBtn = el("di-start-btn");
    const cancelBtn = el("di-cancel-btn");
    currentJobId = job.job_id;
    updateJobUI(job);
    const isColabStage = String(job.current_stage || "").toLowerCase().includes("colab");
    const activeLocal = (job.status === "running" || job.status === "scanning") && !isColabStage;
    startBtn.disabled = activeLocal;
    startBtn.textContent = activeLocal ? "Indexing..." : "Start Indexing";
    cancelBtn.disabled = !activeLocal;
    cancelBtn.textContent = "Stop Indexing";
    if (!activeLocal) return;

    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(async () => {
      try {
        const cur = await apiFetch(urls.jobTpl.replace("__JOB_ID__", encodeURIComponent(currentJobId)));
        updateJobUI(cur);
        if (["completed", "cancelled", "paused", "quota_paused", "failed"].includes(cur.status)) {
          clearInterval(pollTimer);
          pollTimer = null;
          startBtn.disabled = false;
          startBtn.textContent = "Start Indexing";
          cancelBtn.disabled = true;
          cancelBtn.textContent = "Stop Indexing";
          refreshStatus();
        }
      } catch (err) {
        clearInterval(pollTimer);
        pollTimer = null;
        startBtn.disabled = false;
        startBtn.textContent = "Start Indexing";
        cancelBtn.disabled = true;
        cancelBtn.textContent = "Stop Indexing";
        showBanner(err.message, true);
      }
    }, 600);
  }

  function stopColabPolling() {
    if (colabPollTimer) {
      clearInterval(colabPollTimer);
      colabPollTimer = null;
    }
  }

  function startColabPolling(jobId) {
    if (!urls.colabStatusTpl || !jobId) return;
    stopColabPolling();
    const pollOnce = async () => {
      try {
        const res = await apiFetch(urls.colabStatusTpl.replace("__JOB_ID__", encodeURIComponent(jobId)));
        if (res.job) {
          if (currentJobId === jobId || res.source) {
            updateJobUI(res.job);
          }
          if (res.job.status === "completed") {
            stopColabPolling();
            refreshStatus();
            return;
          }
        }
        if (res.bundle_ready && !colabAutoSynced.has(jobId)) {
          colabAutoSynced.add(jobId);
          stopColabPolling();
          await syncJobFromColab(jobId, null);
          return;
        }
        if (res.colab_state === "waiting_for_colab" && res.detail && res.job && res.job.colab_url) {
          showJobsNotice(
            `Watching Google Drive for Colab GPU progress...`,
            res.job.colab_url,
            jobId,
            res.detail
          );
        } else if (res.source && res.job) {
          refreshJobsList();
        }
      } catch (_err) {
        // Transient poll error; keep interval alive
      }
    };
    pollOnce();
    colabPollTimer = setInterval(pollOnce, 6000);
  }

  function jobStatusBadgeClass(status) {
    if (status === "running" || status === "scanning") return "bg-indigo-100 text-indigo-700";
    if (status === "completed") return "bg-emerald-100 text-emerald-800";
    if (status === "paused" || status === "quota_paused" || status === "cancelled") return "bg-amber-100 text-amber-800";
    return "bg-red-50 text-rose-700";
  }

  function renderJobsList(jobs) {
    const badge = el("di-jobs-badge");
    const listBox = el("di-jobs-list");
    if (badge) {
      badge.textContent = String((jobs || []).length);
      badge.classList.toggle("hidden", !(jobs || []).length);
    }
    if (!listBox) return;
    listBox.innerHTML = "";
    if (!jobs || !jobs.length) {
      listBox.innerHTML = '<div class="text-xs text-stone-500 py-4 text-center">No indexing jobs started yet.</div>';
      return;
    }
    for (const j of jobs) {
      const card = document.createElement("div");
      card.className = "rounded-xl border border-stone-200 bg-stone-50 p-3 space-y-2 text-xs";

      const top = document.createElement("div");
      top.className = "flex items-center justify-between gap-2";

      const title = document.createElement("div");
      title.className = "font-bold text-stone-900 truncate";
      const labelNames = (j.folder_names && j.folder_names.length) ? j.folder_names.join(", ") : `${(j.folder_ids || []).length} folder(s)`;
      title.textContent = `${labelNames} · ${j.mode}`;
      title.title = labelNames;

      const st = document.createElement("span");
      st.className = `px-2 py-0.5 rounded-full text-[10px] font-semibold shrink-0 ${jobStatusBadgeClass(j.status)}`;
      st.textContent = j.status;

      top.appendChild(title);
      top.appendChild(st);

      const doneCount = (j.completed_clips || 0) + (j.skipped_clips || 0);
      const sub = document.createElement("div");
      sub.className = "text-[11px] text-stone-600";
      const eta = j.eta_s != null ? ` · ETA ${formatDuration(j.eta_s)}` : "";
      sub.textContent = `${j.progress_pct || 0}% · ${doneCount}/${j.total_clips || 0} clips (${j.skipped_clips || 0} skipped) · ${j.frames_indexed || 0} frames${eta}`;

      const barWrap = document.createElement("div");
      barWrap.className = "w-full h-1.5 rounded-full bg-stone-200 overflow-hidden";
      const barFill = document.createElement("div");
      barFill.className = "h-full bg-indigo-600";
      barFill.style.width = `${j.progress_pct || 0}%`;
      barWrap.appendChild(barFill);

      const acts = document.createElement("div");
      acts.className = "flex flex-wrap items-center gap-2 pt-0.5";

      const viewBtn = document.createElement("button");
      viewBtn.type = "button";
      viewBtn.className = "px-2.5 py-1 rounded-md border border-stone-200 bg-white text-stone-700 hover:bg-stone-100 text-[11px] font-semibold cursor-pointer";
      viewBtn.textContent = "View Progress";
      viewBtn.addEventListener("click", () => attachToJob(j));
      acts.appendChild(viewBtn);

      const isColabActive = String(j.current_stage || "").toLowerCase().includes("colab") && (j.status === "running" || j.status === "scanning");
      if ((j.status === "running" || j.status === "scanning") && !isColabActive) {
        const stopBtn = document.createElement("button");
        stopBtn.type = "button";
        stopBtn.className = "px-2.5 py-1 rounded-md bg-red-600 hover:bg-red-700 text-white text-[11px] font-semibold cursor-pointer";
        stopBtn.textContent = "Stop";
        stopBtn.addEventListener("click", () => cancelJob(j.job_id));
        acts.appendChild(stopBtn);
      } else {
        const resBtn = document.createElement("button");
        resBtn.type = "button";
        resBtn.className = "px-2.5 py-1 rounded-md bg-indigo-600 hover:bg-indigo-700 text-white text-[11px] font-semibold cursor-pointer";
        resBtn.textContent = j.status === "completed" ? "Re-scan Local" : "Resume Local";
        resBtn.addEventListener("click", () => resumeJob(j.job_id));
        acts.appendChild(resBtn);

        const colabBtn = document.createElement("button");
        colabBtn.type = "button";
        colabBtn.className = "px-2.5 py-1 rounded-md bg-emerald-600 hover:bg-emerald-700 text-white text-[11px] font-semibold disabled:opacity-50 cursor-pointer";
        colabBtn.textContent = j.colab_url ? "Update Colab Notebook" : "Resume on Colab";
        colabBtn.addEventListener("click", () => resumeJobOnColab(j.job_id, colabBtn));
        acts.appendChild(colabBtn);
      }

      if (j.colab_url) {
        const openA = document.createElement("a");
        openA.href = j.colab_url;
        openA.target = "_blank";
        openA.rel = "noopener noreferrer";
        openA.className = "px-2.5 py-1 rounded-md border border-emerald-200 bg-white text-emerald-700 hover:bg-emerald-50 text-[11px] font-semibold";
        openA.textContent = "Open in Colab";
        acts.appendChild(openA);

        const syncBtn = document.createElement("button");
        syncBtn.type = "button";
        syncBtn.className = "px-2.5 py-1 rounded-md bg-stone-900 hover:bg-stone-800 text-white text-[11px] font-semibold disabled:opacity-50 cursor-pointer";
        syncBtn.textContent = "Pull Colab Results";
        syncBtn.addEventListener("click", () => syncJobFromColab(j.job_id, syncBtn));
        acts.appendChild(syncBtn);
      }

      if (urls.colabNotebook && (!isColabActive && (j.status !== "running" && j.status !== "scanning") || j.colab_url)) {
        const dlA = document.createElement("a");
        dlA.href = `${urls.colabNotebook}?job_id=${encodeURIComponent(j.job_id)}`;
        dlA.className = "text-[11px] font-semibold text-stone-600 hover:text-stone-900 underline underline-offset-2";
        dlA.textContent = "Download .ipynb";
        acts.appendChild(dlA);
      }

      card.appendChild(top);
      card.appendChild(sub);
      card.appendChild(barWrap);
      card.appendChild(acts);
      listBox.appendChild(card);
    }

    const colabCandidate = (jobs || []).find((j) => j.colab_url && j.status !== "completed");
    if (colabCandidate && !colabPollTimer) {
      startColabPolling(colabCandidate.job_id);
    }
  }

  async function refreshJobsList() {
    if (!urls.jobs) return;
    try {
      const d = await apiFetch(urls.jobs);
      renderJobsList(d.jobs || []);
    } catch (err) {
      showBanner(err.message, true);
    }
  }

  async function startIndexing() {
    const ids = getTargetFolderIds();
    if (!ids.length) {
      showBanner("Select at least one Drive folder first (or open a leaf folder).", true);
      return;
    }
    const startBtn = el("di-start-btn");
    startBtn.disabled = true;
    startBtn.textContent = "Starting...";
    showBanner("", false);
    try {
      const mode = el("di-mode").value;
      const folderNames = getTargetFolderNames();
      const job = await apiFetch(urls.start, {
        method: "POST",
        body: JSON.stringify({ folder_ids: ids, folder_names: folderNames, mode, step_s: 3.0 }),
      });
      attachToJob(job);
      refreshJobsList();
    } catch (err) {
      startBtn.disabled = false;
      startBtn.textContent = "Start Indexing";
      showBanner(err.message, true);
    }
  }

  async function cancelJob(jobIdOverride) {
    const targetId = typeof jobIdOverride === "string" && jobIdOverride ? jobIdOverride : currentJobId;
    if (!targetId) return;
    const cancelBtn = el("di-cancel-btn");
    if (cancelBtn && targetId === currentJobId) cancelBtn.textContent = "Stopping...";
    try {
      await apiFetch(urls.cancelTpl.replace("__JOB_ID__", encodeURIComponent(targetId)), { method: "POST" });
      refreshJobsList();
    } catch (err) {
      showBanner(err.message, true);
    }
  }

  async function resumeJob(jobId) {
    if (!urls.resumeTpl || !jobId) return;
    showBanner("", false);
    try {
      const job = await apiFetch(urls.resumeTpl.replace("__JOB_ID__", encodeURIComponent(jobId)), { method: "POST" });
      attachToJob(job);
      refreshJobsList();
    } catch (err) {
      showBanner(err.message, true);
    }
  }

  function showJobsNotice(titleText, colabUrl, jobId, extraText) {
    const notice = el("di-jobs-notice");
    if (!notice) return;
    notice.innerHTML = "";
    notice.classList.remove("hidden");
    const t = document.createElement("div");
    t.className = "font-semibold";
    t.textContent = titleText;
    notice.appendChild(t);
    if (extraText) {
      const p = document.createElement("div");
      p.textContent = extraText;
      notice.appendChild(p);
    }
    const row = document.createElement("div");
    row.className = "flex flex-wrap items-center gap-3 pt-1";
    if (colabUrl) {
      const a = document.createElement("a");
      a.href = colabUrl;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.className = "px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white font-semibold";
      a.textContent = "Open in Google Colab →";
      row.appendChild(a);
    }
    if (urls.colabNotebook && jobId) {
      const dl = document.createElement("a");
      dl.href = `${urls.colabNotebook}?job_id=${encodeURIComponent(jobId)}`;
      dl.className = "underline font-semibold text-emerald-900";
      dl.textContent = "Download .ipynb fallback";
      row.appendChild(dl);
    }
    if (row.childNodes.length) notice.appendChild(row);
  }

  async function resumeJobOnColab(jobId, btnEl) {
    if (!urls.resumeColabTpl || !jobId) return;
    const orig = btnEl ? btnEl.textContent : "";
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = "Preparing Colab...";
    }
    showBanner("", false);
    try {
      const d = await apiFetch(urls.resumeColabTpl.replace("__JOB_ID__", encodeURIComponent(jobId)), { method: "POST" });
      const skipped = Number(d.skipped_existing || 0).toLocaleString();
      if (d.colab_url) {
        showJobsNotice(
          `Colab resume notebook ready (${skipped} already-indexed clips will be skipped).`,
          d.colab_url,
          jobId,
          "In Colab: Runtime → Change runtime type → L4/T4 GPU → Run all. When done, click Pull Colab Results below."
        );
        window.open(d.colab_url, "_blank", "noopener,noreferrer");
        startColabPolling(jobId);
      } else {
        showJobsNotice(
          `Could not auto-upload notebook to Drive (${d.upload_warning || "download below"}), skipping ${skipped} indexed clips.`,
          null,
          jobId,
          "Download the .ipynb file and upload it to colab.research.google.com."
        );
      }
      refreshJobsList();
    } catch (err) {
      showBanner(err.message, true);
    } finally {
      if (btnEl) {
        btnEl.disabled = false;
        btnEl.textContent = orig;
      }
    }
  }

  async function syncJobFromColab(jobId, btnEl) {
    if (!urls.syncColabTpl || !jobId) return;
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = "Pulling...";
    }
    showBanner("", false);
    try {
      const d = await apiFetch(urls.syncColabTpl.replace("__JOB_ID__", encodeURIComponent(jobId)), { method: "POST" });
      showJobsNotice(
        `Synced Colab GPU results: +${d.clips_imported || 0} clips, +${d.frames_imported || 0} frames merged!`,
        null,
        null,
        null
      );
      refreshStatus();
    } catch (err) {
      showBanner(err.message, true);
    } finally {
      if (btnEl) {
        btnEl.disabled = false;
        btnEl.textContent = "Pull Colab Results";
      }
    }
  }

  function downloadColabNotebook() {
    if (!urls.colabNotebook) return;
    const ids = getTargetFolderIds();
    const names = getTargetFolderNames();
    const mode = el("di-mode").value;
    const qs = new URLSearchParams({
      folder_ids: ids.join(","),
      folder_names: names.join(","),
      mode,
      step_s: "3.0",
    });
    window.location.href = `${urls.colabNotebook}?${qs.toString()}`;
  }

  async function importColabBundle() {
    const fileInput = el("di-bundle-file");
    const statusBox = el("di-bundle-status");
    const btn = el("di-bundle-import-btn");
    const f = fileInput && fileInput.files && fileInput.files[0];
    if (!f) {
      statusBox.textContent = "Choose footage_index_bundle.zip first.";
      return;
    }
    btn.disabled = true;
    btn.textContent = "Importing...";
    statusBox.textContent = "Uploading and merging bundle...";
    try {
      const form = new FormData();
      form.append("bundle", f);
      const resp = await fetch(urls.importBundle, {
        method: "POST",
        headers: { "X-CSRFToken": csrfToken },
        body: form,
      });
      const d = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(d.error || d.detail || `Import failed (${resp.status})`);
      statusBox.textContent = `Imported ${d.clips_imported || 0} clips and ${d.frames_imported || 0} frames.`;
      refreshStatus();
    } catch (err) {
      statusBox.textContent = err.message;
      showBanner(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = "Import Bundle";
    }
  }

  async function runSearch() {
    const query = el("di-search-input").value.trim();
    if (!query) return;
    const folderFilter = el("di-folder-filter").value || null;
    const grid = el("di-hits-grid");
    grid.innerHTML = '<div class="text-xs text-stone-500 col-span-full py-4">Searching...</div>';
    try {
      const d = await apiFetch(urls.search, {
        method: "POST",
        body: JSON.stringify({ query, top_k: 12, folder_filter: folderFilter }),
      });
      el("di-search-latency").textContent = `${(d.hits || []).length} hits · ${d.latency_ms} ms (${d.backend})`;
      grid.innerHTML = "";
      if (!(d.hits || []).length) {
        grid.innerHTML = '<div class="text-xs text-stone-500 col-span-full py-4">No matching indexed clips found yet.</div>';
        return;
      }
      for (const h of d.hits) {
        const card = document.createElement("div");
        card.className = "rounded-xl border border-stone-200 bg-stone-50/60 overflow-hidden flex flex-col";

        const img = document.createElement("img");
        img.src = h.thumb_url || "";
        img.alt = h.clip_name;
        img.className = "w-full h-32 object-cover bg-stone-900";
        card.appendChild(img);

        const body = document.createElement("div");
        body.className = "p-3 space-y-1.5 text-xs flex-1 flex flex-col";

        const title = document.createElement("div");
        title.className = "font-bold text-stone-900 truncate";
        title.title = `${h.folder_path}/${h.clip_name}`;
        title.textContent = h.clip_name;

        const pathEl = document.createElement("div");
        pathEl.className = "text-[11px] text-stone-500 truncate";
        pathEl.textContent = h.folder_path;

        const meta = document.createElement("div");
        meta.className = "text-[11px] text-stone-600";
        meta.textContent = `@ ${Number(h.timestamp_s).toFixed(2)}s (f${h.frame_idx}) · score ${Number(h.score).toFixed(3)}`;

        const badgesWrap = document.createElement("div");
        badgesWrap.className = "flex flex-wrap gap-1";
        const matchedSet = new Set((h.matched_meta || []).map((x) => String(x).toLowerCase()));
        const pillItems = [];
        if (h.location_tags && h.location_tags.length) pillItems.push(h.location_tags[0]);
        if (h.camera && h.camera !== "unknown") pillItems.push(h.camera);
        if (h.orientation) pillItems.push(h.orientation);
        if (h.shoot_date) pillItems.push(h.shoot_date);
        for (const pTxt of pillItems) {
          const pill = document.createElement("span");
          const isMatch = matchedSet.has(String(pTxt).toLowerCase()) ||
            (h.location_tags || []).some((lt) => matchedSet.has(String(lt).toLowerCase()) && pTxt === h.location_tags[0]);
          pill.className = isMatch
            ? "px-1.5 py-0.5 rounded bg-emerald-50 border border-emerald-200 text-emerald-800 text-[10px] font-semibold"
            : "px-1.5 py-0.5 rounded bg-white border border-stone-200 text-stone-600 text-[10px] font-medium";
          pill.textContent = pTxt;
          badgesWrap.appendChild(pill);
        }

        const actions = document.createElement("div");
        actions.className = "flex items-center gap-2 pt-1 mt-auto";

        const driveLink = document.createElement("a");
        driveLink.href = h.drive_url;
        driveLink.target = "_blank";
        driveLink.rel = "noopener noreferrer";
        driveLink.className = "px-2.5 py-1 rounded-md border border-stone-200 bg-white text-stone-700 hover:bg-stone-100 text-[11px] font-semibold";
        driveLink.textContent = "Drive";

        const impBtn = document.createElement("button");
        impBtn.type = "button";
        impBtn.className = "px-2.5 py-1 rounded-md bg-indigo-600 text-white hover:bg-indigo-700 text-[11px] font-semibold cursor-pointer";
        impBtn.textContent = "Import to Library";
        impBtn.addEventListener("click", async () => {
          impBtn.disabled = true;
          impBtn.textContent = "Importing...";
          try {
            const res = await apiFetch(urls.importClip, {
              method: "POST",
              body: JSON.stringify({ drive_file_id: h.drive_file_id, title: h.clip_name }),
            });
            impBtn.textContent = "Imported!";
            impBtn.className = "px-2.5 py-1 rounded-md bg-emerald-600 text-white text-[11px] font-semibold";
            if (res.detail_url) {
              const viewA = document.createElement("a");
              viewA.href = res.detail_url;
              viewA.className = "text-[11px] font-semibold text-indigo-600 underline";
              viewA.textContent = "Open";
              actions.appendChild(viewA);
            }
          } catch (err) {
            impBtn.disabled = false;
            impBtn.textContent = "Retry";
            showBanner(err.message, true);
          }
        });

        actions.appendChild(driveLink);
        actions.appendChild(impBtn);
        body.appendChild(title);
        body.appendChild(pathEl);
        body.appendChild(meta);
        if (badgesWrap.childNodes.length) body.appendChild(badgesWrap);
        body.appendChild(actions);
        card.appendChild(body);
        grid.appendChild(card);
      }
    } catch (err) {
      grid.innerHTML = `<div class="text-xs text-rose-600 col-span-full py-4">${err.message}</div>`;
    }
  }

  const cbAllEl = el("di-select-all-cb");
  if (cbAllEl) {
    cbAllEl.addEventListener("change", () => {
      for (let i = 0; i < visibleFolders.length; i += 1) {
        const f = visibleFolders[i];
        if (cbAllEl.checked) {
          selectedFolders.set(f.id, { id: f.id, name: f.name });
          if (currentFolderCheckboxes[i]) currentFolderCheckboxes[i].checked = true;
        } else {
          selectedFolders.delete(f.id);
          if (currentFolderCheckboxes[i]) currentFolderCheckboxes[i].checked = false;
        }
      }
      renderSelectedChips();
    });
  }

  el("di-root-btn").addEventListener("click", () => loadFolder("root"));
  el("di-tab-btn-folders").addEventListener("click", () => switchTab("folders"));
  el("di-tab-btn-jobs").addEventListener("click", () => switchTab("jobs"));
  el("di-tab-btn-colab").addEventListener("click", () => switchTab("colab"));
  el("di-jobs-refresh-btn").addEventListener("click", refreshJobsList);
  el("di-colab-download-btn").addEventListener("click", downloadColabNotebook);
  el("di-bundle-import-btn").addEventListener("click", importColabBundle);
  el("di-estimate-btn").addEventListener("click", runEstimate);
  el("di-start-btn").addEventListener("click", startIndexing);
  el("di-cancel-btn").addEventListener("click", () => cancelJob());
  el("di-search-btn").addEventListener("click", runSearch);
  el("di-search-input").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") runSearch();
  });

  refreshStatus();
  loadFolder("root");
})();
