"use strict";

(() => {
  const PROTOCOL = "livingproof-view/1";
  const DOCS_URL = "https://docs.livingprooflabs.com/livingproof-evaluator-scenario/";
  const SVG_NS = "http://www.w3.org/2000/svg";

  const ALLOWED_SVG_TAGS = new Set([
    "svg",
    "title",
    "desc",
    "g",
    "rect",
    "circle",
    "ellipse",
    "line",
    "polyline",
    "polygon",
    "path",
    "text",
    "tspan",
  ]);

  const ALLOWED_SVG_ATTRS = new Set([
    "viewBox",
    "role",
    "aria-labelledby",
    "aria-label",
    "id",
    "x",
    "y",
    "x1",
    "y1",
    "x2",
    "y2",
    "cx",
    "cy",
    "r",
    "rx",
    "ry",
    "width",
    "height",
    "d",
    "points",
    "fill",
    "fill-opacity",
    "stroke",
    "stroke-width",
    "stroke-linecap",
    "stroke-linejoin",
    "stroke-dasharray",
    "opacity",
    "text-anchor",
    "font-size",
    "font-weight",
    "font-family",
    "dominant-baseline",
    "dx",
    "dy",
    "transform",
  ]);

  const SAFE_PAINT_RE =
    /^(?:none|currentColor|#[0-9a-fA-F]{3,8}|var\(--[a-z0-9-]+(?:,\s*#[0-9a-fA-F]{3,8})?\))$/;

  const STEP_FALLBACK_SUFFIXES = [
    [
      "exit-reached",
      "Reaches the exit in time",
      "Checks that the robot crosses the exit within the time limit.",
    ],
    [
      "passes-through-places",
      "Passes through required places",
      "Checks that the robot passes through each required place in order before crossing the exit.",
    ],
    [
      "turned",
      "Passes through the corner",
      "Checks that the robot passes through the corner before crossing the exit.",
    ],
    [
      "lateral-offset",
      "Stays near the route",
      "Checks that the robot stays within the lateral distance limit from the route.",
    ],
    [
      "lateral-limit",
      "Stays near the route",
      "Checks that the robot stays within the lateral distance limit from the route.",
    ],
    [
      "route-limit",
      "Stays near the route",
      "Checks that the robot stays within the lateral distance limit from the route.",
    ],
    [
      "wall-contact",
      "Keeps clear of the walls",
      "Checks that the robot makes no contact with any wall during the trial.",
    ],
    [
      "fall",
      "Stays upright",
      "Checks that the robot base stays at or above the fall height limit.",
    ],
  ];

  const THEME_TOKEN_RE = /^(?:--)?[a-z0-9-]+$/;

  const appEl = document.getElementById("app");
  const pendingReads = new Map();
  let readCounter = 0;
  let lastHeight = 0;

  function post(message) {
    if (window.parent && window.parent !== window) {
      window.parent.postMessage({ protocol: PROTOCOL, ...message }, "*");
    }
  }

  function measureHeight() {
    if (!appEl) {
      return 0;
    }
    const appRect = appEl.getBoundingClientRect();
    return Math.ceil(Math.max(appRect.height, appEl.scrollHeight));
  }

  function reportHeight() {
    const height = measureHeight();
    if (height > 0 && height !== lastHeight) {
      lastHeight = height;
      post({ type: "resize", height });
    }
  }

  if (typeof ResizeObserver === "function" && appEl) {
    const observer = new ResizeObserver(() => reportHeight());
    observer.observe(appEl);
  }

  function applyTheme(theme) {
    if (!theme || typeof theme !== "object") {
      return;
    }
    const root = document.documentElement;
    const scheme = theme.scheme || theme.mode;
    if (scheme === "light" || scheme === "dark") {
      root.dataset.theme = scheme;
    } else {
      delete root.dataset.theme;
    }
    const tokens = theme.tokens;
    if (tokens && typeof tokens === "object") {
      for (const [key, value] of Object.entries(tokens)) {
        if (typeof key === "string" && THEME_TOKEN_RE.test(key) && typeof value === "string") {
          const prop = key.startsWith("--") ? key : `--${key}`;
          root.style.setProperty(prop, value);
        }
      }
    }
  }

  function applyPage(mode) {
    const root = document.documentElement;
    if (mode === "print" || mode === "screen") {
      root.dataset.page = mode;
    } else {
      delete root.dataset.page;
    }
  }

  function requestFile(path) {
    return new Promise((resolve) => {
      readCounter += 1;
      const id = `read-${readCounter}`;
      const timer = window.setTimeout(() => {
        if (pendingReads.has(id)) {
          pendingReads.delete(id);
          resolve({ ok: false, error: "Timed out waiting for artifact file." });
        }
      }, 3000);
      pendingReads.set(id, {
        resolve: (payload) => {
          window.clearTimeout(timer);
          resolve(payload);
        },
      });
      post({ type: "read", id, path });
    });
  }

  function handleFileResponse(msg) {
    const pending = pendingReads.get(msg.id);
    if (!pending) {
      return;
    }
    pendingReads.delete(msg.id);
    if (!msg.ok) {
      pending.resolve({ ok: false, error: msg.error || "Could not read artifact file." });
      return;
    }
    if (typeof msg.text === "string") {
      pending.resolve({ ok: true, text: msg.text });
      return;
    }
    if (msg.bytes instanceof ArrayBuffer || ArrayBuffer.isView(msg.bytes)) {
      const decoder = new TextDecoder("utf-8");
      const text = decoder.decode(msg.bytes);
      pending.resolve({ ok: true, text });
      return;
    }
    if (typeof msg.base64 === "string") {
      try {
        const binary = window.atob(msg.base64);
        const bytes = new Uint8Array(binary.length);
        for (let i = 0; i < binary.length; i += 1) {
          bytes[i] = binary.charCodeAt(i);
        }
        pending.resolve({ ok: true, text: new TextDecoder("utf-8").decode(bytes) });
      } catch {
        pending.resolve({ ok: false, error: "Could not decode artifact bytes." });
      }
      return;
    }
    pending.resolve({ ok: false, error: "File response carried no text or bytes." });
  }

  function sanitizeSvgElement(node, isRoot) {
    if (!node || node.nodeType !== Node.ELEMENT_NODE) {
      return null;
    }
    const tag = node.localName;
    if (!ALLOWED_SVG_TAGS.has(tag)) {
      return null;
    }
    if (isRoot && tag !== "svg") {
      return null;
    }
    const clean = document.createElementNS(SVG_NS, tag);
    for (const attr of Array.from(node.attributes)) {
      const name = attr.name;
      const value = attr.value;
      if (!ALLOWED_SVG_ATTRS.has(name)) {
        continue;
      }
      if (isRoot && (name === "width" || name === "height")) {
        continue;
      }
      if ((name === "fill" || name === "stroke") && !SAFE_PAINT_RE.test(value.trim())) {
        continue;
      }
      clean.setAttribute(name, value);
    }
    if (tag === "title" || tag === "desc" || tag === "text" || tag === "tspan") {
      for (const child of Array.from(node.childNodes)) {
        if (child.nodeType === Node.TEXT_NODE) {
          clean.appendChild(document.createTextNode(child.nodeValue || ""));
        } else if (child.nodeType === Node.ELEMENT_NODE && child.localName === "tspan") {
          const nested = sanitizeSvgElement(child, false);
          if (nested) {
            clean.appendChild(nested);
          }
        }
      }
      return clean;
    }
    for (const child of Array.from(node.childNodes)) {
      if (child.nodeType === Node.ELEMENT_NODE) {
        const nested = sanitizeSvgElement(child, false);
        if (nested) {
          clean.appendChild(nested);
        }
      }
    }
    return clean;
  }

  function parseSafeSvg(svgText) {
    if (typeof svgText !== "string" || !svgText.trim()) {
      return null;
    }
    const parser = new DOMParser();
    const doc = parser.parseFromString(svgText, "image/svg+xml");
    if (doc.querySelector("parsererror")) {
      return null;
    }
    const root = doc.documentElement;
    if (!root || root.localName !== "svg") {
      return null;
    }
    const safeRoot = sanitizeSvgElement(root, true);
    if (!safeRoot) {
      return null;
    }
    const titleEl = safeRoot.querySelector(":scope > title");
    const descEl = safeRoot.querySelector(":scope > desc");
    return {
      svg: safeRoot,
      title: titleEl ? (titleEl.textContent || "").trim() : "",
      description: descEl ? (descEl.textContent || "").trim() : "",
    };
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function verdictInfo(verdict) {
    if (verdict === "PASS") {
      return { label: "Met", cls: "is-pass" };
    }
    if (verdict === "FAIL") {
      return { label: "Missed", cls: "is-fail" };
    }
    if (verdict === "NOT_EVALUATED") {
      return { label: "Not evaluated", cls: "is-inconclusive" };
    }
    return { label: "Inconclusive", cls: "is-inconclusive" };
  }

  function overallOutcome(steps) {
    const verdicts = steps.map((step) => step && step.verdict);
    if (verdicts.includes("FAIL")) {
      return {
        label: "Missed",
        cls: "is-fail",
        title: "Scenario checks missed",
      };
    }
    if (verdicts.length > 0 && verdicts.every((v) => v === "PASS")) {
      return {
        label: "Passed",
        cls: "is-pass",
        title: "All scenario checks met",
      };
    }
    return {
      label: "Inconclusive",
      cls: "is-inconclusive",
      title: "Scenario could not be fully graded",
    };
  }

  function formatNumber(value) {
    if (typeof value !== "number" || !Number.isFinite(value)) {
      return "";
    }
    const fixed = value.toFixed(2);
    return Number(fixed) === value ? fixed : String(Number(value.toPrecision(4)));
  }

  function buildMetricItems(step) {
    const details = step && step.details;
    if (!details || typeof details !== "object") {
      return [];
    }
    const items = [];
    const hasObserved =
      typeof details.observed === "number" &&
      Number.isFinite(details.observed) &&
      typeof details.threshold === "number" &&
      Number.isFinite(details.threshold) &&
      typeof details.unit === "string";
    if (hasObserved) {
      if (details.unit === "contacts") {
        const obs = Math.round(details.observed);
        const thr = Math.round(details.threshold);
        items.push(`Observed: ${obs} ${obs === 1 ? "contact" : "contacts"}`);
        items.push(`Limit: ${thr}`);
      } else {
        const unit = ` ${details.unit}`;
        items.push(`Observed: ${formatNumber(details.observed)}${unit}`);
        items.push(`Limit: ${formatNumber(details.threshold)}${unit}`);
        if (typeof details.margin === "number" && Number.isFinite(details.margin)) {
          if (details.margin >= 0) {
            items.push(`Margin: ${formatNumber(details.margin)}${unit}`);
          } else {
            items.push(`Over limit: ${formatNumber(Math.abs(details.margin))}${unit}`);
          }
        }
      }
    }
    if (typeof details.time === "number" && Number.isFinite(details.time)) {
      items.push(`Time: ${details.time.toFixed(2)} s`);
    }
    return items;
  }

  function stepCopy(step) {
    const id = step && typeof step.id === "string" ? step.id : "";
    const match = STEP_FALLBACK_SUFFIXES.find(([suffix]) => id.endsWith(suffix));
    const fallback = match ? [match[1], match[2]] : [id || "Check", ""];
    const title =
      typeof step.title === "string" && step.title.trim() ? step.title.trim() : fallback[0];
    const description =
      typeof step.description === "string" && step.description.trim()
        ? step.description.trim()
        : fallback[1];
    return { title, description };
  }

  function pickPathMapFile(result, files) {
    if (!Array.isArray(files) || files.length === 0) {
      return null;
    }
    const inputs = Array.isArray(result && result.inputs) ? result.inputs : [];
    const outputInputs = inputs.filter(
      (item) => item && typeof item === "object" && item.role === "evaluator-output"
    );
    const wantedHashes = new Set(
      outputInputs.map((item) => item.sha256).filter((sha) => typeof sha === "string" && sha)
    );
    const wantedUris = new Set(
      outputInputs.map((item) => item.uri).filter((uri) => typeof uri === "string" && uri)
    );
    const isSvg = (file) =>
      file &&
      typeof file === "object" &&
      (file.mediaType === "image/svg+xml" ||
        (typeof file.path === "string" && file.path.toLowerCase().endsWith(".svg")));

    const byHash = files.find((file) => isSvg(file) && wantedHashes.has(file.sha256));
    if (byHash) {
      return byHash;
    }
    const byUri = files.find(
      (file) =>
        isSvg(file) &&
        typeof file.path === "string" &&
        Array.from(wantedUris).some(
          (uri) => file.path === uri || file.path.endsWith(`/${uri}`)
        )
    );
    if (byUri) {
      return byUri;
    }
    if (inputs.length === 0) {
      return files.find((file) => isSvg(file)) || null;
    }
    return null;
  }

  function renderError(title, detail) {
    appEl.replaceChildren();
    const card = el("section", "error-card");
    card.appendChild(el("h2", "error-title", title));
    card.appendChild(el("p", "error-body", detail));
    appEl.appendChild(card);
    reportHeight();
  }

  async function renderInit(msg) {
    const result = msg.result;
    if (
      !result ||
      typeof result !== "object" ||
      !result.scenario ||
      !Array.isArray(result.scenario.steps)
    ) {
      const detail = "Result document is missing scenario steps.";
      renderError("Unable to render scenario report", detail);
      post({ type: "error", id: msg.id, message: detail });
      return;
    }

    const scenario = result.scenario;
    const steps = scenario.steps;
    const trialId =
      (typeof scenario.trial_id === "string" && scenario.trial_id) ||
      (msg.run && typeof msg.run.trialId === "string" && msg.run.trialId) ||
      "";
    const evaluator = result.evaluator && typeof result.evaluator === "object" ? result.evaluator : {};
    const descriptor = result.descriptor && typeof result.descriptor === "object" ? result.descriptor : {};
    const findings = Array.isArray(descriptor.findings) ? descriptor.findings : [];

    const metCount = steps.filter((step) => step && step.verdict === "PASS").length;
    const missedSteps = steps.filter((step) => step && step.verdict === "FAIL");
    const missedCount = missedSteps.length;
    const otherCount = steps.length - metCount - missedCount;

    const missedIndexByStep = new Map();
    missedSteps.forEach((step, idx) => {
      missedIndexByStep.set(step, idx + 1);
    });

    const outcome = overallOutcome(steps);

    const fragment = document.createDocumentFragment();

    // 1. Lead summary card
    const lead = el("section", `lead-card ${outcome.cls}`);
    const leadMain = el("div", "lead-main");
    const headlineRow = el("div", "lead-headline-row");
    headlineRow.appendChild(el("span", `verdict-pill ${outcome.cls}`, outcome.label));
    headlineRow.appendChild(el("h1", "lead-title", outcome.title));
    leadMain.appendChild(headlineRow);

    let subText = "";
    if (missedCount > 0) {
      const names = missedSteps
        .map((step) => `${missedIndexByStep.get(step)}. ${stepCopy(step).title}`)
        .join("; ");
      subText = `Missed: ${names}.`;
    } else if (otherCount > 0) {
      subText = `${metCount} of ${steps.length} checks met; ${otherCount} not verified.`;
    } else {
      subText = `Every scenario check passed (${metCount} of ${steps.length}).`;
    }
    leadMain.appendChild(el("p", "lead-summary", subText));
    lead.appendChild(leadMain);

    const leadMeta = el("div", "lead-meta");
    const tallyParts = [`${metCount} met`, `${missedCount} missed`];
    if (otherCount > 0) {
      tallyParts.push(`${otherCount} unverified`);
    }
    leadMeta.appendChild(el("span", "tally-pill", tallyParts.join(" · ")));
    if (trialId) {
      leadMeta.appendChild(el("span", "trial-code", trialId));
    }
    lead.appendChild(leadMeta);
    fragment.appendChild(lead);

    // 2. Findings if recorded
    if (findings.length > 0) {
      const findingsWrap = el("section", "findings-list");
      findingsWrap.setAttribute("aria-label", "Scenario findings");
      for (const finding of findings) {
        if (!finding || typeof finding !== "object") {
          continue;
        }
        const card = el("div", "finding-card");
        if (typeof finding.severity === "string" && finding.severity) {
          card.appendChild(el("span", "finding-severity", `${finding.severity}:`));
        }
        card.appendChild(document.createTextNode(String(finding.text || "")));
        findingsWrap.appendChild(card);
      }
      fragment.appendChild(findingsWrap);
    }

    // 3. Map placeholder (populated after reading path-map.svg)
    const mapSlot = el("div");
    fragment.appendChild(mapSlot);

    // 4. Scenario checks
    fragment.appendChild(el("h2", "section-heading", "Checks"));
    const grid = el("section", "checks-grid");
    grid.setAttribute("aria-label", "Scenario checks");
    for (const step of steps) {
      if (!step || typeof step !== "object") {
        continue;
      }
      const v = verdictInfo(step.verdict);
      const card = el("article", `check-card ${v.cls}`);

      const header = el("div", "check-header");
      const titleGroup = el("div", "check-title-group");
      const markerNum = missedIndexByStep.get(step);
      if (markerNum !== undefined) {
        const badge = el("span", "marker-badge", String(markerNum));
        badge.setAttribute("aria-label", `Missed marker ${markerNum} on path map`);
        titleGroup.appendChild(badge);
      }
      const { title, description } = stepCopy(step);
      titleGroup.appendChild(el("h3", "check-title", title));
      header.appendChild(titleGroup);
      header.appendChild(el("span", `verdict-pill ${v.cls}`, v.label));
      card.appendChild(header);

      if (description) {
        card.appendChild(el("p", "check-description", description));
      }
      if (typeof step.summary === "string" && step.summary.trim()) {
        card.appendChild(el("p", "check-summary", step.summary.trim()));
      }

      const metricItems = buildMetricItems(step);
      if (metricItems.length > 0) {
        const metrics = el("div", "check-metrics");
        for (const item of metricItems) {
          metrics.appendChild(el("span", "", item));
        }
        card.appendChild(metrics);
      }

      grid.appendChild(card);
    }
    fragment.appendChild(grid);

    // 5. Footer
    const footer = el("footer", "view-footer");
    const verText =
      typeof evaluator.version === "string" && evaluator.version
        ? `Scenario evaluator v${evaluator.version}`
        : "Scenario evaluator";
    footer.appendChild(el("span", "", verText));

    const docsLink = el("a", "footer-link", "Scenario documentation");
    docsLink.href = DOCS_URL;
    docsLink.target = "_blank";
    docsLink.rel = "noopener noreferrer";
    docsLink.addEventListener("click", (event) => {
      event.preventDefault();
      post({ type: "open", url: DOCS_URL });
    });
    footer.appendChild(docsLink);
    fragment.appendChild(footer);

    appEl.replaceChildren(fragment);

    // Load path-map.svg if an evaluator-output SVG file exists
    const svgFile = pickPathMapFile(result, msg.files);
    if (svgFile && typeof svgFile.path === "string") {
      const response = await requestFile(svgFile.path);
      if (response.ok) {
        const parsed = parseSafeSvg(response.text);
        if (parsed) {
          const fig = el("figure", "map-figure");
          const canvas = el("div", "map-canvas");
          canvas.appendChild(parsed.svg);
          fig.appendChild(canvas);
          const captionText =
            (typeof svgFile.description === "string" && svgFile.description.trim()) ||
            parsed.description ||
            (typeof svgFile.title === "string" && svgFile.title.trim()) ||
            parsed.title;
          if (captionText) {
            fig.appendChild(el("figcaption", "map-caption", captionText));
          }
          mapSlot.replaceWith(fig);
        } else {
          mapSlot.replaceWith(
            el("p", "map-notice", "Path map image could not be parsed safely.")
          );
        }
      } else {
        mapSlot.replaceWith(
          el("p", "map-notice", response.error || "Path map image could not be loaded.")
        );
      }
    } else {
      mapSlot.remove();
    }

    const height = measureHeight();
    lastHeight = height;
    post({ type: "rendered", id: msg.id, height });
    window.requestAnimationFrame(() => reportHeight());
  }

  window.addEventListener("message", (event) => {
    if (event.source !== window.parent) {
      return;
    }
    const msg = event.data;
    if (!msg || typeof msg !== "object") {
      return;
    }
    if (msg.protocol !== PROTOCOL) {
      return;
    }
    if (msg.type === "init") {
      applyTheme(msg.theme);
      renderInit(msg).catch((err) => {
        const detail = err && err.message ? err.message : "Unexpected error rendering view.";
        renderError("Unable to render scenario report", detail);
        post({ type: "error", id: msg.id, message: detail });
      });
    } else if (msg.type === "theme") {
      applyTheme(msg.theme);
      reportHeight();
    } else if (msg.type === "file") {
      handleFileResponse(msg);
    } else if (msg.type === "page") {
      if (typeof msg.mode === "string") {
        applyPage(msg.mode);
      }
      reportHeight();
    }
  });

  post({ type: "ready" });
})();
