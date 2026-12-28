// WikiLean rendered-article interactivity.
// window.__WL_ANNOTATIONS__ is injected by render.py before this script runs.

(function () {
  "use strict";

  const annotations = window.__WL_ANNOTATIONS__ || [];
  const tooltip = document.getElementById("wl-tooltip");

  // ---- Toggle buttons ----
  document.querySelectorAll(".wl-toggles button").forEach((btn) => {
    // aria-pressed mirrors .active so the toggle state is announced (fix #11b).
    // Initialized here too, so static pages without server-set attributes get it.
    btn.setAttribute("aria-pressed", btn.classList.contains("active") ? "true" : "false");
    btn.addEventListener("click", () => {
      const mode = btn.dataset.mode;
      document.querySelectorAll(".wl-toggles button").forEach((b) => {
        b.classList.remove("active");
        b.setAttribute("aria-pressed", "false");
      });
      btn.classList.add("active");
      btn.setAttribute("aria-pressed", "true");
      document.body.classList.remove(
        "show-all",
        "show-formalized",
        "show-not_formalized",
        "show-dim"
      );
      document.body.classList.add("show-" + mode);
    });
  });

  // ---- Jumps within the page ----
  // A section, a footnote or the next stop of the Tab key comes into view below the sticky header, whose
  // height depends on how its rows wrap (engine/page.ts gives the text's parts that much room above them).
  const header = document.querySelector(".wl-header");
  function clearHeader() {
    document.documentElement.style.setProperty("--below-header", Math.ceil(header.getBoundingClientRect().height) + 12 + "px");
  }
  if (header) {
    clearHeader();
    if (typeof ResizeObserver === "function") new ResizeObserver(clearHeader).observe(header);
    else window.addEventListener("resize", clearHeader);
  }

  // ---- Hover tooltips ----
  // The tooltip pins in place once shown and accepts pointer events, so the
  // user can move into it to click the Mathlib link. A short hide-delay timer
  // covers the gap between the anno and the tooltip.

  const HIDE_DELAY_MS = 220;
  let hideTimer = null;

  // The annotations currently shown in the tooltip (set by setTooltipContent)
  // so the flag micro-form can find the tapped annotation by its data-i index.
  let currentAnnos = [];
  // While the report form is open, mouseleave must not dismiss the tooltip
  // mid-typing; Escape / tap-outside / Cancel still close it.
  let flagFormOpen = false;

  function renderOneAnno(a, i) {
    const parts = [];
    if (a.label) {
      parts.push('<div class="tt-label">' + escapeHtml(a.label) + '</div>');
    }
    const chips = [];
    if (a.kind) chips.push(a.kind);
    chips.push(a.status.replace("_", " "));
    if (a.match_kind) chips.push(a.match_kind);
    parts.push(
      '<div class="tt-status ' + escapeHtml(a.status) + '">' + chips.map(escapeHtml).join(" · ") + '</div>'
    );
    if (Array.isArray(a.formal_links)) {
      a.formal_links.forEach(function (link) {
        let url;
        try { const u = new URL(link.url); if (/^https?:$/.test(u.protocol) && !u.username && !u.password) url = u.href; } catch (_) {}
        const label = escapeHtml(link.label || link.target);
        parts.push('<div class="tt-row">Formal result: ' + (url
          ? '<a href="' + escapeHtml(url).replace(/"/g, '&quot;') + '" target="_blank" rel="noopener">' + label + ' ↗</a>'
          : '<code>' + label + '</code>') + '</div>');
      });
    }
    if (!Array.isArray(a.formal_links) && a.decl) {
      parts.push('<div class="tt-row">Mathlib: <code>' + escapeHtml(a.decl) + "</code></div>");
    }
    if (!Array.isArray(a.formal_links) && a.mathlib_url) {
      parts.push(
        '<div class="tt-row"><a href="' +
          escapeHtml(a.mathlib_url) +
          '" target="_blank" rel="noopener">view in Mathlib docs ↗</a></div>'
      );
    }
    if (a.note) {
      parts.push('<div class="tt-row">' + escapeHtml(a.note) + "</div>");
    }
    if (a.proof_note) {
      parts.push(
        '<div class="tt-row tt-proof">⚠ Mathlib proof differs: ' +
          escapeHtml(a.proof_note) +
          '</div>'
      );
    }
    // Provenance — signal whether this annotation is AI-generated or a person
    // has actually reviewed it. Drives reader trust and invites contribution.
    const prov = a.provenance === "human" ? "human" : "ai";
    const provLabel = prov === "human"
      ? "✓ Human-curated"
      : "⚙ AI-generated · not yet reviewed";
    parts.push('<div class="tt-prov tt-prov-' + prov + '">' + provLabel + '</div>');
    // Footer affordance: anyone (no login) can report a problem with this
    // annotation. Tapping it swaps the tooltip content for the flag form.
    parts.push(
      '<div class="tt-flag-row"><a href="#" class="tt-flag-link" data-i="' + i + '">⚑ Report a problem</a></div>'
    );
    return parts.join("");
  }

  function setTooltipContent(annos) {
    // annos is an array — possibly more than one when several defs/props
    // share a block (e.g. all stated in one paragraph).
    currentAnnos = annos;
    flagFormOpen = false;
    tooltip.innerHTML = annos
      .map(renderOneAnno)
      .join('<div class="tt-divider"></div>');
  }

  // ---- "Report a problem" micro-form (anonymous flags) ----
  // POSTs to /api/flag/:slug — no auth required; the server rate-limits by IP
  // and caps open flags per target. annotation_id is included only when the
  // client payload carries an id (older cached pages may not ship ids yet).

  const FLAG_REASONS = [
    ["wrong_decl", "wrong Mathlib decl"],
    ["wrong_status", "wrong status"],
    ["irrelevant", "not relevant"],
    ["other", "other"],
  ];

  // The article slug is the (already URL-encoded) path: pages serve at /:slug.
  // Legacy static-site URLs end in ".html" — strip the suffix so the flag POST
  // hits /api/flag/:slug instead of 404ing with a misleading error (fix #1).
  const flagSlug = location.pathname.replace(/^\//, "").replace(/\.html$/, "");

  function openFlagForm(i) {
    const a = currentAnnos[i];
    if (!a) return;
    // The content is replaced wholesale, so focus on the link that opened the form would
    // fall to <body>; from the keyboard it moves to the form's first reason instead.
    const hadFocus = tooltip.contains(document.activeElement);
    flagFormOpen = true;
    // The press on the link has taken the focus from the highlight, and Safari gives it to nobody: after a
    // finger's tap the tooltip is about to close.
    cancelHide();
    tooltip.innerHTML =
      '<div class="tt-flag-form" data-i="' + i + '">' +
      '<div class="tt-label">Report a problem</div>' +
      '<div class="tt-chips">' +
      FLAG_REASONS.map(function (r) {
        return '<button type="button" class="tt-chip" data-reason="' + r[0] + '">' + escapeHtml(r[1]) + "</button>";
      }).join("") +
      "</div>" +
      '<input type="text" class="tt-flag-comment" maxlength="500" placeholder="optional details">' +
      '<div class="tt-flag-actions">' +
      '<button type="button" class="tt-flag-submit" disabled>Submit</button>' +
      '<button type="button" class="tt-flag-cancel">Cancel</button>' +
      "</div>" +
      '<div class="tt-flag-msg"></div>' +
      "</div>";
    if (activeEl) positionTooltip(activeEl);
    if (hadFocus) {
      const first = tooltip.querySelector(".tt-chip");
      if (first) first.focus();
    }
  }

  function closeFlagForm() {
    const hadFocus = tooltip.contains(document.activeElement);
    const form = tooltip.querySelector(".tt-flag-form");
    flagFormOpen = false;
    if (currentAnnos.length) {
      setTooltipContent(currentAnnos);
      if (activeEl) positionTooltip(activeEl);
      // Cancel from the keyboard: back to the report link the form was opened from.
      if (hadFocus && form) {
        const link = tooltip.querySelector('.tt-flag-link[data-i="' + form.dataset.i + '"]');
        if (link) link.focus();
      }
    } else {
      hideTooltip();
    }
  }

  function submitFlag(form) {
    const chip = form.querySelector(".tt-chip.selected");
    if (!chip) return;
    const a = currentAnnos[parseInt(form.dataset.i, 10)];
    const payload = { reason: chip.dataset.reason };
    const comment = form.querySelector(".tt-flag-comment").value.trim();
    if (comment) payload.comment = comment;
    // ids are 12-hex server-minted; only send one if this payload has it.
    if (a && typeof a.id === "string" && a.id) payload.annotation_id = a.id;
    // Read before the button is disabled, which can move focus off it.
    const hadFocus = tooltip.contains(document.activeElement);
    const btn = form.querySelector(".tt-flag-submit");
    btn.disabled = true;
    btn.textContent = "sending…";
    fetch("/api/flag/" + flagSlug, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
      .then(function (r) {
        if (!r.ok) throw new Error("status " + r.status);
        return r.json();
      })
      .then(function () {
        flagFormOpen = false;
        tooltip.innerHTML = '<div class="tt-flag-thanks">✓ thanks — a moderator will review</div>';
        if (activeEl) positionTooltip(activeEl);
        // Nothing focusable is left, so a keyboard user's focus stays on the tooltip
        // itself, where Escape and Tab still close it and hand focus back.
        if (hadFocus) {
          tooltip.setAttribute("tabindex", "-1");
          tooltip.focus();
        }
      })
      .catch(function () {
        btn.disabled = false;
        btn.textContent = "Submit";
        form.querySelector(".tt-flag-msg").textContent = "could not send — please try again in a minute";
      });
  }

  // One delegated listener handles the flag link, reason chips, cancel, and
  // submit — the tooltip's content is replaced wholesale on each state change.
  tooltip.addEventListener("click", function (e) {
    const link = e.target.closest(".tt-flag-link");
    if (link) {
      e.preventDefault();
      e.stopPropagation();
      openFlagForm(parseInt(link.dataset.i, 10));
      return;
    }
    const chip = e.target.closest(".tt-chip");
    if (chip) {
      const form = chip.closest(".tt-flag-form");
      form.querySelectorAll(".tt-chip").forEach(function (c) {
        c.classList.toggle("selected", c === chip);
      });
      form.querySelector(".tt-flag-submit").disabled = false;
      return;
    }
    if (e.target.closest(".tt-flag-cancel")) {
      // Cancel replaces the content, so by the time this click reached the document's
      // click-outside handler its target was no longer in the tooltip, and that handler
      // closed the whole tooltip instead of going back to the annotation.
      e.stopPropagation();
      closeFlagForm();
      return;
    }
    const submit = e.target.closest(".tt-flag-submit");
    if (submit && !submit.disabled) {
      submitFlag(submit.closest(".tt-flag-form"));
    }
  });

  function positionTooltip(annoEl) {
    // Render off-screen first so we can measure dimensions without flashing at
    // (0,0) before the real placement is computed.
    tooltip.hidden = false;
    tooltip.style.visibility = "hidden";
    tooltip.style.left = "-9999px";
    tooltip.style.top = "0px";
    // One taller than the window scrolls (engine/page.ts): each begins at its top.
    tooltip.scrollTop = 0;

    const r = annoEl.getBoundingClientRect();
    const tw = tooltip.offsetWidth;
    const th = tooltip.offsetHeight;
    const m = 8;
    const vw = window.innerWidth;
    const vh = window.innerHeight;

    // Place the tooltip in the empty MARGIN beside the article body — not just
    // to the right of the annotation text, which would land inside the article
    // column on top of Wikipedia infoboxes / floated thumbnails.
    const articleBody = document.querySelector(".wl-article-body");
    const articleRect = articleBody ? articleBody.getBoundingClientRect() : null;

    let left, top, placement;
    if (articleRect && articleRect.right + m + tw <= vw - m) {
      left = articleRect.right + m;
      top = r.top;
      placement = "right";
    } else if (articleRect && articleRect.left - tw - m >= m) {
      left = articleRect.left - tw - m;
      top = r.top;
      placement = "left";
    } else {
      // Viewport too narrow for either side margin: place below the annotation,
      // or above if there isn't room below.
      left = Math.max(m, Math.min(r.left, vw - tw - m));
      top = r.bottom + m;
      placement = "below";
      if (top + th > vh - m) {
        top = Math.max(m, r.top - th - m);
        placement = "above";
      }
    }

    // Clamp to viewport.
    top = Math.max(m, Math.min(top, vh - th - m));
    if (left + tw > vw - m) left = vw - tw - m;
    if (left < m) left = m;

    tooltip.style.left = left + "px";
    tooltip.style.top = top + "px";
    tooltip.dataset.placement = placement;
    tooltip.style.visibility = "visible";
  }

  let activeEl = null;
  // Keyboard pinning (fix #4): Enter/Space on a focused .anno pins the tooltip
  // open as a dialog and moves focus into it; while pinned, the blur/mouseleave
  // hide path is suppressed (mirrors the flagFormOpen guard). Escape returns
  // focus to where it was pinned from (pinReturn) and closes. A wrap that holds
  // links pins on Alt+ArrowDown instead (the review of the UX audit's part 2, P1).
  let pinnedEl = null;
  // Where focus goes back to when a pinned tooltip closes: the element that had it
  // when the tooltip was pinned. That is the .anno itself where the wrap is a button,
  // and the article link inside it where the wrap holds links (the wrap is then not
  // focusable, and focus sent to it would fall to <body>).
  let pinReturn = null;
  // True while focus is being handed back to pinReturn: the wrap's focusin must not
  // reopen the tooltip that Escape just closed.
  let refocusing = false;
  // The keyboard has just come to a highlight, and the browser moves the page for it. Safari tells of
  // the focus first and moves the page afterwards (Chrome the other way round): the tooltip, placed by
  // then, goes along, or it would lie over the words. (An open report form stays where it is.) And a
  // mouse pointer that rests on the text says nothing in that moment: what the page brings under it, or
  // takes away, would close the tooltip or open another's. The moment ends as soon as the focus goes on,
  // be it to nobody or into the tooltip: from then on the mouse counts again.
  let focusedAt = -Infinity;
  const justFocused = () => performance.now() - focusedAt < 300 && !!activeEl && activeEl.contains(document.activeElement);
  window.addEventListener("scroll", () => {
    if (justFocused() && !flagFormOpen) positionTooltip(activeEl);
  }, { passive: true });
  // A window or a tab that comes back gives its highlight the focus once more, right after this event. Nobody
  // has come to it, and no page moves. (Where the Tab key comes from Safari's address bar, the highlight has the
  // focus before the window: that counts.)
  let comesBack = false;
  window.addEventListener("focus", () => { comesBack = true; setTimeout(() => { comesBack = false; }); });
  // Where the browser knows a mouse's place too (a tablet with a mouse or a trackpad), it tells the highlights
  // of it again right after a finger's tap: that the mouse is not on this one, or that it is on another. The
  // tooltip just opened would close, or another's take its place. So after a tap nothing counts that is told
  // of a mouse, until it moves (in Chrome only a real move sends pointermove; Safari sends one for a mouse at
  // rest too, once the page has moved), its wheel turns, or a finger, a button or a key is pressed.
  let finger = false, tapped = false;
  for (const act of ["pointermove", "wheel", "pointerdown", "keydown"]) {
    window.addEventListener(act, () => { tapped = false; }, { capture: true, passive: true });
  }
  window.addEventListener("pointerdown", (e) => { finger = e.pointerType === "touch"; }, true);
  window.addEventListener("click", () => { tapped = finger && noHover; }, true);
  // True only while the browser deals with a mouse that is pressed in the tooltip: that takes the focus from the
  // highlight. (":active" would not do: it stays where the tooltip has closed, and opened again, before the button
  // is let go.)
  let pressed = false;
  tooltip.addEventListener("mousedown", () => { pressed = !finger; setTimeout(() => { pressed = false; }); });
  const mouseRests = () => tapped || justFocused();

  function returnFocus(el) {
    if (!el) return;
    refocusing = true;
    try { el.focus(); } finally { refocusing = false; }
  }

  function pinTooltip(annoEl, annos) {
    const from = document.activeElement;
    showTooltip(annoEl, annos);
    if (tooltip.hidden) return; // flagFormOpen guard in showTooltip won
    pinnedEl = annoEl;
    pinReturn = from && annoEl.contains(from) ? from : annoEl;
    tooltip.setAttribute("role", "dialog");
    tooltip.setAttribute("aria-label", "Annotation details");
    const target = tooltip.querySelector("a, button, input, select, textarea, [tabindex]");
    if (target) {
      target.focus();
    } else {
      tooltip.setAttribute("tabindex", "-1");
      tooltip.focus();
    }
  }

  // The keyboard way in, shown only when keyboard focus opened the tooltip from a link
  // inside a wrap: there Enter belongs to the link, and the tooltip sits at the end of
  // <body>, so Tab never reaches it.
  const KEY_HINT = "Alt+↓ (⌥↓ on a Mac) moves focus here; Esc closes.";

  function showTooltip(annoEl, annos, keyHint) {
    // A half-typed report shouldn't be lost because the cursor grazed another
    // annotation (or re-entered this one); Escape / Cancel / tap-outside
    // still dismiss the form.
    if (flagFormOpen) {
      clearTimeout(hideTimer);
      return;
    }
    clearTimeout(hideTimer);
    setTooltipContent(annos);
    if (keyHint) {
      // Added before positionTooltip measures the box. Styled here, not in style.css,
      // to match .tt-prov-ai without a stylesheet version bump.
      const hint = document.createElement("div");
      hint.className = "tt-row tt-keys";
      hint.style.fontSize = "11px";
      hint.style.color = "#aaa294";
      hint.textContent = KEY_HINT;
      tooltip.appendChild(hint);
    }
    positionTooltip(annoEl);
    activeEl = annoEl;
  }

  function hideTooltip() {
    clearTimeout(hideTimer);
    tooltip.hidden = true;
    tooltip.removeAttribute("role");
    tooltip.removeAttribute("aria-label");
    activeEl = null;
    pinnedEl = null;
    pinReturn = null;
    flagFormOpen = false;
  }

  function scheduleHide(atOnce) {
    // Don't dismiss while someone is filling in the report form (mouseleave
    // fires constantly while typing), or while the tooltip is keyboard-pinned
    // with focus inside it (fix #4); explicit close paths still work.
    if (flagFormOpen || pinnedEl) return;
    clearTimeout(hideTimer);
    if (atOnce) hideTooltip();
    else hideTimer = setTimeout(hideTooltip, HIDE_DELAY_MS);
  }

  function cancelHide() {
    clearTimeout(hideTimer);
  }

  function escapeHtml(s) {
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // One off-article container for the annotations' descriptions. A description target
  // may be display:none — accname resolves it either way — and keeping it out of the
  // article means the sentence is never read as part of the prose.
  let descBox = null;
  let descN = 0;
  function describe(sentence) {
    if (!descBox) {
      descBox = document.createElement("div");
      descBox.id = "wl-anno-desc";
      descBox.hidden = true;
      document.body.appendChild(descBox);
    }
    const span = document.createElement("span");
    span.id = "wl-anno-d-" + ++descN;
    span.textContent = sentence;
    descBox.appendChild(span);
    return span.id;
  }

  // Touch / no-hover devices can't trigger mouseenter, so a tap must reveal the
  // tooltip (and not just follow the wrapped Wikipedia link). On hover-capable
  // devices we leave clicks alone so inner links still navigate normally.
  const noHover = window.matchMedia("(hover: none), (pointer: coarse)").matches;

  document.querySelectorAll(".anno").forEach((el) => {
    // data-anno-indices is comma-separated (1 or more indices when several
    // annotations share the same anchor range).
    const raw = el.dataset.annoIndices || el.dataset.annoIndex || "";
    const idxs = raw
      .split(",")
      .map((s) => parseInt(s, 10))
      .filter((n) => !isNaN(n));
    const annos = idxs.map((i) => annotations[i]).filter(Boolean);
    if (!annos.length) return;

    // The annotation's status sentence, as a DESCRIPTION rather than a label: an
    // aria-label that restates the wrapped words and then adds the status is an
    // accessible name a speech-input user cannot say and, where the wrap covers a
    // formula, one that leaves out text the element shows (WCAG 2.5.3, axe
    // label-content-name-mismatch). The name is now the wrapped words themselves and
    // the sentence rides aria-describedby, in a container outside the article so a
    // screen reader reading the prose never meets it twice (the UX audit of
    // 2026-12-02, B11).
    const a0 = annos[0];
    let sentence = a0.status.replace("_", " ");
    if (a0.decl) sentence += ", Mathlib " + a0.decl;
    if (annos.length > 1) sentence += " (+" + (annos.length - 1) + " more)";
    el.setAttribute("aria-describedby", describe(sentence));

    // One control, not two. A wrap that covers Wikipedia prose usually covers the
    // article's own links, and a role="button" holding focusable links is two widgets
    // in one place: axe nested-interactive, 44 nodes on /Abelian_group, and a keyboard
    // user who cannot tell which of them Enter will act on (the UX audit of
    // 2026-12-02, B12). So the wrap becomes a button ONLY where it holds nothing
    // focusable. Where it does, the links stay the controls they are, the tooltip
    // opens when focus enters the wrap from any of them, and the status still reaches
    // a screen reader through the description above.
    const inner = el.querySelector("a[href], button, input, select, textarea, [tabindex]");
    if (!inner) {
      el.setAttribute("tabindex", "0");
      el.setAttribute("role", "button");
      // Enter/Space pins the tooltip open and moves focus into it (fix #4).
      el.addEventListener("keydown", (e) => {
        if (e.key !== "Enter" && e.key !== " ") return;
        e.preventDefault();
        e.stopPropagation();
        pinTooltip(el, annos);
      });
    } else {
      // Where the wrap holds links, Enter and Space stay the link's, and Alt+ArrowDown
      // pins the tooltip and moves focus into it instead, so its controls (the Mathlib
      // docs link, the report form) are reachable from the keyboard. The tooltip names
      // the key when keyboard focus opens it (KEY_HINT).
      el.addEventListener("keydown", (e) => {
        if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
        if (e.key !== "ArrowDown" && e.key !== "Down") return;
        e.preventDefault();
        e.stopPropagation();
        pinTooltip(el, annos);
      });
    }

    el.addEventListener("mouseenter", () => { if (!mouseRests()) showTooltip(el, annos); });
    el.addEventListener("mouseleave", () => { if (!mouseRests()) scheduleHide(); });
    // focusin, not focus: it bubbles, so a link inside the wrap opens the tooltip too.
    // The key hint shows only for keyboard focus (:focus-visible), not for a click or tap.
    el.addEventListener("focusin", (e) => {
      if (refocusing) return;
      let keyboard = false;
      try { keyboard = !!inner && e.target.matches(":focus-visible"); } catch (_) {}
      showTooltip(el, annos, keyboard);
      // (A press, see wasOpen below, gives the focus too, but no page moves for it.)
      if (wasOpen === null && !comesBack) focusedAt = performance.now();
    });
    // The next stop of the Tab key closes the tooltip at once. The delay is for a mouse on its way into it; and of
    // one that rests there Safari tells only when the page has moved, which held it open though the focus had gone.
    // A mouse that is pressed in the tooltip closes nothing: in Safari the focus goes to nobody then, and the click
    // comes only when the press ends. After a slow one the tooltip was gone, and the click with it.
    el.addEventListener("focusout", (e) => {
      const to = e.relatedTarget;
      if (!to && pressed) return;
      scheduleHide(to && !el.contains(to) && !tooltip.contains(to));
    });
    // A tap sends mouseenter (and focusin) ahead of its click, and those open the tooltip already: whether
    // the tap closes it goes by what was open when the finger came down. A click without a finger (a screen
    // reader's, the Enter key's on a link inside) goes by what is open now.
    const isOpen = () => activeEl === el && !tooltip.hidden;
    let wasOpen = null;
    el.addEventListener("pointerdown", () => { wasOpen = isOpen(); });
    el.addEventListener("pointercancel", () => { wasOpen = null; });
    el.addEventListener("click", (e) => {
      const close = wasOpen === null ? isOpen() : wasOpen;
      wasOpen = null;
      if (!noHover) return; // hover devices: let the wrapped link navigate
      e.preventDefault();
      e.stopPropagation();
      if (close) hideTooltip();
      else showTooltip(el, annos);
    });
  });

  // Keep the tooltip visible while the cursor is over it (so the link is clickable).
  tooltip.addEventListener("mouseenter", cancelHide);
  tooltip.addEventListener("mouseleave", () => { if (!mouseRests()) scheduleHide(); });
  // The same for focus: focus arriving in the tooltip keeps it open.
  tooltip.addEventListener("focusin", cancelHide);

  // Escape closes (returning focus to where the tooltip was pinned from,
  // fix #4); clicking/tapping outside dismisses an open tooltip.
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    const ret = pinReturn;
    hideTooltip();
    returnFocus(ret);
  });
  // The tooltip is the last thing in <body>, so Tab past its last control (or
  // Shift+Tab before its first) would leave the article for the end of the page.
  // Instead it closes and focus goes back to where it was pinned from. In the report
  // form Tab cycles inside the form, since closing it would lose what was typed.
  tooltip.addEventListener("keydown", (e) => {
    if (e.key !== "Tab" || !pinnedEl) return;
    const stops = tooltip.querySelectorAll("a[href], button:not([disabled]), input, select, textarea, [tabindex]:not([tabindex='-1'])");
    const edge = e.shiftKey ? stops[0] : stops[stops.length - 1];
    if (stops.length && document.activeElement !== edge) return;
    e.preventDefault();
    if (flagFormOpen && stops.length) {
      (e.shiftKey ? stops[stops.length - 1] : stops[0]).focus();
      return;
    }
    const ret = pinReturn;
    hideTooltip();
    returnFocus(ret);
  });
  // Tabbing focus out of a pinned tooltip closes it (fix #4). relatedTarget is
  // null on clicks into non-focusable content — leave those to the click path.
  tooltip.addEventListener("focusout", (e) => {
    if (!pinnedEl || flagFormOpen) return;
    const to = e.relatedTarget;
    if (!to || tooltip.contains(to) || to === pinnedEl) return;
    hideTooltip();
  });
  // Click-outside dismissal on every device — previously gated to touch, which
  // left desktop users with no pointer path to close a pinned tooltip or an
  // open flag form (fix #11d). Clicks inside the tooltip (incl. while typing a
  // report) never dismiss.
  document.addEventListener("click", (e) => {
    if (!activeEl && !flagFormOpen) return;
    if (activeEl && activeEl.contains(e.target)) return;
    if (tooltip.contains(e.target)) return;
    hideTooltip();
  });
})();
