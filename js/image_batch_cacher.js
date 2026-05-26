import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";


const CONTROL_NODE_TYPES = new Set([
  "CG_ImageBatchCacher",
]);
const REFRESH_LABEL = "↻";
const CONTROL_GAP = 4;
const WIDGET_TEXT_SCALE_THRESHOLD = 0.5;
const DEFAULT_CACHE_NAME = "stage_1";
const DEFAULT_CACHE_DIR = "image_cache";
const CACHE_STATUS_EVENT = "image_batch_cacher_status";


function isCacheNode(node) {
  return CONTROL_NODE_TYPES.has(node?.comfyClass);
}


function widgetByName(node, name) {
  return node.widgets?.find((candidate) => candidate.name === name);
}


function widgetValue(node, name, fallback = "") {
  return widgetByName(node, name)?.value ?? fallback;
}


function cleanCacheValue(value, fallback) {
  const cleaned = String(value ?? fallback).trim();
  return cleaned || fallback;
}


function cachePayload(node) {
  return {
    cache_name: cleanCacheValue(widgetValue(node, "cache_name", DEFAULT_CACHE_NAME), DEFAULT_CACHE_NAME),
    cache_dir: cleanCacheValue(widgetValue(node, "cache_dir", DEFAULT_CACHE_DIR), DEFAULT_CACHE_DIR),
  };
}


function cacheKey(payload) {
  const cacheDir = cleanCacheValue(payload?.cache_dir, DEFAULT_CACHE_DIR);
  const cacheName = cleanCacheValue(payload?.cache_name, DEFAULT_CACHE_NAME);
  return `${cacheDir}\0${cacheName}`;
}


function graphCachePayloads() {
  const payloads = [];
  const seen = new Set();

  for (const node of app.graph?._nodes ?? []) {
    if (!isCacheNode(node)) continue;

    const payload = cachePayload(node);
    const key = cacheKey(payload);
    if (seen.has(key)) continue;

    seen.add(key);
    payloads.push(payload);
  }

  return payloads;
}


function formatBytes(bytes) {
  if (!Number.isFinite(bytes)) return "";

  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }

  const precision = unit <= 1 ? 0 : 1;
  return `${value.toFixed(precision)} ${units[unit]}`;
}


function labelButton(widget, label) {
  if (!widget) return;
  widget.name = label;
}


function setDeleteEnabled(widget, enabled, label = null) {
  if (!widget) return;

  widget.disabled = !enabled;
  widget.readonly = !enabled;
  labelButton(widget, label ?? (enabled ? "Delete This Cache" : "No Cache To Delete"));
}


function controlHeight() {
  return globalThis.LiteGraph?.NODE_WIDGET_HEIGHT ?? 20;
}


function refreshWidth() {
  return controlHeight() + 4;
}


function shouldDrawWidgetText() {
  return (app.canvas?.ds?.scale ?? 1) > WIDGET_TEXT_SCALE_THRESHOLD;
}


function canvasButtonAdapter(widget) {
  return {
    serialize: false,
    get disabled() {
      return widget.deleteDisabled;
    },
    set disabled(value) {
      widget.deleteDisabled = !!value;
    },
    get readonly() {
      return widget.deleteDisabled;
    },
    set readonly(value) {
      widget.deleteDisabled = !!value;
    },
    get name() {
      return widget.label;
    },
    set name(value) {
      widget.label = value;
    },
  };
}


function pointInBounds(pos, bounds) {
  if (!bounds) return false;
  return pos[0] >= bounds.x && pos[0] <= bounds.x + bounds.w && pos[1] >= bounds.y && pos[1] <= bounds.y + bounds.h;
}


function drawButton(ctx, bounds, label, disabled, showText, fontScale = 0.58) {
  ctx.save();
  ctx.fillStyle = disabled ? "#2a2a2a" : "#222";
  ctx.strokeStyle = disabled ? "#555" : "#777";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.rect(bounds.x, bounds.y, bounds.w, bounds.h);
  ctx.fill();
  ctx.stroke();

  if (showText) {
    ctx.fillStyle = disabled ? "#999" : "#fff";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.font = `${Math.max(10, Math.floor(bounds.h * fontScale))}px sans-serif`;
    ctx.fillText(label, bounds.x + bounds.w / 2, bounds.y + bounds.h / 2, Math.max(0, bounds.w - 8));
  }

  ctx.restore();
}


function addCanvasDeleteRefreshControls(node) {
  if (typeof node.addCustomWidget !== "function") return false;

  try {
    const widget = {
      type: "image_batch_cache_controls",
      name: "cache_controls",
      label: "No Cache To Delete",
      deleteDisabled: true,
      serialize: false,

      computeSize(width) {
        return [width, controlHeight()];
      },

      draw(ctx, _node, width, y) {
        const margin = 15;
        const height = controlHeight();
        const totalWidth = Math.max(0, width - margin * 2);
        const iconWidth = refreshWidth();
        const deleteWidth = Math.max(0, totalWidth - iconWidth - CONTROL_GAP);

        this.deleteBounds = { x: margin, y, w: deleteWidth, h: height };
        this.refreshBounds = { x: margin + deleteWidth + CONTROL_GAP, y, w: iconWidth, h: height };

        const showText = shouldDrawWidgetText();
        drawButton(ctx, this.deleteBounds, this.label, this.deleteDisabled, showText);
        drawButton(ctx, this.refreshBounds, REFRESH_LABEL, false, showText, 0.72);
      },

      mouse(event, pos) {
        if (!["pointerdown", "mousedown", "click"].includes(event.type)) return false;

        if (pointInBounds(pos, this.refreshBounds)) {
          refreshAllStatuses();
          event.preventDefault?.();
          event.stopPropagation?.();
          return true;
        }

        if (pointInBounds(pos, this.deleteBounds)) {
          if (!this.deleteDisabled) {
            deleteCachedImages(node);
          }
          event.preventDefault?.();
          event.stopPropagation?.();
          return true;
        }

        return false;
      },
    };

    node.addCustomWidget(widget);

    node.__imageBatchCacherDeleteWidget = canvasButtonAdapter(widget);
    node.__imageBatchCacherRefreshWidget = { serialize: false };
    return true;
  } catch (error) {
    console.warn("[Image Batch Cacher] Falling back to standard cache buttons:", error);
    return false;
  }
}


function addFallbackDeleteRefreshControls(node) {
  node.__imageBatchCacherDeleteWidget = node.addWidget("button", "No Cache To Delete", null, () => {
    deleteCachedImages(node);
  });
  node.__imageBatchCacherDeleteWidget.serialize = false;

  node.__imageBatchCacherRefreshWidget = node.addWidget("button", REFRESH_LABEL, null, () => {
    refreshAllStatuses();
  });
  node.__imageBatchCacherRefreshWidget.serialize = false;
  node.__imageBatchCacherRefreshWidget.tooltip = "Refresh all image cache statuses";
}


function statusUrl(payload) {
  const params = new URLSearchParams({
    cache_name: payload.cache_name ?? DEFAULT_CACHE_NAME,
    cache_dir: payload.cache_dir ?? DEFAULT_CACHE_DIR,
  });
  return `/image_batch_cacher/status?${params}`;
}


function setStatus(node, status) {
  node.__imageBatchCacherStatus = status;

  const deleteWidget = node.__imageBatchCacherDeleteWidget;
  if (!status?.ok) {
    setDeleteEnabled(deleteWidget, false, "Cache Status Error");
    node.setDirtyCanvas?.(true, true);
    return;
  }

  if (status.exists) {
    const size = formatBytes(status.size);
    setDeleteEnabled(deleteWidget, true, size ? `Delete This Cache (${size})` : "Delete This Cache");
  } else {
    setDeleteEnabled(deleteWidget, false, "No Cache To Delete");
  }

  node.setDirtyCanvas?.(true, true);
}


function applyStatusToMatchingNodes(status) {
  if (!status?.cache_name || !status?.cache_dir) return false;

  const key = cacheKey(status);
  let matched = false;

  for (const node of app.graph?._nodes ?? []) {
    if (!isCacheNode(node)) continue;
    if (cacheKey(cachePayload(node)) !== key) continue;

    setStatus(node, { ok: true, ...status });
    matched = true;
  }

  return matched;
}


function installApiListeners() {
  if (app.__imageBatchCacherApiListenersInstalled) return;
  app.__imageBatchCacherApiListenersInstalled = true;

  api.addEventListener(CACHE_STATUS_EVENT, (event) => {
    if (!applyStatusToMatchingNodes(event.detail)) {
      refreshAllStatusesSoon();
    }
  });
}


async function refreshNodeStatus(node) {
  if (!isCacheNode(node)) return;

  try {
    const response = await api.fetchApi(statusUrl(cachePayload(node)));
    const data = await response.json();
    setStatus(node, { ok: response.ok && data.ok, ...data });
  } catch (error) {
    console.error("[Image Batch Cacher] Could not refresh cache status:", error);
    setStatus(node, { ok: false });
  }
}


function refreshAllStatuses() {
  for (const node of app.graph?._nodes ?? []) {
    if (isCacheNode(node)) {
      refreshNodeStatus(node);
    }
  }
}


function refreshAllStatusesSoon() {
  window.clearTimeout(app.__imageBatchCacherRefreshTimer);
  app.__imageBatchCacherRefreshTimer = window.setTimeout(refreshAllStatuses, 200);
}


async function deleteCachedImages(node) {
  const widget = node.__imageBatchCacherDeleteWidget;
  if (widget?.disabled) return;

  labelButton(widget, "Deleting...");
  node.setDirtyCanvas?.(true, true);

  try {
    const response = await api.fetchApi("/image_batch_cacher/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(cachePayload(node)),
    });
    const data = await response.json();

    if (!response.ok || !data.ok) {
      throw new Error(data.error || response.statusText || "Delete failed");
    }
  } catch (error) {
    console.error("[Image Batch Cacher] Could not delete cached images:", error);
    labelButton(widget, "Delete Failed");
    node.setDirtyCanvas?.(true, true);
    window.setTimeout(() => refreshNodeStatus(node), 1800);
    return;
  }

  refreshAllStatuses();
}


async function deleteAllCachedImages(node) {
  const payloads = graphCachePayloads();
  if (!payloads.length) return;

  const confirmed = window.confirm(
    `Delete ${payloads.length} image cache file${payloads.length === 1 ? "" : "s"} for this workflow?`
  );
  if (!confirmed) return;

  const widget = node.__imageBatchCacherDeleteAllWidget;
  labelButton(widget, "Deleting All...");
  node.setDirtyCanvas?.(true, true);

  try {
    const response = await api.fetchApi("/image_batch_cacher/delete_all", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ caches: payloads }),
    });
    const data = await response.json();

    if (!response.ok || !data.ok) {
      throw new Error(data.error || response.statusText || "Delete all failed");
    }

    labelButton(widget, `Deleted ${data.deleted}`);
  } catch (error) {
    console.error("[Image Batch Cacher] Could not delete all cached images:", error);
    labelButton(widget, "Delete All Failed");
  }

  node.setDirtyCanvas?.(true, true);
  window.setTimeout(() => {
    labelButton(widget, "Delete All Caches");
    refreshAllStatuses();
  }, 1800);
}


function wrapCacheWidgetCallback(node, widget) {
  if (!widget || widget.__imageBatchCacherWrapped) return;
  widget.__imageBatchCacherWrapped = true;

  const original = widget.callback;
  widget.callback = function (...args) {
    const result = original?.apply(this, args);
    refreshAllStatusesSoon();
    return result;
  };
}


function wrapExecutedCallback(node) {
  if (node.__imageBatchCacherExecutedWrapped) return;
  node.__imageBatchCacherExecutedWrapped = true;

  const original = node.onExecuted;
  node.onExecuted = function (...args) {
    const result = original?.apply(this, args);
    refreshAllStatusesSoon();
    return result;
  };
}


function installNodeUi(node) {
  if (!isCacheNode(node) || node.__imageBatchCacherUiInstalled) return;
  node.__imageBatchCacherUiInstalled = true;

  if (!addCanvasDeleteRefreshControls(node)) {
    addFallbackDeleteRefreshControls(node);
  }
  setDeleteEnabled(node.__imageBatchCacherDeleteWidget, false);

  node.__imageBatchCacherDeleteAllWidget = node.addWidget("button", "Delete All Caches", null, () => {
    deleteAllCachedImages(node);
  });
  node.__imageBatchCacherDeleteAllWidget.serialize = false;

  wrapCacheWidgetCallback(node, widgetByName(node, "cache_name"));
  wrapCacheWidgetCallback(node, widgetByName(node, "cache_dir"));
  wrapExecutedCallback(node);

  refreshNodeStatus(node);
}


app.registerExtension({
  name: "cg.image-batch-cacher",

  setup() {
    installApiListeners();
  },

  nodeCreated(node) {
    installNodeUi(node);
  },

  loadedGraphNode(node) {
    installNodeUi(node);
    refreshAllStatusesSoon();
  },

  afterConfigureGraph() {
    refreshAllStatusesSoon();
  },
});
