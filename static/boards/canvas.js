/* PunchyPea Interactive Visual Canvas & Shot Inspiration Controller (CSP-safe) */

(function () {
  function readJsonScript(id, fallback) {
    const el = document.getElementById(id);
    if (!el) return fallback;
    try {
      return JSON.parse(el.textContent || "");
    } catch (_e) {
      return fallback;
    }
  }

  function getCsrfToken() {
    const tokenInput = document.querySelector("[name=csrfmiddlewaretoken]");
    if (tokenInput && tokenInput.value) return tokenInput.value;
    const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  window.ppBoardCanvas = function ppBoardCanvas() {
    const initial = readJsonScript("pp-board-initial-state", { board: {}, breadcrumbs: [], items: [], edges: [] });
    const endpoints = readJsonScript("pp-board-endpoints", {});
    const providers = readJsonScript("pp-board-providers", []);
    const mediaAssets = readJsonScript("pp-board-media-assets", []);
    const videoAssets = readJsonScript("pp-board-video-assets", []);
    const canEdit = Boolean(readJsonScript("pp-board-can-edit", false));
    const vp = (initial.board && initial.board.viewport) || {};
    const isTouchPrimary =
      typeof window !== "undefined" &&
      ((window.matchMedia && window.matchMedia("(pointer: coarse)").matches) ||
        "ontouchstart" in window ||
        (navigator.maxTouchPoints || 0) > 0);

    return {
      board: initial.board || { title: "Board" },
      breadcrumbs: initial.breadcrumbs || [],
      items: initial.items || [],
      edges: initial.edges || [],
      endpoints: endpoints,
      providers: providers,
      mediaAssets: mediaAssets,
      videoAssets: videoAssets,
      canEdit: canEdit,

      viewport: {
        x: typeof vp.x === "number" ? vp.x : 0,
        y: typeof vp.y === "number" ? vp.y : 0,
        zoom: typeof vp.zoom === "number" ? vp.zoom : 1.0,
      },
      panMode: isTouchPrimary,
      spaceHeld: false,
      isPanning: false,
      panOrigin: null,
      _vpSaveTimer: null,
      toolRailOpen: typeof window !== "undefined" ? window.innerWidth >= 768 : true,
      appSidebarOpen: false,
      _touchState: null,
      _suppressClickUntil: 0,
      _touchCleanup: null,

      selectedId: null,
      connectMode: false,
      connectSourceId: null,
      dragOverColumnId: null,
      _draggingExistingId: null,
      _draggingToolKind: null,

      unsortedOpen: false,
      shotDrawerOpen: false,
      drawerTab: "shots",
      mediaPickerOpen: false,
      promoting: false,

      videoToolsForm: { mediaAssetId: "", videoUrl: "" },
      videoToolsFile: null,
      videoToolsError: "",
      extractingAngles: false,
      analyzingPacing: false,

      editingItem: null,
      editForm: {
        title: "",
        body: "",
        variant: "card",
        url: "",
        description: "",
        swatchHexCsv: "",
        meta: {},
      },

      activeProvider: "curated",
      shotQuery: "",
      shotResults: [],
      shotNotice: "",
      shotError: "",
      shotExternalUrl: "",
      searchingShots: false,

      clipMode: "url",
      clipFile: null,
      clipping: false,
      clipError: "",
      clipBlockedRemote: false,
      clipForm: {
        title: "",
        sourceUrl: "",
        framing: "",
        lighting: "",
        lens: "",
        filmSource: "",
        notes: "",
      },

      undoStack: [],
      toastMessage: "",
      _toastTimer: null,

      init() {
        this.runShotSearch();
        this.$nextTick(() => {
          this.syncEdgesSvg();
          this._bindTouchHandlers();
        });
      },

      destroy() {
        if (typeof this._touchCleanup === "function") {
          this._touchCleanup();
          this._touchCleanup = null;
        }
      },

      toggleAppSidebar() {
        window.dispatchEvent(new CustomEvent("pp-toggle-canvas-sidebar"));
      },

      toggleToolRail() {
        this.toolRailOpen = !this.toolRailOpen;
      },

      syncEdgesSvg() {
        const layer = this.$refs && this.$refs.edgesLayer;
        if (!layer) return;
        const svgNS = "http://www.w3.org/2000/svg";
        while (layer.firstChild) {
          layer.removeChild(layer.firstChild);
        }
        const edges = this.visibleEdges;
        for (let i = 0; i < edges.length; i++) {
          const edge = edges[i];
          const d = this.edgePath(edge);
          const group = document.createElementNS(svgNS, "g");

          const strokePath = document.createElementNS(svgNS, "path");
          strokePath.setAttribute("d", d);
          strokePath.setAttribute("fill", "none");
          strokePath.setAttribute("stroke", edge.color || "#1F1F1F");
          strokePath.setAttribute("stroke-width", "2");
          if (edge.style === "dashed") {
            strokePath.setAttribute("stroke-dasharray", "6 5");
          }
          strokePath.setAttribute("marker-end", "url(#pp-arrow-head)");

          const hitPath = document.createElementNS(svgNS, "path");
          hitPath.setAttribute("d", d);
          hitPath.setAttribute("class", "pp-edge-hit");
          hitPath.setAttribute("fill", "none");
          hitPath.setAttribute("stroke", "transparent");
          hitPath.setAttribute("stroke-width", "14");
          if (this.canEdit) {
            hitPath.addEventListener("click", (ev) => {
              ev.stopPropagation();
              this.deleteEdge(edge.id);
            });
          }

          const titleEl = document.createElementNS(svgNS, "title");
          titleEl.textContent = this.canEdit ? "Click to remove connector" : edge.label || "Connector";
          hitPath.appendChild(titleEl);

          group.appendChild(strokePath);
          group.appendChild(hitPath);
          layer.appendChild(group);
        }
      },

      get rootCanvasItems() {
        return this.items.filter((i) => !i.is_unsorted && !i.parent_column_id);
      },

      get unsortedItems() {
        return this.items.filter((i) => i.is_unsorted);
      },

      get visibleEdges() {
        const visibleIds = new Set(this.items.filter((i) => !i.is_unsorted).map((i) => i.id));
        return this.edges.filter((e) => visibleIds.has(e.from_item_id) && visibleIds.has(e.to_item_id));
      },

      columnChildren(colId) {
        return this.items
          .filter((i) => !i.is_unsorted && i.parent_column_id === colId)
          .sort((a, b) => (a.position || 0) - (b.position || 0));
      },

      itemKindLabel(kind) {
        const labels = {
          note: "Note",
          column: "Column",
          checklist: "Checklist",
          image: "Image",
          shot_ref: "Shot Reference",
          link: "Link",
          swatch: "Color Swatch",
          subboard: "Sub-Board",
          style_brief: "Style Brief",
        };
        return labels[kind] || "Card";
      },

      showToast(msg) {
        this.toastMessage = msg;
        clearTimeout(this._toastTimer);
        this._toastTimer = setTimeout(() => {
          this.toastMessage = "";
        }, 2800);
      },

      async apiFetch(url, options) {
        const opts = Object.assign({ headers: {} }, options || {});
        opts.headers = Object.assign(
          { "X-CSRFToken": getCsrfToken() },
          opts.headers || {}
        );
        const resp = await fetch(url, opts);
        const contentType = resp.headers.get("content-type") || "";
        const data = contentType.includes("application/json") ? await resp.json() : {};
        if (!resp.ok) {
          const err = new Error(data.error || "Request failed");
          err.data = data;
          err.status = resp.status;
          throw err;
        }
        return data;
      },

      viewportGridStyle() {
        const z = this.viewport.zoom || 1;
        const size = Math.max(12, Math.round(24 * z));
        return `background-size: ${size}px ${size}px; background-position: ${this.viewport.x}px ${this.viewport.y}px;`;
      },

      stageTransformStyle() {
        const z = this.viewport.zoom || 1;
        return `transform: translate(${this.viewport.x}px, ${this.viewport.y}px) scale(${z});`;
      },

      cardStyle(item) {
        const z = item.z_index || 1;
        const w = item.width || 280;
        return `left: ${item.x}px; top: ${item.y}px; width: ${w}px; z-index: ${item.kind === "column" ? Math.min(z, 5) : z + 6};`;
      },

      _itemAbsRect(itemId) {
        const item = this.items.find((i) => i.id === itemId);
        if (!item) return { x: 0, y: 0, w: 280, h: 160 };
        if (item.parent_column_id) {
          const col = this.items.find((c) => c.id === item.parent_column_id);
          if (col) {
            const siblings = this.columnChildren(col.id);
            const idx = Math.max(0, siblings.findIndex((s) => s.id === item.id));
            return { x: col.x + 10, y: col.y + 52 + idx * 130, w: (col.width || 300) - 20, h: 115 };
          }
        }
        return { x: item.x, y: item.y, w: item.width || 280, h: item.height || 180 };
      },

      edgePath(edge) {
        const a = this._itemAbsRect(edge.from_item_id);
        const b = this._itemAbsRect(edge.to_item_id);
        const acx = a.x + a.w / 2;
        const acy = a.y + a.h / 2;
        const bcx = b.x + b.w / 2;
        const bcy = b.y + b.h / 2;
        const dx = bcx - acx;
        const dy = bcy - acy;

        let x1, y1, x2, y2, cx1, cy1, cx2, cy2;
        if (Math.abs(dx) >= Math.abs(dy)) {
          x1 = dx >= 0 ? a.x + a.w : a.x;
          y1 = acy;
          x2 = dx >= 0 ? b.x : b.x + b.w;
          y2 = bcy;
          const bend = Math.max(48, Math.abs(x2 - x1) * 0.45);
          cx1 = x1 + (dx >= 0 ? bend : -bend);
          cy1 = y1;
          cx2 = x2 - (dx >= 0 ? bend : -bend);
          cy2 = y2;
        } else {
          x1 = acx;
          y1 = dy >= 0 ? a.y + a.h : a.y;
          x2 = bcx;
          y2 = dy >= 0 ? b.y : b.y + b.h;
          const bend = Math.max(48, Math.abs(y2 - y1) * 0.45);
          cx1 = x1;
          cy1 = y1 + (dy >= 0 ? bend : -bend);
          cx2 = x2;
          cy2 = y2 - (dy >= 0 ? bend : -bend);
        }
        if (edge.style === "solid" || edge.style === "dashed") {
          return `M ${x1} ${y1} L ${x2} ${y2}`;
        }
        return `M ${x1} ${y1} C ${cx1} ${cy1}, ${cx2} ${cy2}, ${x2} ${y2}`;
      },

      scheduleViewportSave() {
        if (!this.canEdit) return;
        clearTimeout(this._vpSaveTimer);
        this._vpSaveTimer = setTimeout(() => {
          this.apiFetch(this.endpoints.update, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ viewport: this.viewport }),
          }).catch(() => {});
        }, 450);
      },

      zoomBy(delta, centerClientX, centerClientY) {
        const oldZoom = this.viewport.zoom || 1;
        const newZoom = Math.max(0.2, Math.min(2.0, +(oldZoom + delta).toFixed(2)));
        if (newZoom === oldZoom) return;
        const rect = this.$refs.viewport ? this.$refs.viewport.getBoundingClientRect() : { left: 0, top: 0, width: 900, height: 600 };
        const px = (centerClientX !== undefined ? centerClientX : rect.left + rect.width / 2) - rect.left;
        const py = (centerClientY !== undefined ? centerClientY : rect.top + rect.height / 2) - rect.top;
        const worldX = (px - this.viewport.x) / oldZoom;
        const worldY = (py - this.viewport.y) / oldZoom;
        this.viewport.zoom = newZoom;
        this.viewport.x = Math.round(px - worldX * newZoom);
        this.viewport.y = Math.round(py - worldY * newZoom);
        this.scheduleViewportSave();
      },

      resetView() {
        this.viewport = { x: 0, y: 0, zoom: 1.0 };
        this.scheduleViewportSave();
      },

      resetZoom() {
        const oldZoom = this.viewport.zoom || 1;
        if (Math.abs(oldZoom - 1) > 0.01) {
          const rect = this.$refs.viewport ? this.$refs.viewport.getBoundingClientRect() : { left: 0, top: 0, width: 900, height: 600 };
          const px = rect.width / 2;
          const py = rect.height / 2;
          const worldX = (px - this.viewport.x) / oldZoom;
          const worldY = (py - this.viewport.y) / oldZoom;
          this.viewport.zoom = 1.0;
          this.viewport.x = Math.round(px - worldX);
          this.viewport.y = Math.round(py - worldY);
          this.scheduleViewportSave();
        } else {
          this.fitToScreen();
        }
      },

      fitToScreen() {
        const rootItems = this.rootCanvasItems;
        if (!rootItems.length) {
          this.resetView();
          return;
        }
        const rect = this.$refs.viewport
          ? this.$refs.viewport.getBoundingClientRect()
          : { width: 900, height: 600 };
        const heightsById = {};
        if (this.$refs.viewport) {
          const cardEls = this.$refs.viewport.querySelectorAll("[data-item-id]");
          for (let i = 0; i < cardEls.length; i++) {
            const id = cardEls[i].getAttribute("data-item-id");
            if (id && cardEls[i].offsetHeight) {
              heightsById[id] = cardEls[i].offsetHeight;
            }
          }
        }
        let minX = Infinity;
        let minY = Infinity;
        let maxX = -Infinity;
        let maxY = -Infinity;
        for (let i = 0; i < rootItems.length; i++) {
          const item = rootItems[i];
          const x = item.x || 0;
          const y = item.y || 0;
          const w = item.width || 280;
          const h = heightsById[item.id] || (item.kind === "column" ? 420 : item.height || 200);
          if (x < minX) minX = x;
          if (y < minY) minY = y;
          if (x + w > maxX) maxX = x + w;
          if (y + h > maxY) maxY = y + h;
        }
        const boxW = Math.max(100, maxX - minX);
        const boxH = Math.max(100, maxY - minY);
        const availW = Math.max(120, rect.width - 48);
        const availH = Math.max(120, rect.height - 96);
        const zoom = Math.max(0.2, Math.min(1.15, +Math.min(availW / boxW, availH / boxH).toFixed(2)));
        const cx = minX + boxW / 2;
        const cy = minY + boxH / 2;
        const usableCenterY = 24 + availH / 2;
        this.viewport.zoom = zoom;
        this.viewport.x = Math.round(rect.width / 2 - cx * zoom);
        this.viewport.y = Math.round(usableCenterY - cy * zoom);
        this.scheduleViewportSave();
      },

      _bindTouchHandlers() {
        if (typeof this._touchCleanup === "function") {
          this._touchCleanup();
          this._touchCleanup = null;
        }
        const vp = this.$refs && this.$refs.viewport;
        if (!vp) return;

        const isIgnoredTarget = (target) => {
          if (!target) return true;
          if (target.closest && target.closest(".pp-zoom-pill, .pp-unsorted-drawer, .pp-shot-drawer, .pp-tool-rail")) {
            return true;
          }
          const tag = target.tagName;
          return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || tag === "OPTION";
        };

        const startPinch = (t1, t2) => {
          if (this._touchState && this._touchState.mode === "card-drag" && this._touchState.item && !this._touchState.moved) {
            this._touchState.item.x = this._touchState.origX;
            this._touchState.item.y = this._touchState.origY;
          }
          const rect = vp.getBoundingClientRect();
          const startDist = Math.max(10, Math.hypot(t2.clientX - t1.clientX, t2.clientY - t1.clientY));
          const midPx = (t1.clientX + t2.clientX) / 2 - rect.left;
          const midPy = (t1.clientY + t2.clientY) / 2 - rect.top;
          const startZoom = this.viewport.zoom || 1;
          this._touchState = {
            mode: "pinch",
            startDist: startDist,
            startZoom: startZoom,
            worldMidX: (midPx - this.viewport.x) / startZoom,
            worldMidY: (midPy - this.viewport.y) / startZoom,
            moved: true,
          };
          this.isPanning = false;
        };

        const onTouchStart = (e) => {
          if (isIgnoredTarget(e.target)) return;
          if (e.touches.length === 2) {
            e.preventDefault();
            startPinch(e.touches[0], e.touches[1]);
            return;
          }
          if (e.touches.length !== 1) return;
          const touch = e.touches[0];

          const resizeEl = !this.panMode && this.canEdit && e.target.closest ? e.target.closest(".pp-resize-handle") : null;
          if (resizeEl) {
            const cardEl = resizeEl.closest("[data-item-id]");
            const item = cardEl ? this.items.find((i) => i.id === cardEl.getAttribute("data-item-id")) : null;
            if (item) {
              this._touchState = {
                mode: "card-resize",
                item: item,
                startX: touch.clientX,
                origW: item.width || 280,
                moved: false,
              };
              return;
            }
          }

          const headerEl =
            !this.panMode && this.canEdit && !this.connectMode && e.target.closest ? e.target.closest(".pp-card-header") : null;
          if (headerEl && !(e.target.closest && e.target.closest("button, a, input, textarea, select"))) {
            const cardEl = headerEl.closest("[data-item-id]");
            const item = cardEl ? this.items.find((i) => i.id === cardEl.getAttribute("data-item-id")) : null;
            if (item) {
              this.selectedId = item.id;
              this._touchState = {
                mode: "card-drag",
                item: item,
                startX: touch.clientX,
                startY: touch.clientY,
                origX: item.x,
                origY: item.y,
                moved: false,
              };
              return;
            }
          }

          if (e.target === vp || (e.target.classList && e.target.classList.contains("pp-canvas-stage"))) {
            this.selectedId = null;
          }
          this._touchState = {
            mode: "pan",
            startX: touch.clientX,
            startY: touch.clientY,
            origX: this.viewport.x,
            origY: this.viewport.y,
            moved: false,
          };
        };

        const onTouchMove = (e) => {
          if (e.touches.length === 2) {
            if (isIgnoredTarget(e.target) && !this._touchState) return;
            if (!this._touchState || this._touchState.mode !== "pinch") {
              startPinch(e.touches[0], e.touches[1]);
            }
            e.preventDefault();
            const st = this._touchState;
            const t1 = e.touches[0];
            const t2 = e.touches[1];
            const rect = vp.getBoundingClientRect();
            const curDist = Math.max(10, Math.hypot(t2.clientX - t1.clientX, t2.clientY - t1.clientY));
            const nextZoom = Math.max(0.2, Math.min(2.0, +(st.startZoom * (curDist / st.startDist)).toFixed(3)));
            const midPx = (t1.clientX + t2.clientX) / 2 - rect.left;
            const midPy = (t1.clientY + t2.clientY) / 2 - rect.top;
            this.viewport.zoom = nextZoom;
            this.viewport.x = Math.round(midPx - st.worldMidX * nextZoom);
            this.viewport.y = Math.round(midPy - st.worldMidY * nextZoom);
            return;
          }

          if (e.touches.length !== 1 || !this._touchState) return;
          const touch = e.touches[0];
          const st = this._touchState;

          if (st.mode === "pan") {
            const dx = touch.clientX - st.startX;
            const dy = touch.clientY - st.startY;
            if (!st.moved && Math.hypot(dx, dy) > 6) {
              st.moved = true;
              this.isPanning = true;
            }
            if (st.moved) {
              e.preventDefault();
              this.viewport.x = Math.round(st.origX + dx);
              this.viewport.y = Math.round(st.origY + dy);
            }
          } else if (st.mode === "card-drag") {
            const dxScreen = touch.clientX - st.startX;
            const dyScreen = touch.clientY - st.startY;
            if (!st.moved && Math.hypot(dxScreen, dyScreen) > 6) {
              st.moved = true;
            }
            if (st.moved) {
              e.preventDefault();
              const zoom = this.viewport.zoom || 1;
              st.item.x = Math.max(10, Math.round(st.origX + dxScreen / zoom));
              st.item.y = Math.max(10, Math.round(st.origY + dyScreen / zoom));
              this.syncEdgesSvg();
            }
          } else if (st.mode === "card-resize") {
            const dxScreen = touch.clientX - st.startX;
            if (!st.moved && Math.abs(dxScreen) > 4) {
              st.moved = true;
            }
            if (st.moved) {
              e.preventDefault();
              const zoom = this.viewport.zoom || 1;
              st.item.width = Math.max(200, Math.min(720, Math.round(st.origW + dxScreen / zoom)));
            }
          }
        };

        const onTouchEnd = (e) => {
          if (!this._touchState) return;
          if (e.touches.length === 1 && this._touchState.mode === "pinch") {
            this._suppressClickUntil = Date.now() + 280;
            this.scheduleViewportSave();
            const remaining = e.touches[0];
            this._touchState = {
              mode: "pan",
              startX: remaining.clientX,
              startY: remaining.clientY,
              origX: this.viewport.x,
              origY: this.viewport.y,
              moved: true,
            };
            this.isPanning = true;
            return;
          }
          if (e.touches.length > 0) return;

          const st = this._touchState;
          this._touchState = null;
          this.isPanning = false;
          if (!st.moved) return;

          this._suppressClickUntil = Date.now() + 280;
          if (st.mode === "pan" || st.mode === "pinch") {
            this.scheduleViewportSave();
          } else if (st.mode === "card-drag") {
            const touch = (e.changedTouches && e.changedTouches[0]) || { clientX: st.startX, clientY: st.startY };
            this._commitCardDrag(st.item, touch.clientX, touch.clientY, st.origX, st.origY);
          } else if (st.mode === "card-resize") {
            this.patchItem(st.item, { width: st.item.width });
          }
        };

        const onClickCapture = (e) => {
          if (Date.now() < this._suppressClickUntil && !isIgnoredTarget(e.target)) {
            e.preventDefault();
            e.stopPropagation();
          }
        };

        vp.addEventListener("touchstart", onTouchStart, { passive: false });
        vp.addEventListener("touchmove", onTouchMove, { passive: false });
        vp.addEventListener("touchend", onTouchEnd, { passive: false });
        vp.addEventListener("touchcancel", onTouchEnd, { passive: false });
        vp.addEventListener("click", onClickCapture, true);

        this._touchCleanup = () => {
          vp.removeEventListener("touchstart", onTouchStart);
          vp.removeEventListener("touchmove", onTouchMove);
          vp.removeEventListener("touchend", onTouchEnd);
          vp.removeEventListener("touchcancel", onTouchEnd);
          vp.removeEventListener("click", onClickCapture, true);
        };
      },

      onViewportWheel(e) {
        if (
          e.target &&
          e.target.closest &&
          e.target.closest(".pp-shot-drawer, .pp-unsorted-drawer, .pp-zoom-pill, textarea, select")
        ) {
          return;
        }
        e.preventDefault();
        if (e.ctrlKey || e.metaKey) {
          const delta = e.deltaY < 0 ? 0.1 : -0.1;
          this.zoomBy(delta, e.clientX, e.clientY);
        } else {
          this.viewport.x -= e.deltaX;
          this.viewport.y -= e.deltaY;
          this.scheduleViewportSave();
        }
      },

      onViewportMouseDown(e) {
        if (e.button === 1 || this.panMode || this.spaceHeld || e.target === this.$refs.viewport || e.target.classList.contains("pp-canvas-stage")) {
          this.selectedId = null;
          this.isPanning = true;
          const startX = e.clientX;
          const startY = e.clientY;
          const origX = this.viewport.x;
          const origY = this.viewport.y;
          const onMove = (ev) => {
            this.viewport.x = origX + (ev.clientX - startX);
            this.viewport.y = origY + (ev.clientY - startY);
          };
          const onUp = () => {
            this.isPanning = false;
            window.removeEventListener("mousemove", onMove);
            window.removeEventListener("mouseup", onUp);
            this.scheduleViewportSave();
          };
          window.addEventListener("mousemove", onMove);
          window.addEventListener("mouseup", onUp);
        }
      },

      handleKeydown(e) {
        const tag = (e.target && e.target.tagName) || "";
        if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
        if (e.code === "Space") {
          e.preventDefault();
          this.spaceHeld = true;
        } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z") {
          e.preventDefault();
          if (this.canEdit) this.undoLast();
        } else if (e.key === "Escape") {
          this.connectMode = false;
          this.connectSourceId = null;
          this.editingItem = null;
        }
      },

      handleKeyup(e) {
        if (e.code === "Space") {
          this.spaceHeld = false;
        }
      },

      viewportCenterCoords() {
        const rect = this.$refs.viewport ? this.$refs.viewport.getBoundingClientRect() : { width: 900, height: 600 };
        const z = this.viewport.zoom || 1;
        return {
          x: Math.max(40, Math.round((rect.width / 2 - this.viewport.x) / z - 140)),
          y: Math.max(40, Math.round((rect.height / 2 - this.viewport.y) / z - 80)),
        };
      },

      async saveBoardTitle() {
        if (!this.canEdit) return;
        const t = (this.board.title || "").trim();
        if (!t) return;
        try {
          const data = await this.apiFetch(this.endpoints.update, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ title: t }),
          });
          this.board = data.board;
          if (this.breadcrumbs.length) {
            this.breadcrumbs[this.breadcrumbs.length - 1].title = data.board.title;
          }
          this.showToast("Board title saved");
        } catch (err) {
          this.showToast(err.message);
        }
      },

      defaultPayloadForKind(kind) {
        if (kind === "note") return { body: "", variant: "card" };
        if (kind === "checklist") return { items: [{ id: String(Date.now()), text: "First step", done: false }] };
        if (kind === "link") return { url: "https://", description: "" };
        if (kind === "swatch") {
          return {
            colors: [
              { hex: "#0F172A", name: "Obsidian Night" },
              { hex: "#213448", name: "Oxford Blue" },
              { hex: "#4F46E5", name: "Electric Indigo" },
              { hex: "#F59E0B", name: "Tungsten Gold" },
              { hex: "#E2E8F0", name: "Cloud White" },
            ],
          };
        }
        return {};
      },

      startToolDrag(e, kind) {
        this._draggingToolKind = kind;
        this._draggingExistingId = null;
        if (e.dataTransfer) {
          e.dataTransfer.setData("text/plain", "tool:" + kind);
        }
      },

      startExistingItemDrag(e, item) {
        this._draggingExistingId = item.id;
        this._draggingToolKind = null;
        if (e.dataTransfer) {
          e.dataTransfer.setData("text/plain", "item:" + item.id);
        }
      },

      clientToCanvas(clientX, clientY) {
        const rect = this.$refs.viewport.getBoundingClientRect();
        const z = this.viewport.zoom || 1;
        return {
          x: Math.max(20, Math.round((clientX - rect.left - this.viewport.x) / z)),
          y: Math.max(20, Math.round((clientY - rect.top - this.viewport.y) / z)),
        };
      },

      async onViewportDrop(e) {
        if (!this.canEdit) return;
        const pos = this.clientToCanvas(e.clientX, e.clientY);
        if (this._draggingToolKind) {
          const kind = this._draggingToolKind;
          this._draggingToolKind = null;
          await this.addToolItem(kind, "", pos.x, pos.y);
          return;
        }
        if (this._draggingExistingId) {
          const itemId = this._draggingExistingId;
          this._draggingExistingId = null;
          const item = this.items.find((i) => i.id === itemId);
          if (item) {
            await this.patchItem(item, { parent_column_id: null, x: pos.x, y: pos.y });
          }
        }
      },

      async onColumnDrop(e, colItem) {
        this.dragOverColumnId = null;
        if (!this.canEdit) return;
        if (this._draggingToolKind && this._draggingToolKind !== "column") {
          const kind = this._draggingToolKind;
          this._draggingToolKind = null;
          await this.addToolItem(kind, colItem.id);
          return;
        }
        if (this._draggingExistingId && this._draggingExistingId !== colItem.id) {
          const item = this.items.find((i) => i.id === this._draggingExistingId);
          this._draggingExistingId = null;
          if (item && item.kind !== "column") {
            await this.patchItem(item, { parent_column_id: colItem.id });
          }
        }
      },

      async addToolItem(kind, parentColumnId, x, y) {
        if (!this.canEdit) return;
        const center = this.viewportCenterCoords();
        const jitter = (this.items.length % 5) * 18;
        try {
          const data = await this.apiFetch(this.endpoints.items, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              kind: kind,
              title: kind === "note" ? "Note" : "",
              parent_column_id: parentColumnId || "",
              x: x !== undefined ? x : center.x + jitter,
              y: y !== undefined ? y : center.y + jitter,
              payload: this.defaultPayloadForKind(kind),
            }),
          });
          this.items.push(data.item);
          this.undoStack.push({ type: "create", item: JSON.parse(JSON.stringify(data.item)) });
          if (this.undoStack.length > 25) this.undoStack.shift();
          this.selectedId = data.item.id;
          if (typeof window !== "undefined" && window.innerWidth < 768) {
            this.toolRailOpen = false;
          }
        } catch (err) {
          this.showToast(err.message);
        }
      },

      onCardMouseDown(e, item) {
        if (this.panMode || this.spaceHeld || e.button === 1) {
          return;
        }
        e.stopPropagation();
        this.selectedId = item.id;
      },

      async onCardClick(item) {
        if (Date.now() < this._suppressClickUntil) return;
        if (!this.connectMode || !this.canEdit) return;
        if (!this.connectSourceId) {
          this.connectSourceId = item.id;
          return;
        }
        if (this.connectSourceId === item.id) {
          this.connectSourceId = null;
          return;
        }
        const fromId = this.connectSourceId;
        this.connectSourceId = null;
        this.connectMode = false;
        try {
          const data = await this.apiFetch(this.endpoints.edges, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ from_item_id: fromId, to_item_id: item.id, style: "curved" }),
          });
          this.edges.push(data.edge);
          this.showToast("Connector arrow added");
        } catch (err) {
          this.showToast(err.message);
        }
      },

      toggleConnectMode() {
        this.connectMode = !this.connectMode;
        this.connectSourceId = null;
      },

      cancelConnectMode() {
        this.connectMode = false;
        this.connectSourceId = null;
      },

      async deleteEdge(edgeId) {
        try {
          await this.apiFetch(`${this.endpoints.edges}${edgeId}/`, { method: "DELETE" });
          this.edges = this.edges.filter((e) => e.id !== edgeId);
          this.showToast("Connector removed");
        } catch (err) {
          this.showToast(err.message);
        }
      },

      async _commitCardDrag(item, clientX, clientY, origX, origY) {
        if (item.kind !== "column") {
          const pt = this.clientToCanvas(clientX, clientY);
          const targetCol = this.items.find(
            (c) =>
              c.kind === "column" &&
              c.id !== item.id &&
              !c.is_unsorted &&
              pt.x >= c.x &&
              pt.x <= c.x + (c.width || 300) &&
              pt.y >= c.y &&
              pt.y <= c.y + Math.max(c.height || 300, 320)
          );
          if (targetCol) {
            await this.patchItem(item, { parent_column_id: targetCol.id });
            return;
          }
        }

        this.undoStack.push({ type: "move", id: item.id, prevX: origX, prevY: origY });
        if (this.undoStack.length > 25) this.undoStack.shift();
        await this.patchItem(item, { x: item.x, y: item.y });
      },

      startCardDrag(e, item) {
        if (!this.canEdit || this.connectMode || this.panMode || this.spaceHeld) return;
        if (e.button !== 0) return;
        e.preventDefault();
        const startX = e.clientX;
        const startY = e.clientY;
        const origX = item.x;
        const origY = item.y;
        const zoom = this.viewport.zoom || 1;
        let moved = false;

        const onMove = (ev) => {
          const dx = (ev.clientX - startX) / zoom;
          const dy = (ev.clientY - startY) / zoom;
          if (Math.abs(dx) > 2 || Math.abs(dy) > 2) moved = true;
          item.x = Math.max(10, Math.round(origX + dx));
          item.y = Math.max(10, Math.round(origY + dy));
          this.syncEdgesSvg();
        };

        const onUp = async (ev) => {
          window.removeEventListener("mousemove", onMove);
          window.removeEventListener("mouseup", onUp);
          if (!moved) return;
          await this._commitCardDrag(item, ev.clientX, ev.clientY, origX, origY);
        };

        window.addEventListener("mousemove", onMove);
        window.addEventListener("mouseup", onUp);
      },

      startCardResize(e, item) {
        if (!this.canEdit) return;
        e.preventDefault();
        const startX = e.clientX;
        const origW = item.width || 280;
        const zoom = this.viewport.zoom || 1;
        const onMove = (ev) => {
          item.width = Math.max(200, Math.min(720, Math.round(origW + (ev.clientX - startX) / zoom)));
        };
        const onUp = async () => {
          window.removeEventListener("mousemove", onMove);
          window.removeEventListener("mouseup", onUp);
          await this.patchItem(item, { width: item.width });
        };
        window.addEventListener("mousemove", onMove);
        window.addEventListener("mouseup", onUp);
      },

      async patchItem(item, body) {
        try {
          const data = await this.apiFetch(`${this.endpoints.items}${item.id}/`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          });
          const idx = this.items.findIndex((i) => i.id === item.id);
          if (idx !== -1) this.items.splice(idx, 1, data.item);
        } catch (err) {
          this.showToast(err.message);
        }
      },

      async detachFromColumn(child) {
        const col = this.items.find((c) => c.id === child.parent_column_id);
        const targetX = col ? col.x + (col.width || 300) + 28 : 140;
        const targetY = col ? col.y + 40 : 140;
        await this.patchItem(child, { parent_column_id: null, x: targetX, y: targetY });
      },

      async moveToUnsorted(item) {
        await this.patchItem(item, { is_unsorted: true, parent_column_id: null });
        this.showToast("Moved to Unsorted");
      },

      async restoreFromUnsorted(item) {
        const center = this.viewportCenterCoords();
        await this.patchItem(item, { is_unsorted: false, x: center.x, y: center.y });
      },

      async deleteItem(item) {
        if (!this.canEdit) return;
        const snapshot = JSON.parse(JSON.stringify(item));
        try {
          await this.apiFetch(`${this.endpoints.items}${item.id}/`, { method: "DELETE" });
          this.items = this.items.filter((i) => i.id !== item.id);
          this.edges = this.edges.filter((e) => e.from_item_id !== item.id && e.to_item_id !== item.id);
          this.undoStack.push({ type: "delete", item: snapshot });
          if (this.undoStack.length > 25) this.undoStack.shift();
          this.showToast("Card removed (Ctrl+Z to undo)");
        } catch (err) {
          this.showToast(err.message);
        }
      },

      async undoLast() {
        const action = this.undoStack.pop();
        if (!action) return;
        if (action.type === "move") {
          const item = this.items.find((i) => i.id === action.id);
          if (item) {
            await this.patchItem(item, { x: action.prevX, y: action.prevY });
            this.showToast("Undid move");
          }
        } else if (action.type === "create") {
          const item = this.items.find((i) => i.id === action.item.id);
          if (item) {
            await this.apiFetch(`${this.endpoints.items}${item.id}/`, { method: "DELETE" }).catch(() => {});
            this.items = this.items.filter((i) => i.id !== item.id);
            this.showToast("Undid new card");
          }
        } else if (action.type === "delete") {
          const orig = action.item;
          try {
            const data = await this.apiFetch(this.endpoints.items, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                kind: orig.kind,
                title: orig.title,
                parent_column_id: orig.parent_column_id || "",
                media_asset_id: orig.media_asset_id || "",
                target_board_id: orig.target_board_id || "",
                x: orig.x,
                y: orig.y,
                width: orig.width,
                height: orig.height,
                payload: orig.payload || {},
              }),
            });
            this.items.push(data.item);
            this.showToast("Restored deleted card");
          } catch (err) {
            this.showToast(err.message);
          }
        }
      },

      openItemEditor(item) {
        const p = item.payload || {};
        const colors = (p.colors || []).map((c) => c.hex).join(", ");
        this.editForm = {
          title: item.title || "",
          body: p.body || "",
          variant: p.variant || "card",
          url: p.url || "",
          description: p.description || "",
          swatchHexCsv: colors,
          meta: Object.assign(
            { film_source: "", director_dp: "", framing: "", lighting: "", lens: "", camera_motion: "", notes: "" },
            p.meta || {}
          ),
        };
        this.editingItem = item;
      },

      async saveItemEditor() {
        if (!this.editingItem) return;
        const item = this.editingItem;
        const nextPayload = Object.assign({}, item.payload || {});
        if (item.kind === "note") {
          nextPayload.body = this.editForm.body;
          nextPayload.variant = this.editForm.variant;
        } else if (item.kind === "link") {
          nextPayload.url = this.editForm.url;
          nextPayload.description = this.editForm.description;
        } else if (item.kind === "shot_ref") {
          nextPayload.meta = Object.assign({}, this.editForm.meta);
        } else if (item.kind === "swatch") {
          const hexes = this.editForm.swatchHexCsv
            .split(",")
            .map((s) => s.trim().toUpperCase())
            .filter((s) => /^#[0-9A-F]{6}$/.test(s));
          nextPayload.colors = hexes.map((hx) => ({ hex: hx, name: hx }));
        }
        await this.patchItem(item, { title: this.editForm.title, payload: nextPayload });
        this.editingItem = null;
        this.showToast("Saved card");
      },

      async toggleChecklistItem(item, checkId) {
        if (!this.canEdit) return;
        const nextPayload = JSON.parse(JSON.stringify(item.payload || { items: [] }));
        nextPayload.items = (nextPayload.items || []).map((row) =>
          row.id === checkId ? Object.assign({}, row, { done: !row.done }) : row
        );
        await this.patchItem(item, { payload: nextPayload });
      },

      async addChecklistRow(item, event) {
        if (!this.canEdit) return;
        const input = event.target.querySelector("input[name=text]");
        const text = input ? input.value.trim() : "";
        if (!text) return;
        const nextPayload = JSON.parse(JSON.stringify(item.payload || { items: [] }));
        nextPayload.items = (nextPayload.items || []).concat([
          { id: "chk-" + Date.now(), text: text, done: false },
        ]);
        input.value = "";
        await this.patchItem(item, { payload: nextPayload });
      },

      async copyHex(hx) {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(hx).catch(() => {});
        }
        this.showToast("Copied " + hx);
      },

      async addMediaAssetCard(asset) {
        this.mediaPickerOpen = false;
        const center = this.viewportCenterCoords();
        try {
          const data = await this.apiFetch(this.endpoints.items, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              kind: "image",
              title: asset.title,
              media_asset_id: asset.id,
              x: center.x,
              y: center.y,
              payload: { image_url: asset.url },
            }),
          });
          this.items.push(data.item);
          this.showToast("Added image from Media Library");
        } catch (err) {
          this.showToast(err.message);
        }
      },

      selectProvider(slug) {
        this.activeProvider = slug;
        this.runShotSearch();
      },

      async runShotSearch() {
        this.searchingShots = true;
        this.shotError = "";
        this.shotNotice = "";
        try {
          const url = `${this.endpoints.shotSearch}?provider=${encodeURIComponent(this.activeProvider)}&q=${encodeURIComponent(this.shotQuery)}`;
          const data = await this.apiFetch(url, { method: "GET" });
          this.shotResults = data.results || [];
          this.shotNotice = data.notice || "";
          this.shotError = data.error || "";
          this.shotExternalUrl = data.external_search_url || "";
        } catch (err) {
          this.shotError = err.message;
        } finally {
          this.searchingShots = false;
        }
      },

      async pinSearchResult(res) {
        const center = this.viewportCenterCoords();
        try {
          const data = await this.apiFetch(this.endpoints.shotClip, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              board_id: this.board.id,
              provider: res.provider,
              external_id: res.id,
              title: res.title,
              source_url: res.source_url,
              image_url: res.image_url || res.thumb_url,
              x: center.x,
              y: center.y,
              meta: {
                film_source: res.film_source,
                director_dp: res.director_dp,
                framing: res.framing,
                lighting: res.lighting,
                lens: res.lens,
                camera_motion: res.camera_motion,
                notes: res.notes,
                attribution: res.attribution,
              },
            }),
          });
          if (data.item) this.items.push(data.item);
          this.showToast("Pinned shot reference to canvas");
        } catch (err) {
          this.showToast(err.message);
        }
      },

      async submitShotClip(allowMetadataOnly) {
        this.clipping = true;
        this.clipError = "";
        this.clipBlockedRemote = false;
        const center = this.viewportCenterCoords();

        try {
          let data;
          if (this.clipMode === "file" && this.clipFile) {
            const fd = new FormData();
            fd.append("board_id", this.board.id);
            fd.append("file", this.clipFile);
            fd.append("title", this.clipForm.title || this.clipFile.name);
            fd.append("provider", "upload");
            fd.append("framing", this.clipForm.framing);
            fd.append("lighting", this.clipForm.lighting);
            fd.append("lens", this.clipForm.lens);
            fd.append("film_source", this.clipForm.filmSource);
            fd.append("notes", this.clipForm.notes);
            fd.append("x", String(center.x));
            fd.append("y", String(center.y));
            data = await this.apiFetch(this.endpoints.shotClip, { method: "POST", body: fd });
          } else {
            data = await this.apiFetch(this.endpoints.shotClip, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                board_id: this.board.id,
                provider: this.clipForm.sourceUrl.includes("shotdeck") ? "shotdeck" : "custom",
                title: this.clipForm.title,
                source_url: this.clipForm.sourceUrl,
                image_url: this.clipForm.sourceUrl,
                allow_metadata_only: Boolean(allowMetadataOnly),
                x: center.x,
                y: center.y,
                meta: {
                  film_source: this.clipForm.filmSource,
                  framing: this.clipForm.framing,
                  lighting: this.clipForm.lighting,
                  lens: this.clipForm.lens,
                  notes: this.clipForm.notes,
                },
              }),
            });
          }

          if (data.item) this.items.push(data.item);
          this.clipForm = { title: "", sourceUrl: "", framing: "", lighting: "", lens: "", filmSource: "", notes: "" };
          this.clipFile = null;
          if (this.$refs.clipFileInput) this.$refs.clipFileInput.value = "";
          this.showToast("Shot clipped to board");
        } catch (err) {
          this.clipError = err.message;
          this.clipBlockedRemote = Boolean(err.data && err.data.blocked_remote);
        } finally {
          this.clipping = false;
        }
      },

      async runShotAngleExtractor() {
        if (this.extractingAngles || !this.canEdit) return;
        this.extractingAngles = true;
        this.videoToolsError = "";
        try {
          const fd = new FormData();
          fd.append("board_id", this.board.id);
          fd.append("response_format", "json");
          if (this.videoToolsForm.mediaAssetId) fd.append("media_asset_id", this.videoToolsForm.mediaAssetId);
          if (this.videoToolsFile) fd.append("file", this.videoToolsFile);
          if (this.videoToolsForm.videoUrl) fd.append("video_url", this.videoToolsForm.videoUrl);
          const data = await this.apiFetch(this.endpoints.extractAngles, { method: "POST", body: fd });
          if (Array.isArray(data.items)) {
            data.items.forEach((it) => this.items.push(it));
          }
          this.videoToolsFile = null;
          if (this.$refs.videoToolFileInput) this.$refs.videoToolFileInput.value = "";
          this.showToast(`Extracted ${data.angles_count || 0} shot angles onto canvas`);
        } catch (err) {
          this.videoToolsError = err.message || "Shot-angle extraction failed.";
        } finally {
          this.extractingAngles = false;
        }
      },

      async runStylePacingAnalyzer() {
        if (this.analyzingPacing || !this.canEdit) return;
        this.analyzingPacing = true;
        this.videoToolsError = "";
        try {
          const fd = new FormData();
          fd.append("board_id", this.board.id);
          if (this.videoToolsForm.mediaAssetId) fd.append("media_asset_id", this.videoToolsForm.mediaAssetId);
          if (this.videoToolsFile) fd.append("file", this.videoToolsFile);
          if (this.videoToolsForm.videoUrl) fd.append("video_url", this.videoToolsForm.videoUrl);
          const data = await this.apiFetch(this.endpoints.analyzePacing, { method: "POST", body: fd });
          if (data.item) this.items.push(data.item);
          this.videoToolsFile = null;
          if (this.$refs.videoToolFileInput) this.$refs.videoToolFileInput.value = "";
          this.showToast("Pinned Style Brief card onto canvas");
        } catch (err) {
          this.videoToolsError = err.message || "Pacing analysis failed.";
        } finally {
          this.analyzingPacing = false;
        }
      },

      async promoteToPost() {
        if (this.promoting || !this.canEdit) return;
        this.promoting = true;
        try {
          const data = await this.apiFetch(this.endpoints.promote, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({}),
          });
          if (data.compose_url) {
            window.location.href = data.compose_url;
          }
        } catch (err) {
          this.showToast(err.message);
          this.promoting = false;
        }
      },
    };
  };
})();
