// Articles-plane pages (docs/ARTICLES.md, "UI"): a small enhancement over
// server-rendered HTML that already works without it. It wires the theme
// toggle, the status legend and the library chips that filter an article's
// passages, the per-location Confirm / Report controls, and the article list's
// live filter and sortable columns.
//
// XSS: every string from the page or from the API is written with
// textContent or setAttribute; nothing is parsed as HTML.

(function () {
  "use strict";

  // ---- theme toggle (the plane's shell carries no inline handlers) ----
  var toggle = document.getElementById("wl-theme-toggle");
  if (toggle) {
    var root = document.documentElement;
    // aria-pressed says whether dark mode is on. The server ships "false" because the
    // theme is decided here; this sets it from the theme the bootstrap chose.
    var markTheme = function () {
      toggle.setAttribute("aria-pressed", root.dataset.theme === "dark" ? "true" : "false");
    };
    markTheme();
    toggle.addEventListener("click", function () {
      var next = root.dataset.theme === "dark" ? "light" : "dark";
      root.dataset.theme = next;
      markTheme();
      try { localStorage.setItem("wl-theme", next); } catch (e) { /* private mode */ }
    });
  }

  // ---- a formula wider than its passage (a phone) scrolls sideways inside its own box;
  // such a box takes keyboard focus, so a keyboard user can scroll it too ----
  function focusWide() {
    var boxes = document.querySelectorAll(".articles-math-display, .articles-math .m-env");
    for (var i = 0; i < boxes.length; i++) {
      var box = boxes[i];
      if (box.scrollWidth > box.clientWidth) box.setAttribute("tabindex", "0");
      else box.removeAttribute("tabindex");
    }
  }
  focusWide();
  var wideTimer = null;
  function focusWideSoon() {
    clearTimeout(wideTimer);
    wideTimer = setTimeout(focusWide, 150);
  }
  window.addEventListener("load", focusWide);
  window.addEventListener("resize", focusWideSoon);
  // A phone may lay the page out again at its own width after this script ran.
  if (typeof ResizeObserver === "function" && document.body) new ResizeObserver(focusWideSoon).observe(document.body);

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  // ---- the status vocabulary, as the server rendered it ----
  // articles-render.ts writes its own STATUS table on <body data-wl-status>
  // (STATUS_DATA): one definition of every glyph and word, shared by the HTML and by this
  // script, so a row this script rebuilds cannot name a status differently from the row
  // the server sent. A page without the attribute (an old cached one) falls back to the
  // status keys as words: nothing here keeps a second copy of the vocabulary to drift from it.
  var STATUS = (function () {
    try { return JSON.parse((document.body && document.body.getAttribute("data-wl-status")) || "{}") || {}; }
    catch (e) { return {}; }
  })();
  function statusPlural(s) {
    return STATUS[s] && STATUS[s].plural ? String(STATUS[s].plural) : String(s).replace(/_/g, " ");
  }

  // ---- article coverage page ----
  var article = document.getElementById("articles-article");
  if (article) {
    var passages = Array.prototype.slice.call(article.querySelectorAll(".articles-passage"));
    var chips = Array.prototype.slice.call(article.querySelectorAll(".articles-chip[data-filter]"));
    var note = article.querySelector(".articles-filter-text");
    var clear = article.querySelector(".articles-clear");
    // What this page calls its passages: "statements" on a page nothing has checked
    // (articles-render.ts filterNote writes data-noun only there).
    var noteBox = article.querySelector(".articles-filter-note");
    var noun = (noteBox && noteBox.getAttribute("data-noun")) || "passages";

    // Two independent facets: at most one status and at most one library,
    // combined with AND ("Statement only, in Mathlib"). A second chip in the
    // same row replaces the first; pressing a pressed chip clears its facet.
    var active = { status: null, library: null };
    var labels = { status: "", library: "" };
    var chipWords = function (chip) {
      // The chip's own words, without its icon, swatch and count spans.
      return Array.prototype.filter.call(chip.childNodes, function (n) { return n.nodeType === 3; })
        .map(function (n) { return n.textContent; }).join("").trim();
    };
    var applyFilter = function () {
      var shown = 0;
      passages.forEach(function (p) {
        var ok = (!active.status || p.getAttribute("data-status") === active.status) &&
          (!active.library || (" " + (p.getAttribute("data-libraries") || "") + " ").indexOf(" " + active.library + " ") !== -1);
        p.hidden = !ok;
        if (ok) shown += 1;
      });
      chips.forEach(function (c) {
        var f = c.getAttribute("data-filter"), cut = f.indexOf(":");
        c.setAttribute("aria-pressed", active[f.slice(0, cut)] === f.slice(cut + 1) ? "true" : "false");
      });
      var any = active.status || active.library;
      var words = [];
      if (active.status) words.push(labels.status);
      if (active.library) words.push("in " + labels.library);
      if (note) note.textContent = any ? "Showing " + shown + " of " + passages.length + " " + noun + ": " + words.join(", ") + "." : "";
      if (clear) clear.hidden = !any;
    };
    chips.forEach(function (chip) {
      chip.addEventListener("click", function () {
        var filter = chip.getAttribute("data-filter"), cut = filter.indexOf(":");
        var kind = filter.slice(0, cut), value = filter.slice(cut + 1);
        if (kind !== "status" && kind !== "library") return;
        if (active[kind] === value) {
          active[kind] = null;
        } else {
          active[kind] = value;
          labels[kind] = chipWords(chip);
        }
        applyFilter();
      });
    });
    if (clear) clear.addEventListener("click", function () {
      active.status = null;
      active.library = null;
      applyFilter();
    });

    // ---- Confirm / Report ----
    var pageid = Number(article.getAttribute("data-pageid"));
    var campaign = article.getAttribute("data-campaign");
    var MESSAGES = {
      401: "Sign in again to send feedback.",
      403: "This browser session cannot send feedback.",
      409: "These links changed since this page loaded; reload to see the current links.",
      413: "That note is too long.",
      429: "Too many verdicts in a minute; try again shortly.",
      503: "Feedback is not available on this deployment yet."
    };

    var send = function (box, verdict, noteText, done) {
      var buttons = box.querySelectorAll(".articles-fb-btn");
      var msg = box.querySelector(".articles-fb-msg");
      Array.prototype.forEach.call(buttons, function (b) { b.disabled = true; });
      if (msg) msg.textContent = "Saving\u2026";
      var body = { location_key: box.getAttribute("data-location-key"), pageid: pageid, campaign: campaign, verdict: verdict };
      if (noteText) body.note = noteText;
      fetch("/api/articles/feedback", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body)
      }).then(function (res) {
        return res.json().catch(function () { return {}; }).then(function (data) { return { res: res, data: data }; });
      }).then(function (r) {
        Array.prototype.forEach.call(buttons, function (b) { b.disabled = false; });
        if (r.res.ok && r.data && r.data.ok) {
          Array.prototype.forEach.call(buttons, function (b) {
            b.setAttribute("aria-pressed", b.getAttribute("data-verdict") === verdict ? "true" : "false");
          });
          if (msg) msg.textContent = verdict === "confirm" ? "Thanks: you confirmed this link." : "Thanks: your report was recorded.";
          if (done) done();
        } else if (msg) {
          msg.textContent = MESSAGES[r.res.status] || ("Could not save: " + ((r.data && r.data.error) || r.res.status));
        }
      }).catch(function () {
        Array.prototype.forEach.call(buttons, function (b) { b.disabled = false; });
        if (msg) msg.textContent = "Could not reach WikiLean; try again.";
      });
    };

    var openReport = function (box, reportButton) {
      var existing = box.parentNode.querySelector(".articles-fb-form");
      if (existing) { existing.remove(); reportButton.setAttribute("aria-expanded", "false"); return; }
      var form = el("form", "articles-fb-form");
      var id = "articles-note-" + box.getAttribute("data-location-key").slice(0, 12);
      var label = el("label", null, "What is wrong with this link? (optional, at most 500 characters)");
      label.setAttribute("for", id);
      var area = el("textarea");
      area.id = id;
      area.maxLength = 500;
      var actions = el("div", "articles-fb-actions");
      var submit = el("button", "articles-fb-btn", "Send report");
      submit.type = "submit";
      var cancel = el("button", "articles-fb-btn", "Cancel");
      cancel.type = "button";
      actions.appendChild(submit);
      actions.appendChild(cancel);
      form.appendChild(label);
      form.appendChild(area);
      form.appendChild(actions);
      var close = function () { form.remove(); reportButton.setAttribute("aria-expanded", "false"); reportButton.focus(); };
      cancel.addEventListener("click", close);
      form.addEventListener("keydown", function (e) { if (e.key === "Escape") close(); });
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        send(box, "report", area.value.trim(), close);
      });
      box.parentNode.appendChild(form);
      reportButton.setAttribute("aria-expanded", "true");
      area.focus();
    };

    Array.prototype.forEach.call(article.querySelectorAll(".articles-fb"), function (box) {
      Array.prototype.forEach.call(box.querySelectorAll(".articles-fb-btn"), function (button) {
        if (button.getAttribute("data-verdict") === "report") button.setAttribute("aria-expanded", "false");
        button.addEventListener("click", function () {
          if (button.getAttribute("data-verdict") === "confirm") send(box, "confirm", null, null);
          else openReport(box, button);
        });
      });
    });

    // ---- community tags (docs/ARTICLES.md, "Community tags") ----
    // Add a Lean declaration to a passage, change one, or say a link is wrong.
    // Every write goes to /api/articles/tag; the server derives the repository,
    // the revision, the record set and the universe from the store, so the only
    // things sent are what the editor chose. On success the page reloads, so
    // the merged cards and the derived status come from the server, never from
    // a guess made here.
    var TAG_MESSAGES = {
      400: "That tag was not accepted; check the declaration name.",
      401: "Sign in again to edit.",
      403: "This account may not make that edit.",
      404: "This passage is no longer in the published build; reload the page.",
      409: "Somebody edited this first; reload the page to see their version.",
      413: "That note is too long.",
      422: "This article's record set is too old to take community tags.",
      429: "You have reached an editing limit; try again later.",
      503: "Editing is paused; try again later."
    };

    var cc0Box = document.getElementById("articles-cc0");
    var cc0Msg = document.getElementById("articles-cc0-msg");

    // The CC0 checkbox and, where one is configured, the Turnstile token. Both
    // are asked for once — at a person's first edit — and never again.
    // Once a save has gone through, the licence (and the check) are on file: later saves on
    // this page send neither, as they would after a reload.
    var agreed = false;
    var agreement = function () {
      if (!cc0Box || agreed) return {};
      var box = cc0Box.querySelector("#articles-cc0-box");
      var out = {};
      if (box && box.checked) out.cc0 = true;
      var token = cc0Box.querySelector('[name="cf-turnstile-response"]');
      if (token && token.value) out.turnstile_token = token.value;
      return out;
    };
    // The agreement goes where the person is about to save: into the form, just above its
    // buttons (or, for a one-button action like "Restore this link", just above that action),
    // so the first Save, with the box ticked, is the save. The server renders the block once,
    // hidden; this moves that one block, so its checkbox and its widget stay single. Turnstile's
    // widget is an iframe, which a move would reload under the widget's feet: a rendered one is
    // removed first and rendered again in its new place.
    var cc0Home = cc0Box ? cc0Box.parentNode : null;
    var cc0HomeNext = cc0Box ? cc0Box.nextSibling : null;
    // The widget, drawn explicitly (articles-render.ts TURNSTILE_SCRIPT): the id turnstile.render
    // returned for the one drawn now, or null. reset and remove take that id, as Cloudflare's
    // client-side rendering guide documents them, never the container.
    var widgetId = null;
    // The drawn widget was reset after a refusal and its fresh token is not in yet.
    var awaitingFresh = false;
    var dropWidget = function () {
      var widget = cc0Box && cc0Box.querySelector(".articles-turnstile");
      if (!widget) return;
      if (widgetId !== null && window.turnstile) { try { window.turnstile.remove(widgetId); } catch (e) { /* not ours to fix */ } }
      widgetId = null;
      awaitingFresh = false;
      // Whatever the widget left behind, its token field included, goes with it.
      widget.textContent = "";
    };
    // Drawn only where the agreement shows, at most once; compact where a normal one (300 px) would
    // not fit its container.
    var drawWidget = function () {
      var widget = cc0Box && cc0Box.querySelector(".articles-turnstile");
      var ts = window.turnstile;
      if (!widget || !ts || widgetId !== null || cc0Box.hidden) return;
      widget.textContent = "";
      try {
        // By selector, as the guide's examples render: the page has the one container.
        var id = ts.render("#articles-turnstile", { sitekey: widget.getAttribute("data-sitekey"), size: widget.clientWidth < 300 ? "compact" : "normal" });
        widgetId = id === undefined ? null : id;
      } catch (e) { /* not ours to fix */ }
    };
    // The loader arrived after the agreement was shown.
    window.wikileanTurnstileLoad = drawWidget;
    // A refused token is spent: the widget is reset for a fresh one, and the old token's field is
    // emptied, so a Save pressed before the new one arrives sends none and is asked for the check.
    var resetWidget = function () {
      var widget = cc0Box && cc0Box.querySelector(".articles-turnstile");
      if (!widget) return;
      var field = widget.querySelector('[name="cf-turnstile-response"]');
      if (field) field.value = "";
      if (widgetId !== null && window.turnstile) {
        try { window.turnstile.reset(widgetId); awaitingFresh = true; } catch (e) { /* not ours to fix */ }
      } else drawWidget();
    };
    // Only a reset widget holds a Save back. A first Save whose widget has issued no token goes to
    // the server, which refuses it, or takes it where no secret is set (docs/ARTICLES.md).
    var checkPending = function () {
      if (!cc0Box || agreed || cc0Box.hidden || widgetId === null || !awaitingFresh) return false;
      var field = cc0Box.querySelector('.articles-turnstile [name="cf-turnstile-response"]');
      return !field || !field.value;
    };
    // `show` false parks it: the widget is taken down and drawn again only where it is next shown.
    var moveAgreement = function (host, before, show) {
      dropWidget();
      host.insertBefore(cc0Box, before || null);
      if (show) { cc0Box.hidden = false; drawWidget(); }
    };
    var placeAgreement = function (host, before) {
      if (!cc0Box || agreed || !host) return false;
      if (cc0Box.parentNode !== host || cc0Box.nextSibling !== before) {
        moveAgreement(host, before, true);
        if (cc0Msg) cc0Msg.textContent = "";
      }
      cc0Box.hidden = false;
      drawWidget();
      return true;
    };
    // Into a form, above its row of buttons.
    var agreementInForm = function (form) {
      var row = form && form.querySelector(".articles-tag-buttons");
      return row ? placeAgreement(row.parentNode, row) : false;
    };
    // A form that holds it is closing (hidden, or taken off the page): it goes on to another form
    // still open on the page, or back where the server put it, hidden.
    var releaseAgreement = function (form) {
      if (!cc0Box || !form || !form.contains(cc0Box)) return;
      var forms = document.querySelectorAll(".articles-card-form, .articles-tag-form, .articles-bundle-form");
      for (var i = 0; i < forms.length; i++) {
        if (forms[i] !== form && !form.contains(forms[i]) && forms[i].getClientRects().length && agreementInForm(forms[i])) return;
      }
      cc0Box.hidden = true;
      if (cc0Home) moveAgreement(cc0Home, cc0HomeNext && cc0HomeNext.parentNode === cc0Home ? cc0HomeNext : null, false);
    };
    // Ticked: the Save beside it comes into view (in a phone's bottom sheet, the block with its
    // widget can push it below the fold).
    var cc0Tick = cc0Box && cc0Box.querySelector("#articles-cc0-box");
    if (cc0Tick) {
      cc0Tick.addEventListener("change", function () {
        var next = cc0Box.nextElementSibling;
        if (cc0Tick.checked && next && next.scrollIntoView) next.scrollIntoView({ block: "nearest" });
      });
    }
    // `sentToken`: the refused request carried a Turnstile token, which is spent now.
    var askAgreement = function (data, msgEl, sentToken) {
      if (!cc0Box) {
        if (msgEl) msgEl.textContent = (data && data.error) || "An agreement is required before your first edit.";
        return;
      }
      var actions = msgEl && msgEl.closest(".articles-tag-actions");
      // A card's Change or removal form sits beside its actions, which hold its message.
      var form = (msgEl && msgEl.closest("form")) || (actions && actions.parentNode.querySelector(":scope > .articles-card-form"));
      var placed = form ? agreementInForm(form) : actions ? placeAgreement(actions.parentNode, actions) : false;
      cc0Box.hidden = false;
      drawWidget();
      if (data && data.turnstile_required && sentToken) resetWidget();
      if (cc0Msg) {
        // The button to press again, by its own words: "Save link", "Save change", "Restore this link"…
        var button = form ? form.querySelector('button[type="submit"]')
          : actions && actions.querySelector('[data-action="restore"], [data-action="bundle-restore"]');
        var again = button && button.textContent ? "press \u201c" + button.textContent + "\u201d again." : "press it again.";
        cc0Msg.textContent = data && data.turnstile_required
          ? "Please complete the check above, then " + again
          : "Please agree to the licence above, then " + again;
      }
      cc0Box.scrollIntoView({ block: placed ? "nearest" : "center" });
      // In a form, its buttons too: the block's message line can push Save below the fold.
      var row = placed && form && form.querySelector(".articles-tag-buttons");
      if (row && row.scrollIntoView) row.scrollIntoView({ block: "nearest" });
      var tick = cc0Box.querySelector("#articles-cc0-box");
      if (placed && tick && !tick.checked && !(data && data.turnstile_required)) tick.focus();
      if (msgEl) msgEl.textContent = placed && form && !form.contains(msgEl) ? "Waiting for the agreement below." : "Waiting for the agreement above.";
    };

    // `hooks` (optional): onSaved(data) replaces the reload, for a save the page can show in
    // place; onRefused(status, data) may take a refusal (true when it did) to show it beside
    // the field it is about, or return the words the message shows instead.
    var postTag = function (url, body, msgEl, buttons, hooks) {
      Array.prototype.forEach.call(buttons || [], function (b) { b.disabled = true; });
      if (msgEl) { msgEl.textContent = "Saving…"; msgEl.classList.remove("is-error"); }
      var payload = {};
      for (var k in body) if (Object.prototype.hasOwnProperty.call(body, k)) payload[k] = body[k];
      // The widget drawn and reset after a refusal, its fresh token not in yet: the check is not
      // done, and the server would only refuse the save for it.
      if (checkPending()) {
        Array.prototype.forEach.call(buttons || [], function (b) { b.disabled = false; });
        // The server asks for the licence first, so this does too.
        var licence = cc0Box.querySelector("#articles-cc0-box");
        askAgreement(licence && !licence.checked ? { cc0_required: true } : { turnstile_required: true }, msgEl, false);
        return Promise.resolve();
      }
      var extra = agreement();
      for (var j in extra) if (Object.prototype.hasOwnProperty.call(extra, j)) payload[j] = extra[j];
      return fetch(url, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      }).then(function (res) {
        return res.json().catch(function () { return {}; }).then(function (data) { return { res: res, data: data }; });
      }).then(function (r) {
        Array.prototype.forEach.call(buttons || [], function (b) { b.disabled = false; });
        if (r.res.ok && r.data && r.data.ok) {
          // The licence is on file now: its box has done its work.
          agreed = true;
          if (cc0Box) cc0Box.hidden = true;
          if (hooks && hooks.onSaved && hooks.onSaved(r.data) !== false) return;
          if (msgEl) msgEl.textContent = "Saved. Reloading…";
          window.location.reload();
          return;
        }
        if (r.data && (r.data.cc0_required || r.data.turnstile_required)) {
          askAgreement(r.data, msgEl, !!payload.turnstile_token);
          return;
        }
        var taken = hooks && hooks.onRefused ? hooks.onRefused(r.res.status, r.data || {}) : false;
        if (taken) {
          if (msgEl) msgEl.textContent = typeof taken === "string" ? taken : "";
          return;
        }
        if (msgEl) {
          // A 409 is always the server's "stale", a word for code, not for the person.
          msgEl.textContent = (r.res.status === 409 && TAG_MESSAGES[409]) || (r.data && r.data.error) ||
            TAG_MESSAGES[r.res.status] || ("Could not save: " + r.res.status);
        }
      }).catch(function () {
        Array.prototype.forEach.call(buttons || [], function (b) { b.disabled = false; });
        if (msgEl) msgEl.textContent = "Could not reach WikiLean; try again.";
      });
    };

    // ---- "Add a Lean link": the server-rendered form, declaration first ----
    //
    // Suggestions come from what the site already serves, with no endpoint of their own: the
    // declarations this page links (each with its library), and the static declaration index
    // build-public ships for /decl — /assets/decl-index by whole-name prefix and
    // /assets/suffix-index by the name's last segment. That index is doc-gen4's Mathlib build,
    // so it holds Lean core and Batteries too. An entry names a module; the article's universe
    // gives each library its Lake module roots (the Library picker's data-roots), and the longest
    // root that holds the module names its library: worker/wikilean/store.py module_library, the
    // same rule. A name nothing knows is still saved — the other libraries are not indexed — and
    // the picker asks which library it is in.
    var makeIndex = function (base) {
      var manifest = null;
      var shards = {};
      return {
        manifest: function () {
          if (!manifest) {
            manifest = fetch(base + "manifest.json", { credentials: "same-origin" })
              .then(function (res) { return res.ok ? res.json() : null; })
              .then(function (m) { return m && m.shards && typeof m.shards === "object" ? m : null; })
              .catch(function () { return null; });
          }
          return manifest;
        },
        shard: function (key) {
          if (!Object.prototype.hasOwnProperty.call(shards, key)) {
            shards[key] = fetch(base + encodeURIComponent(key) + ".json", { credentials: "same-origin" })
              .then(function (res) { return res.ok ? res.json() : null; })
              .catch(function () { return null; });
          }
          return shards[key];
        }
      };
    };
    var declIndex = makeIndex("/assets/decl-index/");
    var suffixIndex = makeIndex("/assets/suffix-index/");
    // The index's shard-key rule (wiki/src/decl.ts declShardKey): lowercase [a-z0-9], "_" else.
    var keyChar = function (ch) { var l = ch.toLowerCase(); return /[a-z0-9]/.test(l) ? l : "_"; };
    var norm = function (s) { var k = ""; for (var i = 0; i < s.length; i++) k += keyChar(s[i]); return k; };
    // The one shard that holds a name (decl.ts declShardFor, with its upward padded retry).
    var shardFor = function (m, name) {
      var maxLen = (m.scheme && m.scheme.max_len) || 2;
      var padded = function (len) { var k = norm(name.slice(0, len)); while (k.length < len) k += "_"; return k; };
      for (var len = Math.min(maxLen, Math.max(name.length, 2)); len >= 2; len--) {
        if (m.shards[padded(len)] !== undefined) return padded(len);
      }
      for (var up = Math.max(name.length, 2) + 1; up <= maxLen; up++) {
        if (m.shards[padded(up)] !== undefined) return padded(up);
      }
      return null;
    };
    // Every shard that may hold a name starting with `prefix`: the one leaf that covers it, or
    // the leaves under it — and none while there are more than four (type a little more).
    var shardsUnder = function (m, prefix) {
      var key = norm(prefix);
      if (key.length < 2) return [];
      var keys = Object.keys(m.shards);
      for (var i = 0; i < keys.length; i++) if (key.indexOf(keys[i]) === 0) return [keys[i]];
      var under = keys.filter(function (k) { return k.indexOf(key) === 0; });
      return under.length > 4 ? [] : under;
    };
    var lastSegment = function (name) { var cut = name.lastIndexOf("."); return cut === -1 ? name : name.slice(cut + 1); };
    var pairs = function (bucket) {
      var list = Array.isArray(bucket) ? bucket : (bucket && Array.isArray(bucket.entries) ? bucket.entries : []);
      return list.filter(function (p) { return Array.isArray(p) && typeof p[0] === "string" && typeof p[1] === "string"; });
    };
    var findExact = function (list, name) {
      var lo = 0, hi = list.length - 1;
      while (lo <= hi) {
        var mid = (lo + hi) >> 1;
        var d = list[mid] && list[mid][0];
        if (d === name) return typeof list[mid][1] === "string" ? list[mid][1] : null;
        if (d < name) lo = mid + 1; else hi = mid - 1;
      }
      return null;
    };
    // A link an editor removed (its card folded under "Removed by an editor", its one action
    // "Restore this link"): what the page says of it is what somebody judged wrong.
    var isRemoved = function (node) {
      return !!(node.closest(".articles-removed, .is-removed") || node.querySelector('[data-action="restore"]'));
    };
    // The declarations this page links live, each with its library. A removed link is no
    // evidence of its library, so it never fills one in.
    var pageNames = function () {
      var out = [];
      Array.prototype.forEach.call(article.querySelectorAll("[data-declaration][data-library]"), function (node) {
        if (isRemoved(node)) return;
        var name = node.getAttribute("data-declaration"), lib = node.getAttribute("data-library");
        if (name && lib) out.push({ name: name, lib: lib, module: "", page: true });
      });
      return out;
    };
    // The longest module root that holds a module names its library (or none does).
    var libraryOf = function (select, module) {
      if (!module) return "";
      var best = "", bestLen = 0;
      Array.prototype.forEach.call(select.options, function (option) {
        if (!option.value) return;
        (option.getAttribute("data-roots") || "").split(/\s+/).forEach(function (root) {
          var strict = /\.\+$/.test(root);
          var bare = strict || /\.\*$/.test(root) ? root.slice(0, -2) : root;
          if (!bare) return;
          if ((module.indexOf(bare + ".") === 0 || (module === bare && !strict)) && bare.length > bestLen) {
            best = option.value;
            bestLen = bare.length;
          }
        });
      });
      return best;
    };
    var libraryLabel = function (select, id) {
      for (var i = 0; i < select.options.length; i++) if (select.options[i].value === id) return select.options[i].textContent;
      return id;
    };
    var NAME_SHAPE = /^[^\s.]+(?:\.[^\s.]+)*$/;
    // The server's own test (articles-overlay.ts CONTROL_RE): no control, format (zero-width),
    // private-use or unassigned character, and no line or paragraph separator. Built at run time,
    // so an engine without Unicode property escapes keeps the older C0/C1 test, not a dead script.
    var HIDDEN_CHAR = (function () {
      try { return new RegExp("[\\p{C}\\p{Zl}\\p{Zp}]", "u"); } catch (e) { return /[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u2028-\u202e\u2060-\u2064\ufeff]/; }
    })();
    var MAX_SUGGESTIONS = 8;

    // What the index and the page say of one exact name: the libraries it is in, its module,
    // and whether the index could be read at all.
    var resolveName = function (select, name) {
      var libs = [];
      pageNames().forEach(function (n) { if (n.name === name && libs.indexOf(n.lib) === -1) libs.push(n.lib); });
      return declIndex.manifest().then(function (m) {
        if (!m) return { libs: libs, module: "", indexed: false };
        var key = shardFor(m, name);
        return (key === null ? Promise.resolve([]) : declIndex.shard(key)).then(function (list) {
          if (!Array.isArray(list)) return { libs: libs, module: "", indexed: false };
          var module = findExact(list, name) || "";
          var lib = libraryOf(select, module);
          if (lib && libs.indexOf(lib) === -1) libs.push(lib);
          return { libs: libs, module: module, indexed: true };
        });
      });
    };

    // Suggestions for what has been typed: the page's own links by substring, then the index by
    // whole-name prefix and by last-segment prefix. Exact first, then the page's, then shorter.
    var suggest = function (select, typed) {
      var q = typed.toLowerCase();
      var seen = {};
      var out = [];
      var add = function (name, module, lib, rank) {
        var id = name + "\u0000" + lib;
        if (seen[id] !== undefined) { if (rank < out[seen[id]].rank) out[seen[id]].rank = rank; return; }
        seen[id] = out.length;
        out.push({ name: name, module: module, lib: lib, rank: name === typed ? 0 : rank });
      };
      pageNames().forEach(function (n) { if (n.name.toLowerCase().indexOf(q) !== -1) add(n.name, "", n.lib, 1); });
      if (typed.length < 3) return Promise.resolve(out);
      var seg = lastSegment(typed);
      var whole = declIndex.manifest().then(function (m) {
        if (!m) return;
        return Promise.all(shardsUnder(m, typed).map(declIndex.shard)).then(function (lists) {
          lists.forEach(function (list) {
            if (!Array.isArray(list)) return;
            for (var i = 0, n = 0; i < list.length && n < 60; i++) {
              var p = list[i];
              if (!Array.isArray(p) || typeof p[0] !== "string" || p[0].toLowerCase().indexOf(q) !== 0) continue;
              add(p[0], String(p[1] || ""), libraryOf(select, String(p[1] || "")), 2);
              n++;
            }
          });
        });
      });
      var bySegment = seg.length < 2 ? Promise.resolve() : suffixIndex.manifest().then(function (m) {
        if (!m) return;
        var segKey = norm(seg), segLow = seg.toLowerCase();
        return Promise.all(shardsUnder(m, seg).map(suffixIndex.shard)).then(function (shards) {
          shards.forEach(function (shard) {
            if (!shard || typeof shard !== "object") return;
            var n = 0;
            Object.keys(shard).forEach(function (bucket) {
              if (n >= 60 || bucket.indexOf(segKey) !== 0) return;
              pairs(shard[bucket]).forEach(function (p) {
                if (n >= 60) return;
                if (lastSegment(p[0]).toLowerCase().indexOf(segLow) !== 0 || p[0].toLowerCase().indexOf(q) === -1) return;
                add(p[0], p[1], libraryOf(select, p[1]), 3);
                n++;
              });
            });
          });
        });
      });
      return Promise.all([whole, bySegment]).then(function () {
        out.sort(function (a, b) { return a.rank - b.rank || a.name.length - b.name.length || (a.name < b.name ? -1 : a.name > b.name ? 1 : 0); });
        return out.slice(0, MAX_SUGGESTIONS);
      });
    };

    // A declaration's name as the cards write it: the namespace faint, the last segment bold.
    var declCode = function (name) {
      var code = el("code", "articles-decl");
      var cut = name.lastIndexOf(".");
      if (cut > 0) code.appendChild(el("span", "articles-ns", name.slice(0, cut + 1)));
      code.appendChild(el("b", null, cut > 0 ? name.slice(cut + 1) : name));
      return code;
    };

    // A passage's shown status, after a save the page shows in place (and back, after Undo):
    // its line's word, the "With community edits" line beside the published status, and the
    // panel's row, as the server renders them after a reload. The article's own highlights are
    // left alone: the marked revision paints them with the published status, reload or not.
    var showStatus = function (passage, status) {
      var sealed = passage.getAttribute("data-sealed") || "";
      var hex = passage.getAttribute("data-p") || (passage.id || "").replace(/^p-/, "");
      passage.setAttribute("data-status", status);
      var meta = passage.querySelector(".articles-p-meta");
      var word = meta && meta.querySelector(".articles-p-st");
      var info = STATUS[status] || { label: statusPlural(status), icon: "" };
      if (status === "not_checked" && sealed === "not_checked") {
        if (word) {
          var next = word.nextSibling;
          if (next && next.nodeType === 3) next.remove();
          word.remove();
        }
      } else if (meta) {
        if (!word) {
          word = el("span", "articles-p-st");
          if (meta.firstChild) meta.insertBefore(document.createTextNode(" · "), meta.firstChild);
          meta.insertBefore(word, meta.firstChild);
        }
        word.setAttribute("data-status", status);
        word.textContent = "";
        var icon = el("span", "articles-ico", info.icon || "");
        icon.setAttribute("aria-hidden", "true");
        word.appendChild(icon);
        word.appendChild(document.createTextNode(info.label || status));
      }
      var line = passage.querySelector(".articles-p-head + .articles-overlay-line");
      if (status !== sealed && STATUS[sealed]) {
        if (!line) {
          line = el("p", "articles-overlay-line");
          var head = passage.querySelector(".articles-p-head");
          if (head) head.parentNode.insertBefore(line, head.nextSibling);
        }
        line.textContent = "With community edits: " + (info.label || status) + ". As published it is " + STATUS[sealed].label + ".";
      } else if (line) {
        line.remove();
      }
      if (!hex) return;
      Array.prototype.forEach.call(document.querySelectorAll('.atlr-row[data-p="' + hex + '"], .atlr-row[data-p="' + hex + '"] .atlr-swatch'), function (node) {
        node.setAttribute("data-status", status);
      });
    };

    // The version an Undo on this page left a link's row at, by passage, name and library: saved
    // again before a reload, the add form expects that row (expectedVersion).
    var undoneVersions = {};
    var undoneKey = function (passageKey, name, lib) { return passageKey + "\u0000" + name + "\u0000" + lib; };

    Array.prototype.forEach.call(article.querySelectorAll(".articles-tag"), function (wrap) {
      var form = wrap.querySelector(".articles-tag-form");
      if (!form) return;
      var open = wrap.querySelector(".articles-tag-open");
      // With no button, the passage's one control opens straight onto the form.
      var fold = open ? null : wrap.closest("details.articles-act");
      var msg = form.querySelector(".articles-tag-msg");
      var cancel = form.querySelector(".articles-tag-cancel");
      var input = form.querySelector('[name="declaration"]');
      var list = form.querySelector(".articles-tag-suggest");
      var select = form.querySelector('[name="library"]');
      var libBox = form.querySelector(".articles-tag-lib");
      var libLine = form.querySelector(".articles-tag-libline");
      var declErr = input ? document.getElementById(input.id.replace("tagdecl-", "tagdecl-err-")) : null;
      var libErr = select ? document.getElementById(select.id.replace("taglib-", "taglib-err-")) : null;
      var hint = form.querySelector(".articles-kind-hint");
      var addNote = form.querySelector(".articles-tag-addnote");
      var noteBox = form.querySelector(".articles-tag-note");
      var note = form.querySelector('[name="note"]');
      var passage = wrap.closest(".articles-passage");
      if (!input || !list || !select || !libBox || !libLine) return;
      // What a save or an Undo did, for a screen reader: outside the passage's control, which
      // closes after a save, so the region is never inside hidden content.
      var done = el("p", "articles-sr articles-tag-done");
      done.setAttribute("role", "status");
      (wrap.closest(".articles-p-foot") || wrap).appendChild(done);
      var picked = false; // the person chose the library in the picker themselves
      var active = -1;
      var shown = [];
      var token = 0;

      var setError = function (field, box, text) {
        if (!box) { if (msg) msg.textContent = text; return; }
        box.textContent = text;
        box.hidden = !text;
        if (text) field.setAttribute("aria-invalid", "true"); else field.removeAttribute("aria-invalid");
      };
      var clearErrors = function () { setError(input, declErr, ""); setError(select, libErr, ""); if (msg) { msg.textContent = ""; msg.classList.remove("is-error"); } };
      var closeList = function () {
        list.hidden = true;
        list.textContent = "";
        shown = [];
        active = -1;
        input.setAttribute("aria-expanded", "false");
        input.removeAttribute("aria-activedescendant");
      };
      var mark = function (i) {
        active = i;
        Array.prototype.forEach.call(list.children, function (li, j) { li.setAttribute("aria-selected", j === i ? "true" : "false"); });
        if (i >= 0 && list.children[i]) {
          input.setAttribute("aria-activedescendant", list.children[i].id);
          if (list.children[i].scrollIntoView) list.children[i].scrollIntoView({ block: "nearest" });
        } else {
          input.removeAttribute("aria-activedescendant");
        }
      };
      // Links of this name an editor removed from this passage, each with its library and reason.
      // (A live link of the same name and library here would be the same row, so none is live.)
      // The form names the removed one and fills in no library for it, so one Enter cannot put a
      // rejected link back; another library the page or the index knows the name in still fills.
      var removedHere = function (name) {
        var out = [];
        if (!passage || !name) return out;
        Array.prototype.forEach.call(passage.querySelectorAll(".articles-tag-actions[data-declaration]"), function (box) {
          if (box.getAttribute("data-declaration") === name && isRemoved(box)) {
            out.push({ lib: box.getAttribute("data-library") || "", reason: box.getAttribute("data-reason") || "" });
          }
        });
        return out;
      };
      // The libraries known for a name, less the ones its removed links here were in.
      var fillable = function (known, removed) {
        return known.libs.filter(function (lib) { return !removed.some(function (r) { return r.lib === lib; }); });
      };
      // The live links of a name on this passage in one library: a card's controls, or a card saved
      // here in place. Somebody's link is changed from its card, never by the add form.
      var liveHere = function (name, lib) {
        var out = [];
        if (!passage || !name) return out;
        Array.prototype.forEach.call(passage.querySelectorAll(".articles-tag-actions[data-declaration], .articles-card.is-new[data-declaration]"), function (box) {
          if (box.getAttribute("data-declaration") === name && box.getAttribute("data-library") === lib && !isRemoved(box)) out.push(box);
        });
        return out;
      };
      // The row a Save expects: the removed link it puts back (its card's version, or the version
      // an Undo here left), or none. The server refuses a Save that finds another (409), so a link
      // somebody saves here meanwhile is never overwritten.
      var expectedVersion = function (name, lib) {
        var undone = undoneVersions[undoneKey(wrap.getAttribute("data-passage-key"), name, lib)];
        if (undone !== undefined) return undone;
        var version = 0;
        Array.prototype.forEach.call(passage ? passage.querySelectorAll(".articles-tag-actions[data-declaration]") : [], function (box) {
          if (box.getAttribute("data-declaration") === name && box.getAttribute("data-library") === lib && isRemoved(box)) {
            version = Number(box.getAttribute("data-version")) || 0;
          }
        });
        return version;
      };
      // "Another library" after the line: the picker, with whatever the line filled in, focused.
      var offerOther = function () {
        var otherBox = el("span", null, " \u00b7 ");
        var other = el("button", "articles-tag-other", "Another library");
        other.type = "button";
        other.addEventListener("click", function () {
          libBox.hidden = false;
          otherBox.hidden = true;
          select.focus();
        });
        otherBox.appendChild(other);
        libLine.appendChild(otherBox);
      };
      // The name is live here in that library already: nothing is filled in, so Enter sends
      // nothing, and the line points to its card.
      var showLinked = function (lib, box) {
        if (!picked) { select.value = ""; libBox.hidden = true; }
        setError(select, libErr, "");
        libLine.textContent = "Already linked here in " + libraryLabel(select, lib) + "; change it from ";
        var go = el("button", "articles-tag-other", "its card");
        go.type = "button";
        go.addEventListener("click", function () {
          // Its controls: the row in the passage's control, or a card saved here in place.
          for (var up = box.parentNode; up && up !== passage; up = up.parentNode) if (up.tagName === "DETAILS") up.open = true;
          var row = box.closest(".articles-act-row") || box;
          // The middle of the scroller, never its edge: at the top, the phone sheet's sticky header
          // would cover the row.
          if (row.scrollIntoView) row.scrollIntoView({ block: "center" });
          var change = box.querySelector('[data-action="change"]') || box.querySelector("button");
          if (change) change.focus();
        });
        libLine.appendChild(go);
        libLine.appendChild(document.createTextNode("."));
        if (libBox.hidden) offerOther();
      };
      // The reason Undo writes (showSaved): a link taken back off by whoever saved it, who may not
      // be the person typing now.
      var UNDO_REASON = "Undone by its author right after saving.";
      var removedLine = function (removed) {
        if (removed.reason === UNDO_REASON) return "Its author took this link back off right after saving; choose its library to add it again.";
        var which = removed.lib ? "The " + libraryLabel(select, removed.lib) + " link" : "This link";
        return which + " was removed" + (removed.reason ? ": " + removed.reason : ".");
      };
      // The library line and the picker, from what is known of the exact name typed.
      var applyName = function (name, known) {
        if (!name) { libLine.textContent = ""; libBox.hidden = true; if (!picked) select.value = ""; return; }
        var removed = removedHere(name);
        var libs = fillable(known, removed);
        var linked = libs.length === 1 ? liveHere(name, libs[0]) : [];
        if (linked.length) { showLinked(libs[0], linked[0]); return; }
        // Nothing else vouches for one library: say what was removed, and ask.
        if (removed.length && libs.length !== 1) {
          if (!picked) select.value = "";
          libLine.textContent = removedLine(removed[0]);
          libBox.hidden = false;
          return;
        }
        if (libs.length === 1) {
          select.value = libs[0];
          picked = false;
          libBox.hidden = true;
          setError(select, libErr, "");
          libLine.textContent = "In " + libraryLabel(select, libs[0]) + (known.module ? " · " + known.module : "");
          // The page or the index names one library; the person may know of another (the same
          // name in an unindexed library, say). The picker opens with this one chosen.
          offerOther();
          return;
        }
        if (!picked) select.value = "";
        if (libs.length > 1) {
          libLine.textContent = "This name is in more than one library: choose which.";
          libBox.hidden = false;
        } else if (known.module) {
          libLine.textContent = "Indexed in " + known.module + ", which no library here claims: choose its library.";
          libBox.hidden = false;
        } else if (shown.length && !known.exactOnly) {
          // Still typing towards a suggestion: say nothing yet.
          libLine.textContent = "";
        } else if (!known.indexed) {
          libLine.textContent = "WikiLean cannot check this name here. Choose its library.";
          libBox.hidden = false;
        } else {
          libLine.textContent = "Not in WikiLean’s index (Mathlib, Lean core, Batteries). Choose its library.";
          libBox.hidden = false;
        }
      };
      var render = function (items) {
        list.textContent = "";
        shown = items;
        active = -1;
        items.forEach(function (item, i) {
          var li = el("li", "articles-tag-option");
          li.id = list.id + "-" + i;
          li.setAttribute("role", "option");
          li.setAttribute("aria-selected", "false");
          li.appendChild(declCode(item.name));
          var where = el("span", "articles-tag-option-lib", item.lib ? libraryLabel(select, item.lib) : "library unknown");
          if (item.module) where.title = item.module;
          li.appendChild(where);
          li.addEventListener("mousedown", function (e) { e.preventDefault(); });
          li.addEventListener("click", function () { pick(i); });
          list.appendChild(li);
        });
        list.hidden = items.length === 0;
        input.setAttribute("aria-expanded", items.length ? "true" : "false");
        input.removeAttribute("aria-activedescendant");
        // In a phone's bottom sheet the field sits near the foot: bring the list into view.
        if (items.length && list.scrollIntoView) list.scrollIntoView({ block: "nearest" });
      };
      var lookup = function () {
        var typed = input.value.trim();
        var mine = ++token;
        if (!typed) { closeList(); applyName("", null); return Promise.resolve(); }
        return Promise.all([suggest(select, typed), resolveName(select, typed)]).then(function (got) {
          if (mine !== token) return;
          // An exact match alone is no list to choose from.
          var items = got[0].filter(function (item) { return !(item.name === typed && got[0].length === 1); });
          if (document.activeElement === input) render(items); else closeList();
          applyName(typed, got[1]);
        });
      };
      var pick = function (i) {
        var item = shown[i];
        if (!item) return;
        input.value = item.name;
        closeList();
        setError(input, declErr, "");
        ++token;
        resolveName(select, item.name).then(function (known) {
          if (item.lib && known.libs.indexOf(item.lib) === -1) known.libs.push(item.lib);
          known.module = known.module || item.module;
          known.exactOnly = true;
          applyName(item.name, known);
        });
        input.focus();
      };
      var timer = null;
      input.addEventListener("input", function () {
        setError(input, declErr, "");
        // A library filled in for the name before this one is not this one's.
        if (!picked) select.value = "";
        clearTimeout(timer);
        timer = setTimeout(lookup, 120);
      });
      input.addEventListener("keydown", function (e) {
        if (e.key === "ArrowDown" && shown.length) { e.preventDefault(); mark(Math.min(shown.length - 1, active + 1)); }
        else if (e.key === "ArrowUp" && shown.length) { e.preventDefault(); mark(Math.max(-1, active - 1)); }
        else if (e.key === "Enter" && !list.hidden && active >= 0) { e.preventDefault(); pick(active); }
        else if (e.key === "Escape" && !list.hidden) { e.preventDefault(); e.stopPropagation(); closeList(); }
      });
      input.addEventListener("blur", function () { setTimeout(function () { if (document.activeElement !== input) closeList(); }, 150); });
      select.addEventListener("change", function () { picked = select.value !== ""; setError(select, libErr, ""); });
      Array.prototype.forEach.call(form.querySelectorAll('.articles-kind-row input[type="radio"]'), function (radio) {
        radio.addEventListener("change", function () {
          var label = form.querySelector('label[for="' + radio.id + '"]');
          if (hint && label) hint.textContent = label.getAttribute("data-hint") || "";
        });
      });
      if (addNote && noteBox && note) {
        addNote.addEventListener("click", function () {
          noteBox.hidden = false;
          addNote.hidden = true;
          addNote.setAttribute("aria-expanded", "true");
          note.focus();
        });
      }
      var reset = function () {
        form.reset();
        picked = false;
        closeList();
        clearErrors();
        applyName("", null);
        if (noteBox && addNote) { noteBox.hidden = true; addNote.hidden = false; addNote.setAttribute("aria-expanded", "false"); }
        var exact = form.querySelector('.articles-kind-row input[value="exactMatch"]');
        if (exact) exact.dispatchEvent(new Event("change"));
      };
      var show = function (on) {
        if (fold) {
          if (!on) { fold.open = false; var summary = fold.querySelector("summary"); if (summary) summary.focus(); }
          return;
        }
        form.hidden = !on;
        if (open) open.setAttribute("aria-expanded", on ? "true" : "false");
        if (on) agreementInForm(form); else releaseAgreement(form);
        if (on) input.focus();
        else if (open) open.focus();
      };
      if (open) open.addEventListener("click", function () { show(form.hidden); });
      if (fold) fold.addEventListener("toggle", function () { if (fold.open) agreementInForm(form); else releaseAgreement(form); });
      if (fold) fold.addEventListener("toggle", function () { if (fold.open) input.focus(); });
      if (cancel) cancel.addEventListener("click", function () { show(false); });
      // Esc closes the form and nothing more: the reader's own Esc (back to the list) waits.
      form.addEventListener("keydown", function (e) { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); show(false); } });

      // The new link, shown in the passage at once, with an Undo that takes it back off.
      var showSaved = function (data, body) {
        var before = passage ? passage.getAttribute("data-status") : null;
        var card = el("article", "articles-card is-community is-new");
        // Its pair key, as a server-rendered card's controls carry it: saving the same link again
        // changes this row, so that save takes the reload below instead of drawing a second card.
        card.setAttribute("data-pair-key", data.pair_key);
        card.setAttribute("data-library", body.library);
        card.setAttribute("data-declaration", body.declaration);
        card.setAttribute("data-relation", body.relation);
        card.setAttribute("data-origin", "community");
        card.setAttribute("data-state", "live");
        var head = el("div", "articles-card-head");
        var words = el("span", "articles-card-words");
        var kind = form.querySelector('label[for="' + (form.querySelector('[name="relation"]:checked') || {}).id + '"]');
        if (body.relation !== "exactMatch" && kind) {
          var rel = el("span", "articles-rel-word", kind.textContent.toLowerCase());
          rel.setAttribute("data-relation", body.relation);
          words.appendChild(rel);
          words.appendChild(document.createTextNode(" "));
        }
        words.appendChild(el("span", "articles-community-word", "community edit"));
        head.appendChild(words);
        card.appendChild(head);
        var line = el("p", "articles-decl-line");
        line.appendChild(declCode(body.declaration));
        card.appendChild(line);
        var detail = el("div", "articles-card-detail");
        var facts = el("p", "articles-module");
        facts.appendChild(el("span", "articles-lib-name", libraryLabel(select, body.library)));
        facts.appendChild(document.createTextNode(" · no module or line: an editor named the declaration, not a place in the source."));
        detail.appendChild(facts);
        if (body.note) {
          var noteLine = el("p", "articles-note");
          noteLine.appendChild(el("span", "articles-k", "Note:"));
          noteLine.appendChild(document.createTextNode(" " + body.note));
          detail.appendChild(noteLine);
        }
        card.appendChild(detail);
        var foot = el("div", "articles-card-foot articles-tag-saved");
        foot.appendChild(el("span", null, "Saved"));
        var dot = el("span", null, " · ");
        dot.setAttribute("aria-hidden", "true");
        foot.appendChild(dot);
        var undo = el("button", "articles-tag-btn articles-tag-undo", "Undo");
        undo.type = "button";
        foot.appendChild(undo);
        var undoMsg = el("span", "articles-tag-msg");
        undoMsg.setAttribute("role", "status");
        foot.appendChild(undoMsg);
        card.appendChild(foot);
        // Where the server puts it after a reload: a related link in "Related, but states something
        // else" (a fold in the reader's panel, a heading and its cards in the card list), any
        // other among the passage's own cards.
        var related = body.relation === "relatedMatch";
        var cards = passage && passage.querySelector(related
          ? ":scope > .atlr-related > .articles-cards, :scope > .articles-cards.is-related"
          : ":scope > .articles-cards:not(.is-related)");
        var relatedFold = related && cards ? cards.closest(".atlr-related") : null;
        var made = [];
        if (passage && !cards) {
          cards = el("div", related ? "articles-cards is-related" : "articles-cards");
          var after = passage.querySelector(related
            ? ":scope > .articles-removed, :scope > .articles-coverage, :scope > .articles-p-foot"
            : ":scope > .articles-absence, :scope > .atlr-related, :scope > .articles-related-h, :scope > .articles-cards.is-related, :scope > .articles-removed, :scope > .articles-coverage, :scope > .articles-p-foot");
          if (related && passage.closest(".atlr-slot")) {
            relatedFold = el("details", "atlr-related");
            relatedFold.appendChild(el("summary", "articles-related-h", ""));
            relatedFold.appendChild(cards);
            made.push(relatedFold);
          } else if (related) {
            made.push(el("h4", "articles-related-h", "Related, but states something else"));
            made.push(cards);
          } else {
            made.push(cards);
          }
          made.forEach(function (node) { passage.insertBefore(node, after); });
        }
        (cards || wrap).appendChild(card);
        // The fold's count, as the server writes it, and open, so the new card and its Undo show.
        var countRelated = function () {
          var summary = relatedFold && relatedFold.querySelector(":scope > summary");
          if (summary) summary.textContent = "Related, but states something else (" + cards.children.length + ")";
        };
        countRelated();
        if (relatedFold) relatedFold.open = true;
        if (passage && typeof data.status === "string") showStatus(passage, data.status);
        // The control no longer asks for the first declaration: there is one now. Its words are
        // the server's for a passage whose only links are the community's (articles-render.ts
        // contributionAsk); one that offers Confirm keeps its own.
        var ask = fold && fold.querySelector("summary");
        // The words the server gave it, kept from the first save shown here.
        if (ask && !ask.hasAttribute("data-asked")) ask.setAttribute("data-asked", ask.textContent);
        var asked = ask ? ask.getAttribute("data-asked") : "";
        if (ask && /^Add /.test(asked)) ask.textContent = "Change or add a link…";
        reset();
        show(false);
        done.textContent = "Saved " + body.declaration + ", in " + libraryLabel(select, body.library) + ".";
        undo.focus();
        var stateUrl = "/api/articles/tag/" + encodeURIComponent(data.pair_key) + "/state";
        undo.addEventListener("click", function () {
          postTag(stateUrl, {
            pageid: pageid, campaign: campaign, state: "removed",
            reason: UNDO_REASON, base_version: data.version
          }, undoMsg, [undo], {
            onSaved: function (undone) {
              // Saved here again, the row is this one, at the version the Undo left.
              if (undone && typeof undone.version === "number") {
                undoneVersions[undoneKey(body.passage_key, body.declaration, body.library)] = undone.version;
              }
              card.remove();
              if (cards && !cards.children.length) {
                // The group goes with its last card: the panel's fold, or the card list's heading
                // and its cards, whichever save made them.
                var heading = cards.previousElementSibling;
                if (relatedFold) relatedFold.remove();
                else cards.remove();
                if (!relatedFold && heading && heading.matches("h4.articles-related-h")) heading.remove();
              } else {
                countRelated();
              }
              // The server's status after the undo (another link saved here since may still stand),
              // else the one this save found.
              var now = undone && typeof undone.status === "string" ? undone.status : before;
              if (passage && now) showStatus(passage, now);
              // The control's first words come back only once no link saved here is left.
              if (ask && !(passage && passage.querySelector(".articles-card.is-new"))) ask.textContent = asked;
              done.textContent = "Removed " + body.declaration + ".";
              if (fold) { var summary = fold.querySelector("summary"); if (summary) summary.focus(); }
              else if (open) open.focus();
            }
          });
        });
      };

      form.addEventListener("submit", function (e) {
        e.preventDefault();
        clearErrors();
        closeList();
        var decl = input.value.trim();
        if (!decl) { setError(input, declErr, "Name the Lean declaration first."); input.focus(); return; }
        if (HIDDEN_CHAR.test(decl)) {
          setError(input, declErr, "This name has an invisible or control character in it; type it again.");
          input.focus();
          return;
        }
        if (!NAME_SHAPE.test(decl)) {
          setError(input, declErr, "A Lean name has no spaces and no empty part between dots.");
          input.focus();
          return;
        }
        var library = select.value
          ? Promise.resolve(select.value)
          : resolveName(select, decl).then(function (known) {
            applyName(decl, known);
            var libs = fillable(known, removedHere(decl));
            return libs.length === 1 ? libs[0] : "";
          });
        library.then(function (lib) {
          if (!lib) {
            libBox.hidden = false;
            setError(select, libErr, "Choose the library this declaration is in.");
            select.focus();
            return;
          }
          // Live here in that library already, whatever the line had time to say: its card changes it.
          var linked = liveHere(decl, lib);
          if (linked.length) { showLinked(lib, linked[0]); return; }
          var body = {
            pageid: pageid,
            campaign: campaign,
            passage_key: wrap.getAttribute("data-passage-key"),
            library: lib,
            declaration: decl,
            relation: (form.querySelector('[name="relation"]:checked') || { value: "exactMatch" }).value,
            note: (note && noteBox && !noteBox.hidden && note.value.trim()) || undefined,
            base_version: expectedVersion(decl, lib)
          };
          postTag("/api/articles/tag", body, msg, form.querySelectorAll("button"), {
            onSaved: function (data) {
              // A link this passage already shows (the pipeline's, or one somebody removed) was
              // changed, not added: the page reloads to show it as the server merges it.
              var key = typeof data.pair_key === "string" && /^[0-9a-f]{64}$/.test(data.pair_key) ? data.pair_key : "";
              if (!key || !passage || passage.querySelector('[data-pair-key="' + key + '"]')) return false;
              showSaved(data, body);
              return true;
            },
            onRefused: function (status, data) {
              var said = String(data.error || "");
              // This link was saved here since the form opened: by somebody else, or by this person's
              // own Save whose answer never came back. What is saved stands, and the message says so in
              // words true either way.
              if (status === 409 && data.tag && typeof data.tag === "object") {
                var words = data.tag.state === "live"
                  ? "This link was saved here in " + libraryLabel(select, lib) + " while the form was open; reload the page to see it."
                  : "This link was changed while the form was open; reload the page to see it.";
                // The line above says so too, and no library stays chosen, as showLinked leaves it.
                picked = false;
                select.value = "";
                libBox.hidden = true;
                setError(select, libErr, "");
                libLine.textContent = words;
                if (msg) msg.classList.add("is-error");
                return words;
              }
              if (status === 400 && /declaration/.test(said)) { setError(input, declErr, said); input.focus(); return true; }
              if (status === 400 && /library/.test(said)) { libBox.hidden = false; setError(select, libErr, said); select.focus(); return true; }
              return false;
            }
          });
        });
      });
    });

    // The match kinds of the page's own add form: value, word, the radio's accessible name (the
    // word and its meaning) and hint.
    var matchKinds = function () {
      var out = [];
      var row = article.querySelector(".articles-tag-form .articles-kind-row");
      if (!row) return out;
      Array.prototype.forEach.call(row.querySelectorAll('input[type="radio"]'), function (radio) {
        var label = row.querySelector('label[for="' + radio.id + '"]');
        if (label) out.push({ value: radio.value, word: label.textContent, name: radio.getAttribute("aria-label") || "", hint: label.getAttribute("data-hint") || "" });
      });
      return out;
    };

    // Per-card actions: change this link, say it is wrong, or put it back. A
    // coverage bundle's own actions carry a bundle key instead and are wired
    // below, so this selector names the per-location ones exactly.
    Array.prototype.forEach.call(article.querySelectorAll(".articles-tag-actions[data-pair-key]"), function (box) {
      var msg = box.querySelector(".articles-tag-msg");
      var buttons = box.querySelectorAll("button");
      var key = box.getAttribute("data-pair-key");
      var version = Number(box.getAttribute("data-version")) || 0;
      var stateUrl = "/api/articles/tag/" + encodeURIComponent(key) + "/state";
      var closeForm = function () {
        var open = box.parentNode.querySelector(".articles-card-form");
        if (open) {
          var opener = box.querySelector('[aria-expanded="true"]');
          releaseAgreement(open);
          open.remove();
          // Focus goes back to the button that opened the form, not to the page.
          if (opener && open.contains(document.activeElement) === false && document.activeElement === document.body) opener.focus();
        }
        Array.prototype.forEach.call(buttons, function (b) { b.setAttribute("aria-expanded", "false"); });
      };
      var openForm = function (action, button) {
        if (box.parentNode.querySelector(".articles-card-form")) { closeForm(); return; }
        var form = el("form", "articles-card-form");
        var label = el("label", null, action === "change"
          ? "How does this declaration match the passage?"
          : "Why is this link wrong? (required, at most 500 characters)");
        var field;
        var kinds = action === "change" ? matchKinds() : [];
        if (action === "change" && kinds.length) {
          // The add form's segmented control, its words and hints read off that form, so the
          // two never name a match kind differently.
          field = el("fieldset", "articles-kind");
          label = el("legend", null, "How does this declaration match the passage?");
          field.appendChild(label);
          var segRow = el("div", "articles-kind-row");
          var segHint = el("p", "articles-kind-hint");
          segHint.id = "cardrel-hint-" + key.slice(0, 12);
          field.setAttribute("aria-describedby", segHint.id);
          kinds.forEach(function (kind) {
            var radio = el("input");
            radio.type = "radio";
            radio.name = "relation";
            radio.value = kind.value;
            radio.id = "cardrel-" + key.slice(0, 12) + "-" + kind.value;
            if (kind.name) radio.setAttribute("aria-label", kind.name);
            var word = el("label", null, kind.word);
            word.setAttribute("for", radio.id);
            word.title = kind.hint;
            if (kind.value === box.getAttribute("data-relation")) { radio.checked = true; segHint.textContent = kind.hint; }
            radio.addEventListener("change", function () { segHint.textContent = kind.hint; });
            segRow.appendChild(radio);
            segRow.appendChild(word);
          });
          field.appendChild(segRow);
          field.appendChild(segHint);
        } else if (action === "change") {
          field = document.createElement("select");
          [["exactMatch", "exact"], ["closeMatch", "close"], ["broadMatch", "more general"],
            ["narrowMatch", "special case"], ["hasPart", "part"], ["relatedMatch", "related"]].forEach(function (pair) {
            var option = el("option", null, pair[1]);
            option.value = pair[0];
            if (pair[0] === box.getAttribute("data-relation")) option.selected = true;
            field.appendChild(option);
          });
        } else {
          field = document.createElement("textarea");
          field.maxLength = 500;
          field.rows = 2;
        }
        field.id = "cardfield-" + key.slice(0, 12) + "-" + action;
        if (field.tagName !== "FIELDSET") label.setAttribute("for", field.id);
        var submit = el("button", "articles-tag-btn is-primary", action === "change" ? "Save change" : "Remove this link");
        submit.type = "submit";
        var cancel = el("button", "articles-tag-btn", "Cancel");
        cancel.type = "button";
        cancel.addEventListener("click", closeForm);
        var row = el("div", "articles-tag-buttons");
        row.appendChild(submit);
        row.appendChild(cancel);
        if (field.tagName !== "FIELDSET") form.appendChild(label);
        form.appendChild(field);
        form.appendChild(row);
        form.addEventListener("keydown", function (e) { if (e.key === "Escape") closeForm(); });
        form.addEventListener("submit", function (e) {
          e.preventDefault();
          if (action === "change") {
            var chosen = field.tagName === "FIELDSET" ? field.querySelector("input:checked") : field;
            postTag("/api/articles/tag", {
              pageid: pageid,
              campaign: campaign,
              passage_key: box.getAttribute("data-passage-key"),
              library: box.getAttribute("data-library"),
              declaration: box.getAttribute("data-declaration"),
              relation: chosen ? chosen.value : box.getAttribute("data-relation"),
              note: box.getAttribute("data-note") || undefined,
              base_version: version
            }, msg, form.querySelectorAll("button"));
          } else {
            var reason = field.value.trim();
            if (!reason) { if (msg) msg.textContent = "Say why the link is wrong."; return; }
            postTag(stateUrl, {
              pageid: pageid, campaign: campaign, state: "removed", reason: reason, base_version: version
            }, msg, form.querySelectorAll("button"));
          }
        });
        box.parentNode.appendChild(form);
        agreementInForm(form);
        button.setAttribute("aria-expanded", "true");
        (field.tagName === "FIELDSET" ? field.querySelector("input:checked") || field.querySelector("input") : field).focus();
      };
      Array.prototype.forEach.call(buttons, function (button) {
        var action = button.getAttribute("data-action");
        button.addEventListener("click", function () {
          if (action === "restore") {
            postTag(stateUrl, { pageid: pageid, campaign: campaign, state: "live", base_version: version }, msg, buttons);
          } else if (action === "change" || action === "remove") {
            openForm(action, button);
          }
        });
      });
    });

    // ---- coverage bundles: "these together state the passage" ----
    // The server renders one row per link that states part of the passage; the
    // editor ticks the ones that together state all of it and says what each
    // states. The body carries the parts in the order they are ticked and one
    // conjunct per part, c1..cN, which is the shape the route checks.
    Array.prototype.forEach.call(article.querySelectorAll(".articles-bundle-new"), function (wrap) {
      var open = wrap.querySelector(".articles-tag-open");
      var form = wrap.querySelector(".articles-bundle-form");
      if (!open || !form) return;
      var msg = form.querySelector(".articles-tag-msg");
      var cancel = form.querySelector(".articles-tag-cancel");
      var show = function (on) {
        form.hidden = !on;
        open.setAttribute("aria-expanded", on ? "true" : "false");
        if (on) {
          agreementInForm(form);
          var first = form.querySelector("input, select");
          if (first) first.focus();
        } else {
          releaseAgreement(form);
          open.focus();
        }
      };
      open.addEventListener("click", function () { show(form.hidden); });
      if (cancel) cancel.addEventListener("click", function () { show(false); });
      form.addEventListener("keydown", function (e) { if (e.key === "Escape") show(false); });
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        var parts = [];
        var conjuncts = [];
        var incomplete = false;
        Array.prototype.forEach.call(form.querySelectorAll(".articles-bundle-parts > li"), function (row) {
          var box = row.querySelector('input[type="checkbox"]');
          var clause = row.querySelector('input[type="text"]');
          if (!box || !box.checked) return;
          var said = clause ? clause.value.trim() : "";
          if (!said) { incomplete = true; return; }
          parts.push(box.value);
          conjuncts.push({ id: "c" + (conjuncts.length + 1), text: said, part: box.value });
        });
        // A ticked link with no clause is the commoner mistake, and it also
        // makes the count look short, so it is the message that comes first.
        if (incomplete) {
          if (msg) msg.textContent = "Say what each ticked link states.";
          return;
        }
        if (parts.length < 2) {
          if (msg) msg.textContent = "Tick at least two links that together state this passage.";
          return;
        }
        if (parts.length > 5) {
          if (msg) msg.textContent = "A bundle names at most five parts.";
          return;
        }
        postTag("/api/articles/coverage", {
          pageid: pageid,
          campaign: campaign,
          passage_key: wrap.getAttribute("data-passage-key"),
          parts: parts,
          conjuncts: conjuncts,
          relation: form.querySelector('[name="relation"]').value
        }, msg, form.querySelectorAll("button"));
      });
    });

    // Withdrawing a bundle and putting it back, with the reason a withdrawal needs.
    Array.prototype.forEach.call(article.querySelectorAll(".articles-tag-actions[data-bundle-key]"), function (box) {
      var msg = box.querySelector(".articles-tag-msg");
      var buttons = box.querySelectorAll("button");
      var key = box.getAttribute("data-bundle-key");
      var version = Number(box.getAttribute("data-version")) || 0;
      var url = "/api/articles/coverage/" + encodeURIComponent(key) + "/state";
      var closeForm = function () {
        var open = box.parentNode.querySelector(".articles-card-form");
        if (open) {
          var opener = box.querySelector('[aria-expanded="true"]');
          releaseAgreement(open);
          open.remove();
          // Focus goes back to the button that opened the form, not to the page.
          if (opener && open.contains(document.activeElement) === false && document.activeElement === document.body) opener.focus();
        }
        Array.prototype.forEach.call(buttons, function (b) { b.setAttribute("aria-expanded", "false"); });
      };
      var openForm = function (button) {
        if (box.parentNode.querySelector(".articles-card-form")) { closeForm(); return; }
        var form = el("form", "articles-card-form");
        var field = document.createElement("textarea");
        field.maxLength = 500;
        field.rows = 2;
        field.id = "bundlefield-" + key.slice(0, 12);
        var label = el("label", null, "Why do these parts not state the passage? (required, at most 500 characters)");
        label.setAttribute("for", field.id);
        var submit = el("button", "articles-tag-btn is-primary", "Withdraw this");
        submit.type = "submit";
        var cancel = el("button", "articles-tag-btn", "Cancel");
        cancel.type = "button";
        cancel.addEventListener("click", closeForm);
        var row = el("div", "articles-tag-buttons");
        row.appendChild(submit);
        row.appendChild(cancel);
        form.appendChild(label);
        form.appendChild(field);
        form.appendChild(row);
        form.addEventListener("keydown", function (e) { if (e.key === "Escape") closeForm(); });
        form.addEventListener("submit", function (e) {
          e.preventDefault();
          var reason = field.value.trim();
          if (!reason) { if (msg) msg.textContent = "Say why these parts do not state it."; return; }
          postTag(url, {
            pageid: pageid, campaign: campaign, state: "removed", reason: reason, base_version: version
          }, msg, form.querySelectorAll("button"));
        });
        box.parentNode.appendChild(form);
        agreementInForm(form);
        button.setAttribute("aria-expanded", "true");
        field.focus();
      };
      Array.prototype.forEach.call(buttons, function (button) {
        var action = button.getAttribute("data-action");
        button.addEventListener("click", function () {
          if (action === "bundle-restore") {
            postTag(url, { pageid: pageid, campaign: campaign, state: "live", base_version: version }, msg, buttons);
          } else if (action === "bundle-withdraw") {
            openForm(button);
          }
        });
      });
    });
  }

  // ---- dashboard: live article filter ----
  var dashboard = document.getElementById("articles-dashboard");
  var table = document.getElementById("articles-list");
  var input = document.getElementById("articles-q");
  if (dashboard && table && input) {
    var tbody = table.querySelector("tbody");
    var count = document.getElementById("articles-count");
    var total = Number(table.getAttribute("data-total")) || 0;
    var shards = (table.getAttribute("data-shards") || "").split(/\s+/).filter(Boolean);
    var universeLibraries = Number(table.getAttribute("data-universe-libraries")) || 0;
    // The statuses a CHECK can give a passage: one with no status yet is in no column and no
    // count, and a statement no library has been searched for takes no share of the bar, as
    // the server-rendered rows have it (articles-render.ts CHECKED_STATUSES).
    var STATUSES = ["formalized", "statement_only", "partial", "not_formalized"];
    var libraryNames = {};
    try { libraryNames = JSON.parse(table.getAttribute("data-library-names") || "{}") || {}; } catch (e) { libraryNames = {}; }
    // As many rows as the server sends (articles.ts MAX_DASHBOARD_ROWS).
    var LIMIT = 6000;
    var all = null;
    var loading = false;

    // The server's foldTitle (articles-render.ts), step for step.
    var fold = function (s) {
      s = String(s);
      try { s = s.normalize("NFKD").replace(/[\u0300-\u036f]/g, ""); } catch (e) { /* old engines */ }
      return s.toLowerCase()
        .replace(/[\u2010-\u2015\u2212]/g, "-").replace(/[\u2018\u2019\u02bc]/g, "'").replace(/\u266f/g, "#")
        .replace(/\u0142/g, "l").replace(/\u00f8/g, "o").replace(/\u00df/g, "ss");
    };
    var titleKey = function (t) {
      return String(t).normalize("NFC").replace(/[ \t\n\r\f\v\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000_]+/g, " ").replace(/^ +| +$/g, "");
    };
    // One row's coverage bar, the same element the server renders: a segment per status,
    // each its share of the width, and the whole bar one image with the counts as its name.
    var barFor = function (entry) {
      var total = 0;
      STATUSES.forEach(function (s) { total += Number(entry[s]) || 0; });
      var notChecked = Number(entry.not_checked) || 0;
      if (!total) {
        // Nothing checked: the empty track, named for what is waiting (articles-render.ts
        // emptyStatusBar), not a bar that failed to draw.
        if (!notChecked) return el("span", "articles-muted", "no status yet");
        var empty = el("div", "articles-bar is-empty");
        empty.setAttribute("role", "img");
        empty.setAttribute("aria-label", notChecked + (notChecked === 1 ? " statement" : " statements") + ": none checked yet");
        return empty;
      }
      var bar = el("div", "articles-bar");
      var words = [];
      // The bar is over the CHECKED passages; its name says so where some are not.
      var noun = notChecked ? " checked passage" : " passage";
      STATUSES.forEach(function (s) {
        var n = Number(entry[s]) || 0;
        // The name gives all four counts, zeros too: no count words sit beside the bar.
        words.push(n + " " + statusPlural(s));
        if (!n) return;
        var seg = el("span", "articles-seg");
        seg.setAttribute("data-status", s);
        seg.style.width = ((n / total) * 100).toFixed(2) + "%";
        seg.setAttribute("title", n + " " + statusPlural(s));
        bar.appendChild(seg);
      });
      bar.setAttribute("role", "img");
      bar.setAttribute("aria-label", total + noun + (total === 1 ? ": " : "s: ") + words.join(", ") +
        (notChecked ? "; " + notChecked + " " + statusPlural("not_checked") : ""));
      return bar;
    };
    // Beside the bar: the one figure the server renders (articles-render.ts formalizedShare),
    // the share of the checked passages that is formalized; none when nothing is checked.
    var shareFor = function (entry, checked) {
      if (checked <= 0) return null;
      var n = Number(entry.formalized) || 0;
      var pct = el("span", "articles-pct", Math.round((100 * n) / checked) + "%");
      pct.setAttribute("title", n + " of " + checked + (checked === 1 ? " checked passage" : " checked passages") + " formalized");
      return pct;
    };
    // The row's counts in words, shown on focus, tap or hover (articles-render.ts countsTip):
    // only the statuses the row has, then the statements waiting; aria-hidden, as the bar's
    // name says it all.
    var tipFor = function (entry, notChecked) {
      var parts = [];
      STATUSES.forEach(function (s) {
        var n = Number(entry[s]) || 0;
        if (n) parts.push(n + " " + statusPlural(s));
      });
      if (notChecked) parts.push(notChecked + " " + statusPlural("not_checked"));
      if (!parts.length) return null;
      var tip = el("span", "articles-cov-tip", parts.join(" \u00b7 "));
      tip.setAttribute("aria-hidden", "true");
      return tip;
    };
    var rowFor = function (entry) {
      var tr = el("tr");
      var shown = Math.max(0, (Number(entry.passages) || 0) - (Number(entry.unresolved) || 0));
      var notChecked = Number(entry.not_checked) || 0;
      var checked = Math.max(0, shown - notChecked);
      var ids = Array.isArray(entry.libraries) ? entry.libraries : [];
      tr.setAttribute("data-title", fold(entry.title));
      tr.setAttribute("data-passages", String(checked));
      tr.setAttribute("data-formalized", String(Number(entry.formalized) || 0));
      if (notChecked) tr.setAttribute("data-not-checked", String(notChecked));
      tr.setAttribute("data-libraries", String(ids.length));
      tr.setAttribute("data-importance", String(entry.importance || ""));
      // The statuses the article has at least one passage of, which the list's chips
      // filter on — the same attribute the server writes (articles-render.ts listRow).
      var has = [];
      STATUSES.forEach(function (s) { if ((Number(entry[s]) || 0) > 0) has.push(s); });
      if (notChecked > 0) has.push("not_checked");
      tr.setAttribute("data-has", has.join(" "));
      var th = el("th");
      th.setAttribute("scope", "row");
      var a = el("a", null, entry.title);
      a.href = "/articles/" + entry.pageid + "/" + encodeURIComponent(titleKey(entry.title).replace(/ /g, "_"));
      th.appendChild(a);
      // The Passages and Libraries figures as one line under the name, which a phone shows in
      // place of those two columns (articles-render.ts rowSubline).
      var sub = el("span", "articles-row-sub");
      sub.appendChild(document.createTextNode(checked === 0 && notChecked > 0
        ? notChecked + (notChecked === 1 ? " statement" : " statements")
        : notChecked > 0 ? checked + " of " + shown + " passages checked"
          : checked + (checked === 1 ? " passage" : " passages")));
      var libWords = null;
      if (ids.length) {
        libWords = el("span", null, ids.length + (ids.length === 1 ? " library" : " libraries"));
        libWords.setAttribute("title", ids.map(function (id) {
          return Object.prototype.hasOwnProperty.call(libraryNames, id) ? libraryNames[id] : id;
        }).join(", "));
      } else if (checked === 0 && notChecked > 0) {
        libWords = document.createTextNode("not searched yet");
      } else if (checked > 0) {
        libWords = document.createTextNode("in no library (" + universeLibraries + " searched)");
      }
      if (libWords) {
        sub.appendChild(document.createTextNode(" \u00b7 "));
        sub.appendChild(libWords);
      }
      th.appendChild(sub);
      tr.appendChild(th);
      var cov = el("td", "articles-cov");
      cov.setAttribute("tabindex", "-1");
      var line = el("div", "articles-cov-line");
      line.appendChild(barFor(entry));
      var share = shareFor(entry, checked);
      if (share) line.appendChild(share);
      var tip = tipFor(entry, notChecked);
      if (tip) line.appendChild(tip);
      cov.appendChild(line);
      tr.appendChild(cov);
      tr.appendChild(el("td", "num", notChecked ? checked + " of " + shown + " checked" : checked));
      var libs = el("td", "num");
      if (!ids.length) {
        // The server's words (articles-render.ts emptyLibraryCell). Neither "none" alone nor "0 of
        // 48 searched": both read as "nothing was searched", the opposite of what the reader says.
        // An article with no passage with a status yet claims neither.
        if (checked === 0 && notChecked === 0) {
          var nothing = el("span", "articles-muted", "—");
          nothing.setAttribute("title", "This article has no passage with a status yet");
          libs.appendChild(nothing);
        } else if (checked === 0) {
          libs.appendChild(el("span", "articles-muted", "not searched yet"));
        } else {
          var searched = el("span", "articles-muted", "none (" + universeLibraries + " searched)");
          searched.setAttribute("title", "Every library of the set was searched and none states a passage of this article");
          libs.appendChild(searched);
        }
      } else {
        var names = ids.map(function (id) {
          return Object.prototype.hasOwnProperty.call(libraryNames, id) ? libraryNames[id] : id;
        });
        var cell = el("span", null, ids.length + (ids.length === 1 ? " library" : " libraries"));
        cell.setAttribute("title", names.join(", "));
        libs.appendChild(cell);
      }
      tr.appendChild(libs);
      return tr;
    };
    var loadAll = function (then) {
      if (all || loading) { if (all) then(); return; }
      loading = true;
      Promise.all(shards.map(function (s) {
        return fetch("/api/articles/index/" + encodeURIComponent(s), { credentials: "same-origin" })
          .then(function (r) { return r.ok ? r.json() : null; });
      })).then(function (parts) {
        all = [];
        parts.forEach(function (part) {
          if (!part || !Array.isArray(part.fields) || !Array.isArray(part.articles)) return;
          part.articles.forEach(function (row) {
            var entry = {};
            part.fields.forEach(function (name, i) { entry[name] = row[i]; });
            entry.key = fold(entry.title);
            all.push(entry);
          });
        });
        all.sort(function (a, b) {
          if (a.key !== b.key) return a.key < b.key ? -1 : 1;
          var ka = titleKey(a.title), kb = titleKey(b.title);
          return ka < kb ? -1 : ka > kb ? 1 : a.pageid - b.pageid;
        });
        loading = false;
        then();
      }).catch(function () { loading = false; });
    };
    // ---- sortable columns ----
    // Progressive enhancement: the server has already put the rows in title order and the
    // heads are plain words. With the script each head is a button, the row carries every
    // key as a data attribute, and the column in force says so with aria-sort.
    var heads = Array.prototype.slice.call(table.querySelectorAll("thead th[data-sort]"));
    var sortKey = "title";
    var sortDir = 1;
    var sortValue = function (tr, key) {
      if (key === "title") return tr.getAttribute("data-title") || "";
      if (key === "formalized") {
        var passages = Number(tr.getAttribute("data-passages")) || 0;
        // An article with nothing checked sorts below one that is 0% formalized.
        return passages ? (Number(tr.getAttribute("data-formalized")) || 0) / passages : -1;
      }
      return Number(tr.getAttribute("data-" + key)) || 0;
    };
    // The last row shown says so itself: its counts stand above its bar (articles.css).
    var last = null;
    var markLast = function () {
      var row = tbody.lastElementChild;
      while (row && row.hidden) row = row.previousElementSibling;
      if (row === last) return;
      if (last) last.classList.remove("is-last");
      if (row) row.classList.add("is-last");
      last = row;
    };
    var applySort = function () {
      var rows = Array.prototype.slice.call(tbody.querySelectorAll("tr"));
      rows.sort(function (a, b) {
        var va = sortValue(a, sortKey), vb = sortValue(b, sortKey);
        if (va < vb) return -sortDir;
        if (va > vb) return sortDir;
        var ta = a.getAttribute("data-title") || "", tb = b.getAttribute("data-title") || "";
        return ta < tb ? -1 : ta > tb ? 1 : 0;
      });
      rows.forEach(function (tr) { tbody.appendChild(tr); });
      heads.forEach(function (th) {
        var on = th.getAttribute("data-sort") === sortKey;
        // Every sortable head says it is sortable: aria-sort="none" and a muted "⇅" on
        // the columns not in force, the direction's arrow on the one that is. Before this
        // only the active column carried a mark, so sorting looked inert (the UX audit of
        // 2026-12-02, item 3 and quick win 1) and nobody found "sort by coverage".
        th.setAttribute("aria-sort", on ? (sortDir === 1 ? "ascending" : "descending") : "none");
        var mark = th.querySelector(".articles-sort-mark");
        if (mark) mark.textContent = on ? (sortDir === 1 ? "▲" : "▼") : "⇅";
      });
      markLast();
    };
    heads.forEach(function (th) {
      var key = th.getAttribute("data-sort");
      var button = el("button", "articles-sort", th.textContent);
      button.type = "button";
      button.setAttribute("title", th.getAttribute("data-sort-title") || "");
      var mark = el("span", "articles-sort-mark", "▲");
      mark.setAttribute("aria-hidden", "true");
      button.appendChild(mark);
      th.textContent = "";
      th.appendChild(button);
      button.addEventListener("click", function () {
        if (sortKey === key) sortDir = -sortDir;
        // A name reads best from A; a measure reads best from the most.
        else { sortKey = key; sortDir = key === "title" ? 1 : -1; }
        applySort();
        remember();
      });
    });

    // ---- the list's own filters (status and library) ----
    // Two facets, combined with AND, the same model an article page's chips use: a second
    // chip in a row replaces the first, and pressing a pressed chip clears its facet.
    // An entry matches a status chip when the article has at least one passage of it.
    var listChips = Array.prototype.slice.call(dashboard.querySelectorAll(".articles-chip[data-list]"));
    var listClear = document.getElementById("articles-list-clear");
    var active = { status: null, library: null };
    var statusesOf = function (tr) { return " " + (tr.getAttribute("data-has") || "") + " "; };
    var keep = function (has, libraries) {
      if (active.status && has.indexOf(" " + active.status + " ") === -1) return false;
      if (active.library === "some" && !(libraries > 0)) return false;
      if (active.library === "none" && libraries > 0) return false;
      return true;
    };
    var keepRow = function (tr) {
      return keep(statusesOf(tr), Number(tr.getAttribute("data-libraries")) || 0);
    };
    var keepEntry = function (e) {
      var has = " ";
      STATUSES.forEach(function (s) { if ((Number(e[s]) || 0) > 0) has += s + " "; });
      if ((Number(e.not_checked) || 0) > 0) has += "not_checked ";
      return keep(has, Array.isArray(e.libraries) ? e.libraries.length : 0);
    };
    // What the count line says a filter is showing, after the match figure.
    var facetWords = function () {
      var words = [];
      // An article matches with ONE such passage, so the words say so, as the chip's title
      // does: "not formalized" alone read as if the article were (the review of #239, F5).
      if (active.status) {
        var label = STATUS[active.status] && STATUS[active.status].label;
        words.push("with a passage that is " + (label ? String(label).toLowerCase() : statusPlural(active.status)));
      }
      if (active.library === "some") words.push("in a library");
      if (active.library === "none") words.push("with no library yet");
      return words.length ? " (" + words.join(", ") + ")" : "";
    };

    var render = function () {
      var q = fold(input.value.trim());
      var filtered = Boolean(q || active.status || active.library);
      var shown = 0, matched = 0, of = total;
      if (all) {
        of = all.length;
        var hits = all.filter(function (e) {
          return (!q || e.key.indexOf(q) !== -1) && keepEntry(e);
        });
        matched = hits.length;
        tbody.textContent = "";
        hits.slice(0, LIMIT).forEach(function (e) { tbody.appendChild(rowFor(e)); });
        shown = Math.min(matched, LIMIT);
        applySort();
      } else {
        var rows = Array.prototype.slice.call(tbody.querySelectorAll("tr"));
        rows.forEach(function (tr) {
          var ok = (!q || (tr.getAttribute("data-title") || "").indexOf(q) !== -1) && keepRow(tr);
          tr.hidden = !ok;
          if (ok) shown += 1;
        });
        markLast();
        matched = shown;
      }
      if (count) {
        count.textContent = (filtered
          ? matched + " of " + of + " articles match" + facetWords() + "."
          : of + " articles.") + (matched > shown ? " Showing the first " + shown + "." : "");
      }
      if (listClear) listClear.hidden = !filtered;
    };
    var filterNow = function () {
      // The server rendered every article: filter in place. Otherwise fetch the index
      // shards once and filter all of them.
      if (total > tbody.querySelectorAll("tr").length && shards.length) loadAll(render);
      else render();
    };
    // What is searched for, filtered and sorted by stays with the address: Back from an article finds the list as it was
    // left, also when the browser has dropped the page meanwhile (Chrome does after ten minutes). The words are
    // in the address itself, as when the form is sent, and the server answers them; the rest is beside it.
    var remember = function () {
      var q = input.value.trim();
      // Safari sets the box back to its first value when it brings the page back.
      input.defaultValue = q;
      try {
        history.replaceState({ status: active.status, library: active.library, sort: sortKey, dir: sortDir }, "",
          location.pathname + (q ? "?q=" + encodeURIComponent(q) : ""));
      } catch (e) { /* a sandboxed frame */ }
    };
    var press = function () {
      listChips.forEach(function (c) {
        var v = c.getAttribute("data-list"), i = v.indexOf(":");
        c.setAttribute("aria-pressed", active[v.slice(0, i)] === v.slice(i + 1) ? "true" : "false");
      });
    };
    var left = history.state || {};
    heads.forEach(function (th) {
      if (th.getAttribute("data-sort") !== left.sort) return;
      sortKey = left.sort;
      sortDir = left.dir === -1 ? -1 : 1;
    });
    if (heads.length) applySort();
    listChips.forEach(function (chip) {
      var v = chip.getAttribute("data-list"), i = v.indexOf(":"), kind = v.slice(0, i);
      if ((kind === "status" || kind === "library") && left[kind] === v.slice(i + 1)) active[kind] = left[kind];
    });
    if (active.status || active.library) { press(); filterNow(); }
    // Words in the address the server has answered already; the way back to the whole list belongs to them too.
    else if (listClear && input.value.trim()) listClear.hidden = false;
    listChips.forEach(function (chip) {
      chip.addEventListener("click", function () {
        var value = chip.getAttribute("data-list"), cut = value.indexOf(":");
        var kind = value.slice(0, cut), id = value.slice(cut + 1);
        if (kind !== "status" && kind !== "library") return;
        active[kind] = active[kind] === id ? null : id;
        press();
        filterNow();
        remember();
      });
    });
    if (listClear) listClear.addEventListener("click", function () {
      active.status = null;
      active.library = null;
      input.value = "";
      press();
      filterNow();
      remember();
      input.focus();
    });
    var timer = null;
    input.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(function () { filterNow(); remember(); }, 120);
    });
  }
})();
