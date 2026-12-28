// Articles-plane reader (docs/ARTICLES.md, "Reader"): the behaviour of an article page
// that shows the pinned revision itself. The server renders everything this needs:
//   - the revision, each passage's text in <mark class="atl" data-p="<hex>" data-status>,
//     the first mark of each passage with id="p-<hex>" (so #p-<hex> works without this);
//   - the panel: an index of the passages, and one hidden <section id="atlr-pp-<hex>"> per
//     passage holding exactly the card list's block (its Confirm / Report are articles.js's).
// This script keeps the panel on the section of the article in view while nothing is selected
// (its name, its counts and its rows, and the address #<heading>), and selects a passage (click,
// tap, Enter or Space on a highlight, a row of the
// index, the stepper, the left and right arrow keys, a #p-<hex> link), shows its section in the panel, outlines
// its highlight with a bar in the margin, filters by status (the first row of the filter fold),
// by library and by prominence (the fold beside it), hides and shows the panel itself and
// remembers which, peeks on hover, and on a phone turns the panel into a bottom sheet. It
// also draws the revision's MathML the way Wikipedia does where MathML Core leaves
// something out (fixMath), and shows a passage's formulas in the panel as the text has them where
// the store's quote cannot (rowAsInText).
//
// XSS: it reads data attributes and writes with textContent, setAttribute, style, classList,
// MathML elements it creates itself and copies of the revision's own nodes; nothing is parsed as HTML.

(function () {
  "use strict";

  // ---- the card list of an article with a reader: the switch keeps the passage ----
  var toArticle = document.getElementById("atlr-to-article");
  if (toArticle && !document.getElementById("articles-reader")) {
    var keepHash = function () {
      var m = /^#p-([0-9a-f]{8,16})$/.exec(location.hash);
      toArticle.setAttribute("href", toArticle.getAttribute("href").split("#")[0] + (m ? m[0] : ""));
    };
    keepHash();
    window.addEventListener("hashchange", keepHash);
    return;
  }

  var root = document.getElementById("articles-reader");
  var art = document.getElementById("atlr-article");
  var panel = document.getElementById("atlr-panel");
  var slot = document.getElementById("articles-article");
  if (!root || !art || !panel || !slot) return;
  var html = document.documentElement;
  html.classList.add("atlr-js");

  var index = document.getElementById("atlr-index");
  var nav = document.getElementById("atlr-nav");
  var pos = document.getElementById("atlr-pos");
  var prevBtn = document.getElementById("atlr-prev");
  var nextBtn = document.getElementById("atlr-next");
  var backBtn = document.getElementById("atlr-back");
  var closeBtn = document.getElementById("atlr-close");
  var fab = document.getElementById("atlr-fab");
  var peek = document.getElementById("atlr-peek");
  var mbar = document.getElementById("atlr-mbar");
  var missing = document.getElementById("atlr-missing");
  var toCards = document.getElementById("atlr-to-cards");
  var filterText = document.getElementById("atlr-filter-text");
  var clearBtn = document.getElementById("atlr-clear");
  // What this page calls its passages: "statements" on a page nothing has checked
  // (articles-render.ts filterNote writes data-noun only there).
  var noteBox = document.querySelector(".articles-filter-note");
  var noun = (noteBox && noteBox.getAttribute("data-noun")) || "passages";
  var header = document.querySelector(".wl-header");
  var ctx = document.querySelector(".wl-ctx");
  var self = root.getAttribute("data-self") || location.pathname;

  // The statuses a passage can be shown with. A passage with no status is set aside by the page and
  // never reaches the panel; a section without one of these is ignored, never labelled.
  // not_checked is phase 1's: the statement was cut and no library has been searched for it.
  // The glyph and the word of each are the server's own, read from <body data-wl-status>
  // (articles-render.ts STATUS_DATA), so this script and the HTML around it cannot say
  // different things about one status; they are two readings of one table. A page without
  // the attribute keeps the five statuses and loses only their glyphs.
  var STATUS_IDS = ["formalized", "statement_only", "partial", "not_formalized", "not_checked"];
  var STATUS = (function () {
    var data = {};
    try { data = JSON.parse((document.body && document.body.getAttribute("data-wl-status")) || "{}") || {}; }
    catch (e) { data = {}; }
    var out = {};
    STATUS_IDS.forEach(function (s) {
      var d = data[s] && typeof data[s] === "object" ? data[s] : {};
      out[s] = [typeof d.icon === "string" ? d.icon : "", d.label ? String(d.label) : s.replace(/_/g, " ")];
    });
    return out;
  })();
  var phone = window.matchMedia ? window.matchMedia("(max-width: 999px)") : { matches: false };
  var finePointer = window.matchMedia ? window.matchMedia("(hover: hover) and (pointer: fine)") : { matches: true };
  var calm = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : { matches: false };

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function each(list, fn) { Array.prototype.forEach.call(list, fn); }
  // Only Safari's engine has this event: its MathML leaves out what the others do not (fixSafariMath).
  var safari = "GestureEvent" in window;

  // ---- the revision's MathML, drawn as Wikipedia draws it ----
  // Wikipedia's MathML uses parts of MathML that MathML Core, and so Chromium, leaves out:
  // mathvariant beyond "normal" (\mathbb{R} would read R), named spaces (\, would be no space),
  // the table attributes (aligned rows would not line up on =, a cases brace would sit beside
  // padded cells) and menclose; and Chromium gives the function application after \sin, \log
  // or \exp no space, so "sin x" would read "sinx". This pass rewrites the formulas in place, in
  // the page only, after the builder has proved the served HTML: a double-struck R becomes
  // U+211D and so on, each named space its length, each table cell its alignment and padding,
  // and the operator names get TeX's thin space. The TeX annotation is untouched.
  // Wikipedia's newer format, in which the math element is itself .mwe-math-element, writes its
  // letters and spaces out and names its tables' alignment by class (articles-reader.css draws
  // those); its operators, bars, primes and negative spaces still need this pass.
  // The MathML namespace is read off the page (the script names no URL).
  var MATHML_NS = (art.querySelector("math") || {}).namespaceURI;
  var THIN = "0.1667em";
  // Mathematical Alphanumeric Symbols: [A, a, 0, Greek capital Alpha] per variant (0: none).
  var VARIANT = {
    "bold": [0x1D400, 0x1D41A, 0x1D7CE, 0x1D6A8], "italic": [0x1D434, 0x1D44E, 0, 0x1D6E2],
    "bold-italic": [0x1D468, 0x1D482, 0, 0x1D71C], "script": [0x1D49C, 0x1D4B6, 0, 0],
    "bold-script": [0x1D4D0, 0x1D4EA, 0, 0], "fraktur": [0x1D504, 0x1D51E, 0, 0],
    "double-struck": [0x1D538, 0x1D552, 0x1D7D8, 0], "bold-fraktur": [0x1D56C, 0x1D586, 0, 0],
    "sans-serif": [0x1D5A0, 0x1D5BA, 0x1D7E2, 0], "bold-sans-serif": [0x1D5D4, 0x1D5EE, 0x1D7EC, 0x1D756],
    "sans-serif-italic": [0x1D608, 0x1D622, 0, 0], "sans-serif-bold-italic": [0x1D63C, 0x1D656, 0, 0x1D790],
    "monospace": [0x1D670, 0x1D68A, 0x1D7F6, 0]
  };
  // The letters Unicode had already encoded (Letterlike Symbols), which the block leaves out.
  var VARIANT_HOLES = {
    "italic": { h: 0x210E },
    "script": { B: 0x212C, E: 0x2130, F: 0x2131, H: 0x210B, I: 0x2110, L: 0x2112, M: 0x2133, R: 0x211B, e: 0x212F, g: 0x210A, o: 0x2134 },
    "fraktur": { C: 0x212D, H: 0x210C, I: 0x2111, R: 0x211C, Z: 0x2128 },
    "double-struck": { C: 0x2102, H: 0x210D, N: 0x2115, P: 0x2119, Q: 0x211A, R: 0x211D, Z: 0x2124 }
  };
  var GREEK_TAIL = { 0x2207: 25, 0x2202: 51, 0x03F5: 52, 0x03D1: 53, 0x03F0: 54, 0x03D5: 55, 0x03F1: 56, 0x03D6: 57, 0x03F4: 17 };
  function greekIndex(c) {
    if (c >= 0x391 && c <= 0x3A9 && c !== 0x3A2) return c - 0x391;
    if (c >= 0x3B1 && c <= 0x3C9) return 26 + c - 0x3B1;
    return GREEK_TAIL[c] === undefined ? -1 : GREEK_TAIL[c];
  }
  function variantText(s, v) {
    var base = VARIANT[v];
    if (!base) return null;
    var holes = VARIANT_HOLES[v] || {};
    var out = "", changed = false;
    for (var i = 0; i < s.length; i++) {
      var ch = s.charAt(i), c = s.charCodeAt(i), code = 0, g;
      if (holes[ch]) code = holes[ch];
      else if (c >= 65 && c <= 90) code = base[0] + c - 65;
      else if (c >= 97 && c <= 122) code = base[1] + c - 97;
      else if (c >= 48 && c <= 57) code = base[2] ? base[2] + c - 48 : 0;
      else if (base[3] && (g = greekIndex(c)) >= 0) code = base[3] + g;
      if (code) { out += String.fromCodePoint(code); changed = true; } else out += ch;
    }
    return changed ? out : null;
  }
  var NAMED_SPACE = { veryverythinmathspace: 1, verythinmathspace: 2, thinmathspace: 3, mediummathspace: 4,
    thickmathspace: 5, verythickmathspace: 6, veryverythickmathspace: 7 };
  function mathLength(v) {
    v = (v || "").trim();
    var m = /^(negative)?([a-z]+mathspace)$/.exec(v);
    if (m && NAMED_SPACE[m[2]]) return (m[1] ? "-" : "") + (NAMED_SPACE[m[2]] / 18).toFixed(4) + "em";
    if (/^[-+]?(\d+\.?\d*|\.\d+)$/.test(v)) return Number(v) === 0 ? "0px" : null;
    return /^-?(\d+\.?\d*|\.\d+)(em|ex|px|pt|pc|in|cm|mm|%)$/.test(v) ? v : null;
  }
  function words(v) { return (v || "").trim().split(/\s+/).filter(Boolean); }
  function nth(list, i) { return list.length ? list[Math.min(i, list.length - 1)] : null; }
  function kids(node, name) {
    return Array.prototype.filter.call(node.children, function (k) { return k.localName === name; });
  }
  var OPENS = "([{|\u2016\u27e8\u2308\u230a\u27e6\u2329";
  var CLOSES = ")]}|\u2016\u27e9\u2309\u230b\u27e7\u232a";
  // The first (or last) token a MathML element starts (or ends) with.
  function edgeToken(node, first) {
    while (node && node.firstElementChild && !/^(mi|mn|mo|mtext|ms|mspace)$/.test(node.localName)) {
      node = first ? node.firstElementChild : node.lastElementChild;
    }
    return node;
  }
  // What a term ends with, for a sign after it: an accent, an index or a condition is no part of that, and a
  // fraction, a root or a table is a whole.
  function endToken(node) {
    while (node && node.firstElementChild && /^m(row|style|padded|sub|sup|subsup|under|over|underover)$/.test(node.localName)) {
      node = /^m(row|style|padded)$/.test(node.localName) ? node.lastElementChild : node.firstElementChild;
    }
    return node;
  }
  // What follows an element on its line, past the end of the rows that end with it.
  function after(node) {
    while (!node.nextElementSibling && /^m(row|style)$/.test(node.parentNode.localName)) node = node.parentNode;
    return /^m(row|style|td|ath)$/.test(node.parentNode.localName) ? node.nextElementSibling : null;
  }
  function inside(node) {
    while (node && node.firstElementChild && /^m(row|style)$/.test(node.localName)) node = node.firstElementChild;
    return node;
  }
  function thinSpace(before) {
    var space = document.createElementNS(MATHML_NS, "mspace");
    space.setAttribute("width", THIN);
    before.parentNode.insertBefore(space, before);
  }
  function fixMath() {
    each(art.querySelectorAll("mi[mathvariant], mn[mathvariant]"), function (token) {
      var v = token.getAttribute("mathvariant");
      if (v === "normal" || token.firstElementChild) return;
      var shown = variantText(token.textContent, v);
      if (shown !== null) token.textContent = shown;
    });
    each(art.querySelectorAll("math [width], math [lspace], math [rspace], math [height], math [depth]"), function (node) {
      ["width", "lspace", "rspace", "height", "depth"].forEach(function (name) {
        var v = node.getAttribute(name);
        var back = node.localName === "mspace" && name === "width" && /^\s*-/.test(v || "");
        if (!v || !(back || /mathspace/.test(v))) return;
        var length = mathLength(v);
        if (length === null) return;
        // MathML Core gives mspace no negative width: \! pulls its neighbours together by a margin. Before a
        // bracket or a colon it takes back a space that only TeX sets there: P would run into its bracket.
        if (node.localName === "mspace" && name === "width" && length.charAt(0) === "-") {
          var next = inside(after(node)), before = edgeToken(node.previousElementSibling, false);
          node.setAttribute("width", "0px");
          if (!(next && next.localName === "mo" && (OPENS + ":").indexOf(next.textContent.trim()) !== -1) ||
            before && before.localName === "mo" && OPENS.indexOf(before.textContent.trim()) !== -1) node.style.marginInlineEnd = length;
        } else {
          node.setAttribute(name, length);
        }
      });
    });
    each(art.querySelectorAll("mo"), function (mo) {
      if (mo.textContent.trim() !== "\u2061") return;
      // \sin x: a thin space between the name and its argument, none before a bracket.
      var next = mo.nextElementSibling, head = next && edgeToken(next, true);
      if (next && !(head && head.localName === "mo" && OPENS.indexOf(head.textContent.trim()) !== -1)) {
        mo.setAttribute("lspace", "0px");
        mo.setAttribute("rspace", THIN);
      }
      // x \sin y: a thin space before the name too, unless an operator or an opening bracket gives one.
      var name = mo.previousElementSibling, before = name && name.previousElementSibling;
      if (!before || before.localName === "mspace") return;
      var tail = edgeToken(before, false);
      if (tail && tail.localName === "mo" && CLOSES.indexOf(tail.textContent.trim()) === -1) return;
      thinSpace(name);
    });
    // An operator with a condition under it is followed by a thin space, none before a bracket. A name has none in
    // any browser (M-lim F), and in Safari a sum has none either once something stands under it: "i = 1" ran into
    // the denominator beside it, and the conditions of max and min into one another.
    each(art.querySelectorAll("munder, munderover"), function (node) {
      var base = node.firstElementChild, next = after(node), first = inside(next);
      if (!base) return;
      // The class stands on the name, or on the row around the name and what is under it (lim over an arrow).
      var named = [base, node.parentNode].some(function (at) { return at.getAttribute("data-mjx-texclass") === "OP"; }) && inside(base).localName !== "mo";
      if (!first || first.localName === "mspace" || !(named || safari && inside(base).localName === "mo")) return;
      if (first.localName !== "mo" || /^([|\u2016\u220f\u2211\u222b]|\p{L}+)$/u.test(first.textContent.trim())) thinSpace(next);
    });
    // TeX's ordinary symbols, which MathML Core spaces as operators: a lone operator braced as an
    // ordinary atom ({/} in SU(2)/Z_2), a bare | (|\Psi\rangle), and a sign after an opening
    // bracket, a comma or another operator (\{+1,-1\}).
    each(art.querySelectorAll("mo"), function (mo) {
      var t = mo.textContent.trim(), parent = mo.parentNode;
      // The word "mod" is braced as well, and brings its space along.
      var ord = parent && parent.localName === "mrow" && parent.children.length === 1 && !(parseFloat(mo.getAttribute("lspace")) > 0) &&
        (parent.getAttribute("data-mjx-texclass") === "ORD" || / MJX-TeXAtom-ORD /.test(" " + parent.getAttribute("class") + " "));
      var bar = (t === "|" || t === "\u2016") && (mo.getAttribute("fence") === "false" ||
        (mo.getAttribute("stretchy") === "false" && !mo.hasAttribute("fence") && !mo.hasAttribute("lspace") && !mo.hasAttribute("data-mjx-texclass")));
      var sign = false;
      if (/^[+\u2212\u00b1\u2213-]$/.test(t)) {
        // After dots, a prime or a factorial it joins two terms, as it does after a letter.
        var tail = endToken(mo.previousElementSibling), tt = tail && tail.textContent.trim();
        sign = !!(tail && tail.localName === "mo" && tt !== "\u2061" && CLOSES.indexOf(tt) === -1 && !/^[\u2032-\u2034!.\u2026\u22ee-\u22f1]$/.test(tt));
      }
      if (ord || bar || sign) {
        mo.setAttribute("lspace", "0px");
        mo.setAttribute("rspace", "0px");
      }
    });
    // f': TeX writes the prime as a superscript; the font's prime is already raised, so Chromium
    // (which does not apply the font's script variant) would raise it twice. It goes on the line.
    each(art.querySelectorAll("msup"), function (sup) {
      var base = sup.firstElementChild, script = base && base.nextElementSibling;
      if (!script || script.nextElementSibling) return;
      var prime = script.localName === "mrow" && script.children.length === 1 ? script.firstElementChild : script;
      if (prime.localName !== "mo" || !/^[\u2032-\u2034\u2057]+$/.test(prime.textContent.trim())) return;
      var row = document.createElementNS(MATHML_NS, "mrow");
      prime.setAttribute("lspace", "0px");
      prime.setAttribute("rspace", "0px");
      sup.parentNode.insertBefore(row, sup);
      row.appendChild(base);
      row.appendChild(prime);
      sup.parentNode.removeChild(sup);
    });
    each(art.querySelectorAll("mtable"), function (table) {
      // A determinant's bar has no room of its own beside it, as a bracket has: |1 0| would read as 11 0.
      if (/^[|\u2016\u2223\u2225]$/.test(((table.previousElementSibling || {}).textContent || "").trim())) table.classList.add("atlr-barred");
      // The newer format's tables carry classes, and the row gaps of the TeX as padding: the stylesheet's.
      if (table.closest("math.mwe-math-element")) return;
      var align = words(table.getAttribute("columnalign"));
      var cs = words(table.getAttribute("columnspacing")).map(mathLength).filter(Boolean);
      var rs = words(table.getAttribute("rowspacing")).map(mathLength).filter(Boolean);
      var rowLines = words(table.getAttribute("rowlines")), colLines = words(table.getAttribute("columnlines"));
      if (!cs.length) cs = ["0.8em"];
      if (!rs.length) rs = ["1ex"];
      var rows = kids(table, "mtr");
      rows.forEach(function (row, i) {
        var cells = kids(row, "mtd");
        cells.forEach(function (cell, j) {
          var s = cell.style, a = nth(align, j);
          // Chromium moves a cell's formula only by the -webkit- values (articles-reader.css, mtd).
          if (a === "left" || a === "right" || a === "center") { s.textAlign = a; s.textAlign = "-webkit-" + a; }
          s.paddingTop = i === 0 ? "0px" : "calc(" + nth(rs, i - 1) + " / 2)";
          s.paddingBottom = i === rows.length - 1 ? "0px" : "calc(" + nth(rs, i) + " / 2)";
          s.paddingLeft = j === 0 ? "0px" : "calc(" + nth(cs, j - 1) + " / 2)";
          s.paddingRight = j === cells.length - 1 ? "0px" : "calc(" + nth(cs, j) + " / 2)";
          if (i < rows.length - 1 && /^(solid|dashed)$/.test(nth(rowLines, i) || "")) s.borderBottom = "0.06em " + nth(rowLines, i) + " currentColor";
          if (j < cells.length - 1 && /^(solid|dashed)$/.test(nth(colLines, j) || "")) s.borderRight = "0.06em " + nth(colLines, j) + " currentColor";
        });
      });
    });
  }

  // Whether an identifier begins with an upright letter: one named so, or one of an upright alphabet.
  function upright(mi) {
    var c = mi.textContent.trim().codePointAt(0);
    return mi.getAttribute("mathvariant") === "normal" || ["bold", "double-struck", "sans-serif", "bold-sans-serif", "monospace"].some(function (v) {
      return c >= VARIANT[v][0] && c < VARIANT[v][0] + 52;
    });
  }
  // The signs that stand over a letter, each as the mark that joins the letter before it.
  var JOINED = { "\u00af": "\u0304", "\u203e": "\u0304", "\u02c9": "\u0304", "^": "\u0302", "\u02c6": "\u0302", "\u0302": "\u0302",
    "~": "\u0303", "\u02dc": "\u0303", "\u223c": "\u0303", "\u0303": "\u0303", "\u02c7": "\u030c", "\u030c": "\u030c",
    "\u02d9": "\u0307", "\u0307": "\u0307", "\u00a8": "\u0308", "\u0308": "\u0308" };
  function alone(node) {
    while (node && node.children.length === 1 && /^m(row|style)$/.test(node.localName)) node = node.firstElementChild;
    return node;
  }
  // What Safari's engine leaves out besides: it stretches a bracket only where it stands directly in its row (a
  // binomial's stands in a row of its own); it sets a sign over a letter at the height of the letter's exponent,
  // where a bar reads as a minus sign, and a dot half a line above its letter; two fractions side by side touch, and read as one; the tenth of an em it
  // leaves behind every identifier pulls a word apart that is written letter by letter (C o n e); and it does not
  // paint a label whose box is less than nothing high. Of the marks it stretches (restretch), a bar over an
  // expression floats a line above it, but the low line, the same bar at the foot of its box, lies close; and a
  // tilde or a caron over a letter grows as wide as one over an expression, which says so of itself.
  function fixSafariMath() {
    each(art.querySelectorAll('mrow[data-mjx-texclass="OPEN"] > mo:only-child, mrow[data-mjx-texclass="CLOSE"] > mo:only-child'), function (mo) {
      mo.parentNode.parentNode.replaceChild(mo, mo.parentNode);
    });
    each(art.querySelectorAll("msup, msubsup"), function (node) { join(node.firstElementChild); });
    // The font has no bar between one line and 1.9 em high: beside two low rows Safari takes the lower one.
    each(art.querySelectorAll("mtable.atlr-barred"), function (table) {
      if (table.children.length > 1) [table.previousElementSibling, table.nextElementSibling].forEach(function (bar) {
        if (bar && bar.localName === "mo" && !bar.hasAttribute("minsize") && /^[|\u2016\u2223\u2225]$/.test(bar.textContent.trim())) bar.setAttribute("minsize", "1.9em");
      });
    });
    each(art.querySelectorAll("mover"), function (node) {
      if (art.contains(node) && node.lastElementChild && /^[\u02d9\u0307\u00a8\u0308]$/.test(node.lastElementChild.textContent.trim())) join(node);
    });
    // The letter and its sign as one word, which is set upright: so the slanted letter is written out.
    function join(base) {
      var letter = alone(base), signs = "";
      while (letter && letter.localName === "mover" && letter.lastElementChild.getAttribute("stretchy") !== "true") {
        var sign = JOINED[letter.lastElementChild.textContent.trim()];
        if (!sign) return;
        signs = sign + signs;
        letter = alone(letter.firstElementChild);
      }
      var shown = letter ? letter.textContent.trim() : "";
      if (!signs || !/^m(i|n|text)$/.test(letter.localName) || Array.from(shown).length !== 1) return;
      var word = document.createElementNS(MATHML_NS, "mi"), own = letter.getAttribute("mathvariant");
      word.setAttribute("mathvariant", "normal");
      // (A letter set as text, \textbf{x}, keeps its weight and is not slanted.)
      word.textContent = (variantText(shown, letter.localName !== "mi" ? own : own !== "normal" && "italic") || shown) + signs;
      base.parentNode.replaceChild(word, base);
    }
    // A bar or a hat over one letter floats a third of an em too high: only its ink is moved, no box. The keyboard's own
    // signs have their ink lower: its hat floats a tenth too high, its tilde not at all.
    each(art.querySelectorAll('mover > * + mo:last-child[stretchy="false"]'), function (mo) {
      var sign = mo.textContent.trim();
      if (Array.from(mo.previousElementSibling.textContent.trim()).length !== 1 || !JOINED[sign] || sign === "~") return;
      mo.style.position = "relative";
      mo.style.top = sign === "^" ? ".1em" : ".3em";
    });
    each(art.querySelectorAll("mfrac"), function (node) {
      var next = after(node);
      if (next && inside(next).localName === "mfrac") thinSpace(next);
    });
    each(art.querySelectorAll("mi + mi"), function (letter) {
      var before = letter.previousElementSibling;
      if (upright(before) && upright(letter)) before.style.paddingRight = "0";
    });
    each(art.querySelectorAll('mpadded[height^="-"]'), function (box) { box.removeAttribute("height"); });
    each(art.querySelectorAll('mover > mo:last-child:not([stretchy="false"])'), function (mo) {
      var sign = mo.textContent.trim();
      if (/^[\u00af\u203e\u02c9]$/.test(sign)) mo.textContent = "_";
      else if (/^[~\u02dc\u223c\u02c7]$/.test(sign) && !mo.hasAttribute("stretchy")) mo.setAttribute("stretchy", "false");
    });
  }

  // ---- the revision in the dark theme ----
  // Wikipedia's templates bring dark styles of their own, which wait for the class Wikipedia puts
  // on the root element. And a box, a row or a word to which the article itself gives a light
  // colour keeps it, so its text has to be dark there (atlr-lit); a picture larger than an icon,
  // often dark lines on nothing, stands on a light ground (atlr-lit-img) unless Wikipedia marks it
  // to be inverted, and so do the kinds of small ones that lost their lines (LINES, measured over all
  // that Wikipedia does not mark). A word the article writes in navy or maroon gets a lighter tone of its colour
  // (atlr-deep). What is light is read off the page, once, when the dark theme is first on. The site's
  // dark theme takes the ground of every cell of a data table away (style.css), also where the text
  // says what a colour means ("the residues are highlighted in yellow"): a cell keeps its own. (On a
  // heading of such a table the bgcolor attribute shows in no theme, here or on Wikipedia.)
  var lit = false;
  // Graphs in the polytopes' tables, and signs of stub notes and portals.
  var LINES = /-simplex_t|-cube_t|demicube|Demi(?:hex|pent)eract|entacross|Gosset_|duoprism|_verf|_cd\.|CDel_K6|_graph[._]|\/(?:Lebesgue_Icon|Associatividadecat|An_image_of_reduction|Number_theory_symbol|Directed|Encoder_Disc|Logic_portal|Approximate_arc|Numbers|Binary_tree|Ultimatum_Game|CTM_|Sites_interst|Unicode_0x|Octahedron\.svg)/;
  // Above this luminance dark ink reads better than light on a colour.
  var LIGHT = 0.18;
  function luminance(colour) {
    var m = /^rgba?\(([\d.]+), ([\d.]+), ([\d.]+)(?:, ([\d.]+))?\)$/.exec(colour);
    if (!m || (m[4] !== undefined && Number(m[4]) < 0.5)) return NaN;
    var c = [m[1], m[2], m[3]].map(function (v) {
      v = Number(v) / 255;
      return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  }
  function followTheme() {
    var dark = html.getAttribute("data-theme") === "dark";
    html.classList.toggle("skin-theme-clientpref-night", dark);
    if (!dark || lit) return;
    lit = true;
    var cells = Array.prototype.filter.call(art.querySelectorAll('td[style*="background"], th[style*="background"], td[bgcolor], table:not(.wikitable) th[bgcolor]'), function (cell) {
      var own = cell.style.backgroundColor || cell.style.background || cell.getAttribute("bgcolor");
      if (own) cell.style.setProperty("background-color", own, "important");
      return own;
    });
    // A light grey is shading, not a colour with a meaning: it takes this page's own tone, and white none, or
    // they would glare out of the dark page.
    cells.map(function (cell) {
      var c = (/^rgb\((\d+), (\d+), (\d+)\)$/.exec(getComputedStyle(cell).backgroundColor) || []).slice(1).map(Number);
      return c.length && Math.max.apply(null, c) - Math.min.apply(null, c) < 12 ? Math.min.apply(null, c) : 0;
    }).forEach(function (grey, i) {
      if (grey <= 128) return;
      cells[i].style.setProperty("background-color", cells[i].style.backgroundColor);
      if (grey < 240) cells[i].classList.add("atlr-shade");
    });
    each(art.querySelectorAll('[style*="background"], [bgcolor]'), function (box) {
      if (luminance(getComputedStyle(box).backgroundColor) > LIGHT) box.classList.add("atlr-lit");
    });
    each(art.querySelectorAll('[style*="color"], [mathcolor], font[color]'), function (word) {
      var own = getComputedStyle(word).color;
      if (!(luminance(own) < LIGHT) || word.closest(".atlr-lit")) return;
      word.style.setProperty("--atlr-own", own);
      word.classList.add("atlr-deep");
    });
    each(art.querySelectorAll("img"), function (img) {
      if (img.closest(".skin-invert, .skin-invert-image")) return;
      var wide = Number(img.getAttribute("width")), src = img.getAttribute("src") || "";
      if (wide > 60 || (wide > 20 && LINES.test(src))) img.classList.add("atlr-lit-img");
      // A Dynkin diagram is put together from pieces 6 to 9 px wide: inverted, as Wikipedia marks the Coxeter diagrams' own.
      else if (/\/Dyn2?-/.test(src)) img.classList.add("skin-invert");
    });
  }
  followTheme();
  if (typeof MutationObserver === "function") new MutationObserver(followTheme).observe(html, { attributes: true, attributeFilter: ["data-theme"] });

  // ---- the revision's own tables: a header cell with nothing in it ----
  // A pinned Wikipedia table often opens with a blank corner cell above the column of
  // row headings, which is a <th> a screen reader reads as an unnamed column (axe
  // empty-table-header; the UX audit of 2026-12-02, quick win 4). The revision's bytes
  // are the builder's and stay that way, so the name is added here, in the browser, and
  // says what the cell is rather than inventing a heading the article never wrote.
  each(art.querySelectorAll("th"), function (cell) {
    if (cell.textContent.trim() || cell.getAttribute("aria-label") || cell.getAttribute("aria-labelledby")) return;
    var row = cell.parentNode;
    var first = row && row.firstElementChild === cell;
    cell.setAttribute("aria-label", first ? "Row heading" : "Column heading");
  });

  // ---- the passages, in reading order ----
  var info = {};
  var order = [];
  each(slot.querySelectorAll("section.atlr-pp[data-p]"), function (section) {
    var hex = section.getAttribute("data-p");
    var prominence = section.getAttribute("data-prominence") || "";
    var status = section.getAttribute("data-status") || "";
    if (!Object.prototype.hasOwnProperty.call(STATUS, status)) return;
    info[hex] = {
      hex: hex, el: section, marks: [], row: null,
      status: status,
      libraries: " " + (section.getAttribute("data-libraries") || "") + " ",
      central: prominence === "subject" || prominence === "central",
      lead: section.getAttribute("data-lead") || "",
      leadLib: section.getAttribute("data-lead-lib") || "",
      more: Number(section.getAttribute("data-more")) || 0,
      rel: section.getAttribute("data-rel") || "",
      searched: section.getAttribute("data-searched") || "",
      first: section.getAttribute("data-first") || ""
    };
  });
  // A line that ends between two of its words is no space in the store's quote: "Scalene trianglep2 symmetry".
  var before = null, ended = false;
  each(art.querySelectorAll("mark.atl[data-p], br"), function (mark) {
    if (mark.localName === "br") { ended = true; return; }
    var p = info[mark.getAttribute("data-p")];
    if (!p) return;
    if (!p.marks.length) order.push(p);
    if (ended && before === p) p.broken = true;
    p.marks.push(mark);
    before = p;
    ended = false;
  });
  // A passage the revision leaves unmarked is in the panel only, after the others.
  each(slot.querySelectorAll("section.atlr-pp[data-p]"), function (section) {
    var p = info[section.getAttribute("data-p")];
    if (p && !p.marks.length) order.push(p);
  });
  order.forEach(function (p, i) { p.index = i; });
  each(index.querySelectorAll("a.atlr-row[data-p]"), function (row) {
    var p = info[row.getAttribute("data-p")];
    if (p) p.row = row;
  });

  // A highlight's accessible NAME is its own words -- the text the reader can see and a
  // speech-input user can say (WCAG 2.5.3, Label in Name; axe
  // label-content-name-mismatch). It used to be an aria-label that began with those
  // words and went on with the status, which is a name that contains text the button
  // does not show and, where the mark holds a formula, dropped text it does. So the
  // mark carries NO aria-label at all: the name falls out of its contents, and the
  // status sentence rides aria-describedby instead, read after the words
  // (the UX audit of 2026-12-02, B11). A passage of several marks is named by its first one, up
  // to its first link or formula ("Moreover, the number of"), which says little: there the
  // description begins with the passage's words, as its row in the list has them. A mark that
  // shows all of these itself is not read twice. A highlight that holds only a formula has no words
  // to be named by (no browser reads MathML into a name): it is named after the formula written in
  // a line.
  //
  // The descriptions live in one container outside the article, so the sentence is
  // never read twice by a screen reader going through the prose. A description target
  // may be display:none -- accname resolves it anyway -- and keeping it out of the flow
  // keeps the revision's own text exactly as the builder wrote it.
  var descBox = null;
  function describedBy(p, mark) {
    var st = STATUS[p.status], text = p.row && p.row.querySelector(".atlr-row-text");
    var words = st[1].toLowerCase(), said = p.marks.length > 1 && text && (text.getAttribute("title") || text.textContent).trim();
    if (said && plain(mark, true).indexOf(said.replace(/\s*\u2026$/, "")) === 0) said = "";
    if (said) words = said + (/[.!?\u2026]$/.test(said) ? " " : ". ") + words.charAt(0).toUpperCase() + words.slice(1);
    if (p.lead) words += ", " + (p.leadLib ? p.leadLib + " " : "") + p.lead + (p.more ? " (+" + p.more + ")" : "");
    if (!descBox) {
      descBox = document.createElement("div");
      descBox.id = "atlr-mark-desc";
      descBox.hidden = true;
      document.body.appendChild(descBox);
    }
    var id = "atlr-d-" + p.hex;
    var box = document.createElement("span");
    box.id = id;
    box.textContent = words;
    descBox.appendChild(box);
    mark.setAttribute("aria-describedby", id);
    if (mark.querySelector("math") && !/[\p{L}\p{N}]/u.test(inWords(mark, true))) mark.setAttribute("aria-label", plain(mark));
  }
  // One keyboard stop per passage: its first highlight that is not inside a link (a button
  // inside a link would be two controls in one). A passage whose every run is link text is
  // reached through the index.
  order.forEach(function (p) {
    if (!p.marks.length) return;
    p.marks[0].classList.add("atl-first");
    p.marks[p.marks.length - 1].classList.add("atl-last");
    for (var i = 0; i < p.marks.length; i++) {
      var mark = p.marks[i];
      if (!mark.closest("a")) {
        mark.setAttribute("tabindex", "0");
        mark.setAttribute("role", "button");
        p.stop = mark;
        break;
      }
    }
  });

  // In Wikipedia's newer format the math element is its own box. Safari scrolls no math element and gives
  // it the width of what is in it, so on a phone a long formula ran on past the article's edge, out of
  // reach. The box becomes a span around it, as in the older format.
  function boxMath() {
    each(art.querySelectorAll("math.mwe-math-element-block, math.mwe-math-element-inline"), function (math) {
      var kind = math.classList.contains("mwe-math-element-block") ? "mwe-math-element-block" : "mwe-math-element-inline";
      var box = document.createElement("span");
      box.className = "mwe-math-element " + kind;
      math.classList.remove(kind);
      math.parentNode.insertBefore(box, math);
      box.appendChild(math);
    });
  }
  try { boxMath(); fixMath(); } catch (e) { /* the formulas stay as MathML Core draws them */ }
  // Safari draws a bar or a brace over a whole expression at the size of one letter again whenever a style that
  // the formula inherits has changed (the theme, the header's measured height, the dimmed text, a filter) or its lines
  // break anew (another width, a picture that comes late: rewrap), and some brackets round a tall sum one line high
  // from the start. Put in anew, the mark spans its expression.
  function restretch(box) {
    if (!safari) return;
    each(box.querySelectorAll('mover > mo:last-child, munder > mo:last-child, munderover > mo:not(:first-child), mo[data-mjx-texclass="OPEN"], mo[data-mjx-texclass="CLOSE"], mo[minsize]'),
      function (mo) { mo.parentNode.insertBefore(mo, mo.nextSibling); });
    // Laid out again by that, the panel's quote may end after its first line, or be whole where some of it was hidden.
    if (current && box.contains(current.el) && !current.el.querySelector(".atlr-clamp.is-open")) clampText(current.el);
  }
  if (safari) {
    try { fixSafariMath(); } catch (e) { /* as Safari draws them */ }
    var again = function () { restretch(root); };
    var watch = new MutationObserver(again);
    watch.observe(html, { attributes: true, attributeFilter: ["class", "data-theme"] });
    watch.observe(document.body, { attributes: true, attributeFilter: ["class", "style"] });
    setTimeout(again, 0);
    window.addEventListener("load", function () { setTimeout(again, 150); });
    // The system's change between light and dark lays the whole page out anew, too, though the page keeps its theme.
    var night = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)");
    if (night && night.addEventListener) night.addEventListener("change", again);
    // So does the way back to a page that the browser has kept.
    window.addEventListener("pageshow", function (e) { if (e.persisted) again(); });
  }

  // ---- a passage's words in the panel, as the text has them ----
  // The panel's words are the store's quote: plain text, whose formulas are drawn only where the store has
  // the passage's verified text. Elsewhere, and for a letter raised in the text, the quote holds bare
  // letters: "2 to the power of 3 gives 8: 23=8". The row of such a passage, its title and, once it
  // is selected, the sheet's quote are copied from the text instead (after fixMath, so formulas are
  // drawn alike; the TeX the older format keeps beside a formula is not among its words). So is a quote
  // that ends after its first words, "any integer n > 1 is a prime number", where the passage goes on.
  var PIECE = "p, li, dt, dd, th, td, caption, figcaption, div";
  var NOTE = "sup.reference, sup.noprint, .harv-error";
  // The older format sets a formula out over many lines, with its TeX beside it: neither is read.
  function lettersOf(node) {
    var n = node.textContent.replace(/\s+/g, "").length;
    each(node.querySelectorAll("annotation"), function (tex) { n -= tex.textContent.replace(/\s+/g, "").length; });
    return n;
  }
  function copyOf(p, most) {
    var out = document.createElement("span"), last = null, open = [];
    out.className = "atlr-words";
    p.marks.forEach(function (mark) {
      // A footnote's number and a note to editors are not the passage's words. Past ``most`` nothing is read.
      if (most < 0 || mark.closest(NOTE)) return;
      most -= lettersOf(mark);
      // A highlight stands inside the element that raises or slants it: x<sup><mark>2</mark></sup>.
      var chain = [], at = out, i = 0, box;
      for (var up = mark.parentElement; up && up !== art && !up.matches(PIECE); up = up.parentElement) {
        if (/^(sup|sub|i|b|em|strong)$/.test(up.localName)) chain.unshift(up);
      }
      while (i < chain.length && i < open.length && open[i].from === chain[i]) at = open[i++].to;
      open.length = i;
      if (last) {
        var gap = document.createRange();
        gap.setStartAfter(last);
        gap.setEndBefore(mark);
        // The line break between a raised letter and the lowered one under it parts no words: P<sup>1</sup><br><sub>1</sub>.
        var cut = gap.cloneContents();
        if (/\s/.test(gap.toString()) || last.closest(PIECE) !== mark.closest(PIECE) || cut.querySelectorAll("br").length > cut.querySelectorAll("sup + br + sub").length) at.appendChild(document.createTextNode(" "));
      }
      for (; i < chain.length; i++) {
        box = document.createElement(chain[i].localName);
        at.appendChild(box);
        open.push({ from: chain[i], to: box });
        at = box;
      }
      each(mark.childNodes, function (node) { at.appendChild(node.cloneNode(true)); });
      last = mark;
    });
    each(out.querySelectorAll(NOTE + ", style, img, video, audio, annotation, annotation-xml"), function (node) { node.parentNode.removeChild(node); });
    // A row is a link already, and an id is the text's own.
    each(out.querySelectorAll("a"), function (a) {
      while (a.firstChild) a.parentNode.insertBefore(a.firstChild, a);
      a.parentNode.removeChild(a);
    });
    each(out.querySelectorAll("[id], [tabindex]"), function (node) { node.removeAttribute("id"); node.removeAttribute("tabindex"); });
    // In a line of the panel a display formula is set as TeX sets one in a line of text.
    each(out.querySelectorAll("math, .mwe-math-element"), function (node) { node.removeAttribute("display"); node.removeAttribute("class"); });
    each(out.querySelectorAll("[displaystyle]"), function (node) { node.setAttribute("displaystyle", "false"); });
    return out;
  }
  // A row has a passage's first words, as the store's quote has. What goes past ``most`` characters is taken
  // out, a formula whole; returns whether anything was.
  function firstWords(copy, most) {
    var more = false;
    (function walk(node) {
      each(Array.prototype.slice.call(node.childNodes), function (child) {
        if (most <= 0) {
          more = more || /\S/.test(child.textContent);
          node.removeChild(child);
        } else if (child.nodeType === 1 && child.localName !== "math") {
          walk(child);
        } else if (child.nodeType === 3 && child.data.length > most) {
          child.data = child.data.slice(0, most).replace(/(\s)\S*$/, "$1").replace(/[\uD800-\uDBFF]$/, "");
          most = 0;
          more = true;
        } else {
          most -= child.nodeType === 1 ? lettersOf(child) : child.textContent.length;
        }
      });
    })(copy);
    return more;
  }
  // The same on one line, for a title: 2^3, (a+b)/c, (n choose k), the root sign and what is under it.
  function inWords(node, bare) {
    if (node.nodeType !== 1) return node.nodeType === 3 ? node.data : "";
    var name = node.localName, math = node.namespaceURI === MATHML_NS;
    if (/^annotation/.test(name) || (bare === true && name === "math")) return "";
    if (name === "mspace") return " ";
    // Between a formula's letters and its words ("x if y") the space belongs to the words.
    if (name === "mtext") return node.textContent.replace(/\s+/g, " ");
    if (/^m[ions]$/.test(name)) return node.textContent.trim();
    var k = Array.prototype.map.call(math ? node.children : node.childNodes, function (n) { return inWords(n, bare); }), all = k.join("");
    function part(s) { s = (s || "").trim(); return Array.from(s).length > 1 ? "(" + s + ")" : s; }
    switch (name) {
      // A sign alone is no exponent: the circled i after a word's pronunciation.
      case "sup": return /[\p{L}\p{N}]/u.test(all) ? "^" + part(all) : all;
      case "sub": return "_" + part(all);
      case "msup": return k[0] + (/^[\u2032-\u2037]+$/.test(k[1]) ? k[1] : "^" + part(k[1]));
      // (The low line is the bar over an expression, as fixSafariMath writes it.)
      case "mover": return k[0] + (/^[^\p{L}\p{N}]$/u.test(k[1]) ? k[1].replace("_", "\u203e") : "^" + part(k[1]));
      case "msub": case "munder": return k[0] + "_" + part(k[1]);
      case "msubsup": case "munderover": return k[0] + "_" + part(k[1]) + "^" + part(k[2]);
      // Two things one above the other without a line are no quotient: n choose k between round brackets, or two conditions.
      case "mfrac": return /^0(?![.\d]*[1-9])/.test(node.getAttribute("linethickness") || "")
        ? k[0].trim() + (/\($/.test(((node.previousElementSibling || {}).textContent || "").trim()) ? " choose " : "; ") + k[1].trim()
        : part(k[0]) + "/" + part(k[1]);
      case "msqrt": return "\u221a" + part(all);
      case "mroot": return "\u221a[" + k[1] + "]" + part(k[0]);
      case "mtable": return k.join("; ");
      case "mtr": return k.join(" ");
    }
    return all;
  }
  function plain(node, bare) {
    // A function's name stands apart from its letter (sin x), never from a bracket.
    return inWords(node, bare).replace(/\u2061\s*(?=[^\s([{|])/g, " ").replace(/[\u2060-\u2064]/g, "").replace(/\s+/g, " ").trim();
  }
  var RAISED = "sup:not(.reference):not(.noprint), sub";
  function quoteOf(p) { return p.el.querySelector(".atlr-clamp .articles-quote"); }
  function losesShape(p) {
    // Where the store has a passage's verified text ("full"), its formulas are drawn from their TeX.
    var quote = quoteOf(p), bare = (quote && quote.getAttribute("data-quote") === "full" ? "" : "math, ") + RAISED;
    // An editors' error note, which the page hides, stands in the quote as words.
    return !!quote && (p.broken || p.marks.some(function (mark) { return mark.closest(RAISED + ", .harv-error") || mark.querySelector(bare); }));
  }
  function rowAsInText(p) {
    var box = p.row && p.row.querySelector(".atlr-row-text"), status = box && box.querySelector(".articles-sr");
    if (!box || !losesShape(p)) return;
    var copy = copyOf(p, 400), more = firstWords(copy, 120), title = plain(copy);
    if (!title) return;
    each(copy.querySelectorAll("math"), function (math) {
      var words = plain(math);
      // More than two rows do not fit a line of the list: 1 0 0; 0 1 0; 0 0 1.
      if (math.querySelectorAll("mtr").length > 2) math.parentNode.replaceChild(document.createTextNode(words), math);
      // A row's name is read off its contents, where a formula would be its bare letters again.
      else math.setAttribute("aria-label", words);
    });
    box.classList.add("is-words");
    box.textContent = "";
    if (status) box.appendChild(status);
    box.appendChild(copy);
    if (more) {
      var dots = document.createElement("span"), said = document.createElement("span");
      dots.setAttribute("aria-hidden", "true");
      dots.textContent = "\u00a0\u2026";
      said.className = "articles-sr";
      said.textContent = " (the passage continues)";
      box.appendChild(dots);
      box.appendChild(said);
    }
    box.setAttribute("title", title + (more ? "\u2026" : ""));
  }
  function quoteAsInText(p) {
    var quote = !p.quoted ? quoteOf(p) : null;
    if (quote && !losesShape(p) && !quote.querySelector("[data-quote-cut]")) quote = null;
    p.quoted = true;
    if (!quote) return;
    // Verified text that is a whole sentence has no words beside it, and so no highlight.
    var copy = copyOf(p, Infinity), shown = quote.querySelector("mark");
    if (!copy.textContent.trim()) return;
    quote.textContent = "";
    if (!shown) { quote.appendChild(copy); return; }
    shown.textContent = "";
    shown.appendChild(copy);
    quote.appendChild(shown);
  }

  // ---- the revision's markup, for assistive technology ----
  // Wikipedia indents with a <dl> of <dd>s alone (no term is defined), and leaves many images
  // without alt text, so their file links have no name. Such a list is presented as plain
  // blocks, an image with no alt is decorative (its caption, when it has one, says what it
  // shows), and its link is named after the file it opens.
  function fixAccess() {
    each(art.querySelectorAll("dl"), function (dl) {
      if (!kids(dl, "dt").length) dl.setAttribute("role", "presentation");
    });
    each(art.querySelectorAll("img:not([alt])"), function (img) { img.setAttribute("alt", ""); });
    each(art.querySelectorAll("a[href]"), function (a) {
      if (a.textContent.trim() || a.hasAttribute("aria-label")) return;
      if (a.querySelector('img:not([alt=""]), math')) return;
      var file = /\/wiki\/(File:[^?#]+)/.exec(a.getAttribute("href") || "");
      var name = file ? decodeURIComponent(file[1]).replace(/_/g, " ") : "";
      a.setAttribute("aria-label", name ? name + " (on Wikipedia)" : "Image (on Wikipedia)");
    });
  }
  try { fixAccess(); } catch (e) { /* the revision stays as served */ }

  // ---- side boxes and frames, as Wikipedia lays them out ----
  // The lists of links in a side box are folded up under their titles there: open, they stood beside the
  // article for screens, and pushed its pictures down with them. A list with a passage in it stays open.
  each(art.querySelectorAll(".sidebar-list.mw-collapsed"), function (list) {
    var title = list.querySelector(".sidebar-list-title"), links = list.querySelector(".sidebar-list-content");
    if (!title || !links || links.querySelector("mark.atl")) return;
    var name = title.textContent.trim(), fold = el("button", "atlr-fold", "show");
    fold.type = "button";
    // The box has another height now, and so other formulas stand beside it.
    fold.addEventListener("click", function () { show(links.hidden); fitWide(); });
    function show(open) {
      links.hidden = !open;
      fold.textContent = open ? "hide" : "show";
      fold.setAttribute("aria-expanded", open ? "true" : "false");
      fold.setAttribute("aria-label", (open ? "hide: " : "show: ") + name);
    }
    show(false);
    // Some boxes set the title in a block of its own, in the middle: the button stands in it, after the words.
    (title.querySelector(".sidebar-list-title-c") || title).appendChild(fold);
  });

  // ---- geometry ----
  var headerH = 0, stated = {};
  // Written only when it has changed: every formula inherits these from the body.
  function state(name, px) {
    if (stated[name] === px) return;
    stated[name] = px;
    document.body.style.setProperty(name, px + "px");
  }
  function measure() {
    // The sticky chrome is two elements now (the Ledger restyle, 2026-11-19): the one
    // site header and the context strip under it, which carries this page's breadcrumb,
    // title, view switch and panel toggle. --atlr-hdr is where the strip sticks;
    // --atlr-top is the whole chrome's height, which is where the panel sticks and where
    // every in-page jump stops (Wikipedia's own [1] and back and section links among
    // them).
    // In a low window (a phone on its side, a page at 400 %) both scroll away with the text (top: -240px), and the strip
    // does while a phone's sheet is open.
    var stuck = function (bar) {
      var how = bar && getComputedStyle(bar);
      return how && how.position === "sticky" && !(parseFloat(how.top) < 0) ? bar.getBoundingClientRect().height : 0;
    };
    var hdr = stuck(header), strip = stuck(ctx);
    headerH = hdr + strip;
    state("--atlr-hdr", Math.round(hdr));
    state("--atlr-top", Math.round(headerH));
    html.style.scrollPaddingTop = Math.round(headerH + 12) + "px";
    // What the browser itself brings into view (a hit of its search, the next stop of the Tab key) stands above the sheet.
    var sheet = sheetHeight();
    html.style.scrollPaddingBottom = sheet ? Math.round(sheet + 12) + "px" : "";
  }
  measure();

  function sheetHeight() {
    return phone.matches && html.classList.contains("atlr-sheet-open") ? panel.getBoundingClientRect().height : 0;
  }

  // The passage's first line a third of the way down the free part of the screen.
  function passageTop(p) {
    var r = p.marks[0].getBoundingClientRect();
    var free = window.innerHeight - headerH - sheetHeight();
    var y = window.pageYOffset + r.top - headerH - Math.max(24, free / 3);
    return Math.max(0, Math.min(y, document.documentElement.scrollHeight - window.innerHeight));
  }
  // A smooth jump aims at where the passage is when it starts. If the page moves under it
  // (an image that does not load gives way to its description, a lazy one arrives), it is
  // placed again where the scroll ends, unless the reader has scrolled meanwhile.
  var settling = null;
  function settle() {
    // A phone turned on the way ends the scroll: the passage is placed once the lines have broken anew (rewrap).
    if (art.clientWidth !== lastWidth) return;
    var p = settling;
    settling = null;
    if (!p || p !== current || !p.marks.length) return;
    var y = passageTop(p);
    if (Math.abs(y - window.pageYOffset) > 4) window.scrollTo({ top: y, behavior: "auto" });
    placeBar();
  }
  // In a table that scrolls sideways in its own box, it comes into view there too: in the middle, or
  // from its start where it is wider than the box.
  function bringAcross(mark) {
    for (var box = mark.parentElement; box && box !== art; box = box.parentElement) {
      var m = mark.getBoundingClientRect(), b = box.getBoundingClientRect();
      if (box.scrollWidth > box.clientWidth + 1 && (m.left < b.left || m.right > b.right)) box.scrollLeft += m.left - b.left - Math.max(16, (b.width - m.width) / 2);
    }
  }
  function scrollToPassage(p, smooth) {
    if (!p.marks.length) return;
    bringAcross(p.marks[0]);
    var glide = smooth && !calm.matches;
    window.scrollTo({ top: passageTop(p), behavior: glide ? "smooth" : "auto" });
    settling = glide ? p : null;
    clearTimeout(settleTimer);
    if (glide) settleTimer = setTimeout(settle, "onscrollend" in window ? 2000 : 900);
  }
  var settleTimer = null;
  window.addEventListener("scrollend", function () { if (settling) { clearTimeout(settleTimer); settle(); } });
  ["wheel", "touchstart", "keydown", "mousedown"].forEach(function (type) {
    window.addEventListener(type, function () { settling = null; }, { capture: true, passive: true });
  });

  // ---- the reader's place ----
  // When the column changes its width (the phone is turned, the passage list hidden or shown) every line
  // breaks anew, and what one was reading stands screens away. So the first letter in the window, or the
  // selected passage while it is on the screen, is remembered as the page scrolls and put back where it stood.
  var place = null, noting = null, putBack = null;
  function boxOf(at) {
    if (at.mark || at.box) return (at.mark || at.box).getBoundingClientRect();
    var range = document.createRange(), from = Math.max(0, Math.min(at.offset, at.node.length - 1));
    range.setStart(at.node, from);
    range.setEnd(at.node, Math.min(from + 1, at.node.length));
    return range.getBoundingClientRect();
  }
  function topOf(at) { var r = boxOf(at); return r.top + (at.part || 0) * r.height; }
  // The words that stood for a picture are gone once it has come, and what is hidden meanwhile (a side list folded up)
  // stands nowhere.
  function stands(at) { return !!at && (at.mark || at.box || at.node).isConnected && boxOf(at).height > 0; }
  // The letter at a point of the window. Where a picture or a gap is, the browser names some letter far off, or none.
  function letterAt(x, y) {
    var at = null;
    if (document.caretPositionFromPoint) at = document.caretPositionFromPoint(x, y);
    else if (document.caretRangeFromPoint) at = document.caretRangeFromPoint(x, y);
    var node = at && (at.offsetNode || at.startContainer);
    // In the article, or above or below it, but not in the header or the panel, which stand still. The words that stand
    // for a picture go when it comes: there the place is their box, which the picture takes over.
    if (!node || node.nodeType !== 3 || !node.parentNode.closest("#atlr-main, .atlr-foot") || node.parentNode.closest(".atlr-img-alt")) return null;
    var letter = { node: node, offset: at.offsetNode ? at.offset : at.startOffset }, box = boxOf(letter);
    return box.height && Math.abs(box.top - y) < 40 ? letter : null;
  }
  function notePlace() {
    // While the lines are breaking anew, the browser's own scrolling is no reading, and neither is the scroll that
    // puts the place back: shown and hidden again, the passage list leaves one exactly where one was.
    if (art.clientWidth !== lastWidth || (stands(place) && putBack !== null && Math.abs(window.pageYOffset - putBack) < 2)) return;
    place = putBack = null;
    var mark = current && current.marks[0], r = mark && mark.getBoundingClientRect(), foot = window.innerHeight - sheetHeight();
    if (r && r.bottom > headerH && r.top < foot) place = { mark: mark };
    else {
      // At the left edge of the column, or further in where a picture stands there.
      var x = art.getBoundingClientRect().left + parseFloat(getComputedStyle(art).paddingLeft) + 3;
      for (var y = headerH + 8; !place && y < foot; y += 24) place = letterAt(x, y) || letterAt(x + 40, y) || letterAt(x + art.clientWidth / 2, y);
      // Nothing but a tall box at the right: a letter of that.
      for (y = headerH + 8; !place && y < foot; y += 24) place = letterAt(x + art.clientWidth * 0.8, y);
      // No letter in the whole window, because a picture fills it: then the same part of the picture.
      var box = !place && document.elementFromPoint(x + art.clientWidth / 2, headerH + 60);
      // Beside a box at the edge the window is blank there, and a part of the whole article is no place: then the first picture in it.
      if (box && (box.contains(art) || box.parentNode === art)) box = Array.prototype.find.call(art.querySelectorAll("img, .atlr-img-alt"), function (one) {
        var q = one.getBoundingClientRect();
        return q.height >= 24 && q.bottom > headerH + 8 && q.top < foot - 8;
      }) || box;
      if (box && box.closest("#atlr-main, .atlr-foot")) {
        r = box.getBoundingClientRect();
        place = { box: box, part: r.height ? Math.max(0, Math.min(1, (headerH + 60 - r.top) / r.height)) : 0 };
      }
    }
    if (place) place.top = topOf(place) - headerH;
  }
  function keepPlace() {
    if (!stands(place)) return;
    var by = topOf(place) - headerH - place.top;
    if (Math.abs(by) > 2) window.scrollBy({ top: by, behavior: "auto" });
    // The window may have become too low for where the passage stood. (Turned back, it stands there again.)
    if (place.mark && current && topOf(place) > window.innerHeight - sheetHeight() - 24) scrollToPassage(current, false);
    putBack = window.pageYOffset;
  }
  // Noted anew where nothing has scrolled: a passage was chosen, or the sheet has opened or closed.
  function noteAnew() { putBack = null; notePlace(); }
  // Noted while the page still rolls, too: a phone may be turned in the middle of a swipe.
  window.addEventListener("scroll", function () {
    if (!noting) noting = setTimeout(function () { noting = null; notePlace(); }, 100);
  }, { passive: true });
  // One who scrolls by hand while the lines are breaking anew is somewhere new, and is not taken back.
  ["wheel", "touchmove"].forEach(function (type) {
    window.addEventListener(type, function () { if (art.clientWidth !== lastWidth) place = null; }, { capture: true, passive: true });
  });

  function placeBar() {
    if (!current || !current.marks.length || current.marks[0].classList.contains("is-off")) {
      mbar.hidden = true;
      return;
    }
    var box = art.getBoundingClientRect();
    var top = Infinity, bottom = -Infinity;
    // A mark's own box is its text's line; a formula inside it may stand taller (a matrix, a
    // fraction), and the bar runs from the top of the one to the foot of the other.
    current.marks.forEach(function (mark) {
      [mark].concat(Array.prototype.slice.call(mark.querySelectorAll("math, img.mwe-math-fallback-image-inline"))).forEach(function (node) {
        var r = node.getBoundingClientRect();
        if (!r.width && !r.height) return;
        top = Math.min(top, r.top);
        bottom = Math.max(bottom, r.bottom);
      });
    });
    if (top === Infinity) { mbar.hidden = true; return; }
    mbar.style.top = Math.round(top - box.top) + "px";
    mbar.style.height = Math.max(4, Math.round(bottom - top)) + "px";
    mbar.hidden = false;
  }

  // ---- filters (one status, one library, central only; and "dim other text") ----
  // Kept per article for the tab's session: another article opens unfiltered.
  var filterKey = "atlr-filter:" + (root.getAttribute("data-pageid") || location.pathname);
  var active = { status: null, library: null, central: false, dim: false };
  // The status filter is the first row of the "More ways to filter" fold under the title, with
  // the rest (library, the article's own statements, dimming); the card list keeps its status
  // chips under its title, as its legend.
  var chips = Array.prototype.slice.call(
    document.querySelectorAll(".articles-key .articles-chip[data-filter], .articles-filters .articles-chip[data-filter]"));
  var chipWords = {};
  chips.forEach(function (chip) {
    chipWords[chip.getAttribute("data-filter")] = Array.prototype.filter.call(chip.childNodes, function (n) {
      return n.nodeType === 3;
    }).map(function (n) { return n.textContent; }).join("").trim();
  });
  function matches(p) {
    return (!active.status || p.status === active.status) &&
      (!active.library || p.libraries.indexOf(" " + active.library + " ") !== -1) &&
      (!active.central || p.central);
  }
  function visible() { return order.filter(matches); }
  function applyFilter(save) {
    var shown = 0;
    order.forEach(function (p) {
      var ok = matches(p);
      if (ok) shown += 1;
      p.marks.forEach(function (mark) { mark.classList.toggle("is-off", !ok); });
      if (p.stop) p.stop.setAttribute("tabindex", ok ? "0" : "-1");
      if (p.row) p.row.parentNode.hidden = !ok;
    });
    each(index.querySelectorAll(".atlr-group"), function (group) {
      group.hidden = !group.querySelector(".atlr-rows > li:not([hidden])");
    });
    chips.forEach(function (chip) {
      var f = chip.getAttribute("data-filter"), cut = f.indexOf(":");
      var on = f === "central" ? active.central : f === "dim" ? active.dim
        : cut > 0 && active[f.slice(0, cut)] === f.slice(cut + 1);
      chip.setAttribute("aria-pressed", on ? "true" : "false");
    });
    document.body.classList.toggle("atlr-dim", active.dim);
    var any = active.status || active.library || active.central;
    var words = [];
    if (active.status) words.push(chipWords["status:" + active.status]);
    if (active.library) words.push("in " + chipWords["library:" + active.library]);
    if (active.central) words.push("central only");
    filterText.textContent = any ? "Showing " + shown + " of " + order.length + " " + noun + ": " + words.join(", ") + "." : "";
    clearBtn.hidden = !any;
    renderList();
    restretch(root);
    if (current) updateStepper();
    placeBar();
    if (save) {
      try { sessionStorage.setItem(filterKey, JSON.stringify(active)); } catch (e) { /* private mode */ }
    }
  }
  chips.forEach(function (chip) {
    chip.addEventListener("click", function () {
      var f = chip.getAttribute("data-filter"), cut = f.indexOf(":");
      if (f === "central") active.central = !active.central;
      else if (f === "dim") active.dim = !active.dim;
      else {
        var kind = f.slice(0, cut), value = f.slice(cut + 1);
        if (kind !== "status" && kind !== "library") return;
        active[kind] = active[kind] === value ? null : value;
      }
      applyFilter(true);
    });
  });
  clearBtn.addEventListener("click", function () {
    active.status = null;
    active.library = null;
    active.central = false;
    applyFilter(true);
  });
  try {
    var saved = JSON.parse(sessionStorage.getItem(filterKey) || "null");
    if (saved && typeof saved === "object") {
      if (typeof saved.status === "string" && STATUS[saved.status]) active.status = saved.status;
      if (typeof saved.library === "string" && chipWords["library:" + saved.library] !== undefined) active.library = saved.library;
      active.central = saved.central === true;
      active.dim = saved.dim === true;
    }
  } catch (e) { /* private mode, or nothing saved */ }

  // ---- the passage list beside the article: hidden or shown, remembered ----
  // A layout preference, not an article's: one key for the reader, kept in localStorage
  // (wrapped, so private mode and a blocked store simply mean "shown"). On a phone the
  // panel is the bottom sheet and the button is not shown at all.
  var panelToggle = document.getElementById("atlr-panel-toggle");
  var PANEL_KEY = "wl-atlr-panel";
  function setPanel(open, save) {
    // Not at the start, when a remembered choice is applied before the page is laid out.
    var started = !!lastWidth;
    if (started) notePlace();
    document.body.classList.toggle("atlr-no-panel", !open);
    if (panelToggle) {
      panelToggle.setAttribute("aria-expanded", open ? "true" : "false");
      panelToggle.textContent = open ? "Hide the passage list" : "Show the passage list";
    }
    if (save) {
      try { localStorage.setItem(PANEL_KEY, open ? "open" : "closed"); } catch (e) { /* private mode */ }
    }
    measure();
    if (started) rewrap();
    placeBar();
  }
  if (panelToggle) {
    panelToggle.addEventListener("click", function () {
      setPanel(document.body.classList.contains("atlr-no-panel"), true);
    });
    var savedPanel = null;
    try { savedPanel = localStorage.getItem(PANEL_KEY); } catch (e) { /* private mode */ }
    if (savedPanel === "closed") setPanel(false, false);
  }
  // Selecting a passage needs the panel: it is where its cards are. The reader's own
  // choice is not overwritten: the next page load honours it again.
  function revealPanel() {
    if (document.body.classList.contains("atlr-no-panel")) setPanel(true, false);
  }

  // ---- the sheet (phone) ----
  // With the sheet open the header keeps its first row only, so the article keeps the screen above it.
  function openSheet() {
    if (!phone.matches) return;
    html.classList.add("atlr-sheet-open");
    fab.setAttribute("aria-expanded", "true");
    measure();
    noteAnew();
  }
  function closeSheet() {
    html.classList.remove("atlr-sheet-open");
    fab.setAttribute("aria-expanded", "false");
    measure();
    noteAnew();
  }
  // Closed by hand: the passage is chosen still, and its address stays, but the page loaded anew does not open the
  // sheet again over what is read by then.
  function shutSheet() {
    closeSheet();
    if (current) keep({ shut: true });
  }
  // What the address keeps beside itself. shut: a phone's sheet was closed. y, note, top, over, under: the place that a
  // note was followed from (Back, below).
  function keep(what) {
    try { history.replaceState(what, "", location.href); } catch (e) { /* a sandboxed frame */ }
  }
  function kept(name, type) { return !!history.state && typeof history.state[name] === type; }
  // True after a sheet was closed, by hand or to show a note. A note followed beside the panel keeps false: there is a way
  // back, but nothing was closed.
  function closed() { return kept("shut", "boolean") && history.state.shut; }
  // The head's "See the N passages as a list" link (articles-reader.css .atlr-to-panel):
  // without this script it jumps to the panel, which is a block under the article; with
  // it the panel is a sheet, so the link opens the sheet instead of jumping nowhere.
  var toPanel = document.getElementById("atlr-to-panel");
  if (toPanel) {
    toPanel.addEventListener("click", function (e) {
      if (!phone.matches) return;
      e.preventDefault();
      if (current) showIndex();
      // The link names every passage, so it opens the whole list.
      if (!listAll) { listAll = true; renderList(); }
      openSheet();
      panel.scrollTop = 0;
      panel.focus({ preventScroll: true });
    });
  }
  fab.hidden = false;
  fab.addEventListener("click", function () {
    if (current) showIndex();
    openSheet();
    // The index from its top, whatever the panel showed last.
    panel.scrollTop = 0;
    panel.focus({ preventScroll: true });
  });
  closeBtn.addEventListener("click", function () {
    shutSheet();
    var back = current && (current.stop || current.marks[0]);
    if (back && back.getAttribute("tabindex") === "0") back.focus({ preventScroll: true });
    else fab.focus();
  });
  // A swipe down on the sheet's top strip (its handle and nav row) closes it.
  var touchY = null;
  panel.addEventListener("touchstart", function (e) {
    var t = e.touches[0];
    touchY = phone.matches && t.clientY - panel.getBoundingClientRect().top < 48 ? t.clientY : null;
  }, { passive: true });
  panel.addEventListener("touchend", function (e) {
    if (touchY !== null && e.changedTouches[0].clientY - touchY > 50) shutSheet();
    touchY = null;
  });

  // ---- the panel follows the reader: the section in view ----
  // With nothing selected the panel summarises the section of the article the reader is in,
  // as the Formal Companions viewer summarises the page in view: its name, how many passages it
  // has and how many are formalized, and their rows. The sections are the revision's own h2 and
  // h3 headings (the text before the first is the lead), and a passage is in the section its
  // first highlight is in. The one in view is the last whose heading has passed the reading line,
  // a third of the way down the free part of the screen (where a selected passage is placed). The
  // full list, grouped as the server wrote it, is one press away and is remembered. Without this
  // script the panel is that full list.
  var tocHead = document.getElementById("atlr-h-index");
  var indexMeta = document.getElementById("atlr-index-meta");
  var scopeBtn = document.getElementById("atlr-scope");
  var jumpBox = document.getElementById("atlr-jump");
  var allHeading = tocHead ? tocHead.textContent : "";
  var one = noun.replace(/s$/, "");
  var LIST_KEY = "wl-atlr-list";
  var listAll = false;
  try { listAll = localStorage.getItem(LIST_KEY) === "all"; } catch (e) { /* private mode */ }
  var sections = [{ label: "Lead", id: "", head: null, passages: [], at: 0 }];
  var h2Label = "";
  each(art.querySelectorAll("h2, h3"), function (head) {
    // A heading the page hides (inside a navigation box) is no section.
    if (!head.getClientRects().length) return;
    var copy = head.cloneNode(true);
    // Without its edit link, and without the style element a formula set in HTML can bring along.
    each(copy.querySelectorAll(".mw-editsection, style"), function (n) { n.parentNode.removeChild(n); });
    var name = plain(copy);
    if (!name) return;
    var label = head.localName === "h2" ? (h2Label = name) : (h2Label ? h2Label + " \u203a " + name : name);
    sections.push({ label: label, id: head.id || "", head: head, passages: [], at: sections.length });
  });
  order.forEach(function (p) {
    p.sec = null;
    if (!p.marks.length) return;
    var at = 0;
    for (var i = 1; i < sections.length; i++) {
      if (sections[i].head.compareDocumentPosition(p.marks[0]) & Node.DOCUMENT_POSITION_FOLLOWING) at = i;
      else break;
    }
    p.sec = sections[at];
    p.sec.passages.push(p);
  });
  var unplacedCount = order.filter(function (p) { return !p.sec; }).length;
  var inView = sections[0];

  function readingLine() {
    var free = window.innerHeight - headerH - sheetHeight();
    return headerH + Math.max(24, free / 3);
  }
  // While a passage is selected and on screen, its section is the one in view: the reader is
  // looking at it, wherever the reading line falls (a passage tapped low on the screen).
  function sectionAt() {
    if (current && current.sec && current.marks.length) {
      var r = current.marks[0].getBoundingClientRect();
      if (r.bottom > headerH && r.top < window.innerHeight - sheetHeight()) return current.sec;
    }
    var line = readingLine(), at = sections[0];
    for (var i = 1; i < sections.length; i++) {
      if (sections[i].head.getBoundingClientRect().top <= line) at = sections[i];
      else break;
    }
    return at;
  }
  // "2 passages, 1 formalized" (with a middle dot), in the status table's own words.
  function sectionCounts(sec) {
    var n = sec.passages.length;
    if (!n) return "No " + noun + " in this section";
    var formalized = 0, unchecked = 0;
    sec.passages.forEach(function (p) {
      if (p.status === "formalized") formalized += 1;
      if (p.status === "not_checked") unchecked += 1;
    });
    var words = [n + " " + (n === 1 ? one : noun)];
    if (unchecked === n) words.push("none checked yet");
    else {
      words.push(formalized + " " + STATUS.formalized[1].toLowerCase());
      if (unchecked) words.push(unchecked + " " + STATUS.not_checked[1].toLowerCase());
    }
    return words.join(" \u00b7 ");
  }
  // A section with nothing to list (no passage, or none the filter shows): the nearest sections
  // before and after it that have one, as buttons that scroll there.
  function renderJump(view) {
    jumpBox.textContent = "";
    var shown = inView.passages.filter(matches);
    var empty = view && !shown.length;
    if (empty && inView.passages.length) jumpBox.appendChild(el("p", "atlr-jump-note", "None of them matches the filter."));
    if (empty) {
      var before = null, after = null;
      sections.forEach(function (sec) {
        if (!sec.passages.some(matches)) return;
        if (sec.at < inView.at) before = sec;
        else if (sec.at > inView.at && !after) after = sec;
      });
      var row = el("p", "atlr-jump-row");
      [[before, "\u2039 ", "", "Previous section with " + noun + ": "], [after, "", " \u203a", "Next section with " + noun + ": "]]
        .forEach(function (spec) {
          if (!spec[0]) return;
          var sec = spec[0];
          var btn = el("button", "atlr-jump-btn", spec[1] + sec.label + spec[2]);
          btn.type = "button";
          btn.setAttribute("aria-label", spec[3] + sec.label);
          btn.addEventListener("click", function () {
            var first = sec.passages.filter(matches)[0];
            if (first) scrollToPassage(first, true);
            if (tocHead) tocHead.focus({ preventScroll: true });
          });
          row.appendChild(btn);
        });
      if (row.childNodes.length) jumpBox.appendChild(row);
    }
    if (view && unplacedCount) {
      jumpBox.appendChild(el("p", "atlr-jump-note", unplacedCount === 1
        ? "1 " + one + " is not marked in the text; it is in the full list."
        : unplacedCount + " " + noun + " are not marked in the text; they are in the full list."));
    }
    jumpBox.hidden = !jumpBox.childNodes.length;
  }
  function nameBack() {
    backBtn.textContent = "\u2190 " + (listAll ? "All " + noun : inView.label);
    // Two words are never cut; a section's long name may be.
    backBtn.classList.toggle("is-whole", listAll);
  }
  function renderList() {
    var view = !listAll;
    // A row with keyboard focus that this hides (its section scrolled away) hands focus to the
    // heading, which now names the section in view, rather than dropping it to the page.
    var had = index.contains(document.activeElement) ? document.activeElement : null;
    index.classList.toggle("is-inview", view);
    if (scopeBtn) {
      scopeBtn.hidden = false;
      scopeBtn.textContent = view ? "All " + order.length + " " + (order.length === 1 ? one : noun) : "Only the section in view";
    }
    if (tocHead) tocHead.textContent = view ? inView.label : allHeading;
    order.forEach(function (p) {
      if (p.row) p.row.parentNode.classList.toggle("atlr-away", view && p.sec !== inView);
    });
    each(index.querySelectorAll(".atlr-group"), function (group) {
      group.classList.toggle("atlr-away", view && !group.querySelector(".atlr-rows > li:not(.atlr-away)"));
    });
    indexMeta.hidden = !view;
    indexMeta.textContent = view ? sectionCounts(inView) : "";
    restretch(index);
    renderJump(view);
    nameBack();
    // A selected passage scrolled out of view leaves the back link naming another section, so
    // the strip's count is redrawn to name its own.
    if (current) updateStepper();
    if (had && !index.hidden && !had.getClientRects().length && tocHead) tocHead.focus({ preventScroll: true });
  }
  // The address follows the section too, as the viewer's #page= does: #<heading id>, or none in
  // the lead. Only while nothing is selected (a selected passage's address is #p-<hex>), and only
  // after the reader has moved, so a #cite_note-... or other link the page was opened at stays put.
  function sectionHash() {
    return inView.id ? "#" + inView.id : "";
  }
  // location.hash is percent-encoded (#M%C3%B6bius_...), a heading's id is not (#M\u00f6bius_...):
  // compared as written, they would never be equal, and the address would be rewritten on every
  // frame of a scroll through that section.
  function sameHash(a, b) {
    try { return decodeURIComponent(a) === decodeURIComponent(b); } catch (e) { return a === b; }
  }
  // The reader has moved once they have used a wheel, a touch, a key or a pointer: the page's own
  // jump to the anchor it was opened at also scrolls, and must not rewrite that anchor.
  var readerMoved = false;
  ["wheel", "touchstart", "keydown", "pointerdown"].forEach(function (type) {
    window.addEventListener(type, function () { readerMoved = true; }, { capture: true, passive: true });
  });
  // Following a footnote or any other in-page link is a jump of the same kind: the anchor it
  // goes to stays in the address until the reader moves again (a #p- link selects instead).
  // Chrome goes Back to an address that was written while scrolling by its anchor, the section's heading;
  // so the place that the jump started from is kept with the address: the note's own height in the window, since the
  // lines may have broken anew meanwhile (the passage list hidden, the phone turned) or a picture above have come.
  function isJump(target) {
    var a = target && target.closest ? target.closest('a[href^="#"]') : null;
    return !!a && !/^#p-/.test(a.getAttribute("href"));
  }
  // With Shift held down, or with Cmd (Apple's systems) or Ctrl (the others), it opens in another window or tab, and
  // nothing changes here.
  var apple = /^(Mac|iP)/.test(navigator.platform);
  function elsewhere(e) { return e.shiftKey || (apple ? e.metaKey : e.ctrlKey); }
  art.addEventListener("click", function (e) {
    if (!isJump(e.target) || elsewhere(e)) return;
    readerMoved = false;
    var note = e.target.closest("[id]");
    if (note === art || !art.contains(note)) note = null;
    var top = note && note.getBoundingClientRect().top;
    keep({ y: window.pageYOffset, note: note && note.id, top: top, over: top - headerH, under: window.innerHeight - top, shut: phone.matches || closed() });
    // The browser jumps now: that is the reader's place, also where the window changes its width before the page hears of it.
    setTimeout(noteAnew, 0);
  }, true);
  // The height at which the note comes back. In a window of another height (the phone turned) its old one may be past the
  // foot or under the header: there it keeps off them, by 80 px and 8 px, or by as little as it did before.
  function backAt(from) {
    var foot = window.innerHeight - Math.min(80, from.under), head = headerH + Math.min(8, from.over);
    return Math.max(head, Math.min(from.top, foot));
  }
  window.addEventListener("popstate", function (e) {
    // The phone was turned a moment ago: the new lines first, or the place where the note was read would be put back after.
    if (art.clientWidth !== lastWidth) { place = null; measure(); rewrap(); }
    var from = e.state, y = from && from.y;
    if (typeof y !== "number") return;
    readerMoved = false;
    var note = from.note && typeof from.under === "number" ? document.getElementById(from.note) : null;
    if (note && !note.getClientRects().length) note = null;
    var back = function () { window.scrollTo({ top: note ? window.pageYOffset + note.getBoundingClientRect().top - backAt(from) : y, behavior: "auto" }); };
    back();
    setTimeout(back, 0);
    if (window.requestAnimationFrame) requestAnimationFrame(function () { requestAnimationFrame(back); });
  });
  // One who has come back and reads on is somewhere else by then: the place kept with the address goes along.
  var resting = null;
  window.addEventListener("scroll", function () {
    clearTimeout(resting);
    resting = setTimeout(function () { if (readerMoved && kept("y", "number")) keep({ y: window.pageYOffset, shut: closed() }); }, 250);
  }, { passive: true });
  // The list follows the section the moment it changes; the address is written whenever it
  // differs from the section's, so it catches up on the next scroll if the change was first
  // seen by a layout pass or before the reader moved.
  function followReader(moved) {
    var sec = sectionAt();
    if (sec !== inView) { inView = sec; renderList(); }
    if (moved && readerMoved && !current && !sameHash(location.hash, sectionHash())) {
      setHash(sectionHash(), kept("y", "number") ? { y: window.pageYOffset } : null);
    }
  }
  var following = false;
  window.addEventListener("scroll", function () {
    if (following) return;
    following = true;
    var later = window.requestAnimationFrame ? window.requestAnimationFrame.bind(window) : setTimeout;
    later(function () { following = false; followReader(true); });
  }, { passive: true });
  if (scopeBtn) {
    scopeBtn.addEventListener("click", function () {
      listAll = !listAll;
      try { localStorage.setItem(LIST_KEY, listAll ? "all" : "view"); } catch (e) { /* private mode */ }
      renderList();
    });
  }

  // ---- selection ----
  var current = null;
  var detailOpen = false;
  slot.addEventListener("toggle", function (e) {
    var t = e.target;
    if (t && t.classList && t.classList.contains("articles-detail") && current && current.el.contains(t)) detailOpen = t.open;
  }, true);
  // The stepper counts within the selected passage's section, as the viewer's counts within its
  // page. The back link names the section ("\u2190 Properties"), so the strip shows only the
  // count ("2 of 3"), whose text for a screen reader names it ("2 of 3 in Properties"). Where
  // the back link names no section or another one (the full list, a passage not marked in the
  // text, or a selected passage the reader has scrolled away from), the count carries the name: "Definitions \u00b7 2 of 2". The buttons still walk the whole
  // reading order, in which a section's passages are adjacent, so past a section's last
  // passage "\u203a" goes on to the first of the next section that has one, and the strip then
  // names that section.
  function updateStepper() {
    var list = visible();
    var at = list.indexOf(current);
    var sec = current ? current.sec : null;
    var group = list.filter(function (p) { return p.sec === sec; });
    var i = group.indexOf(current);
    var name = sec ? sec.label : "Not marked in the text";
    var named = !!current && (listAll || !sec || sec !== inView);
    pos.textContent = "";
    pos.parentNode.classList.toggle("is-named", named);
    if (named) {
      var label = el("span", "atlr-pos-sec", name);
      // A long name is cut with an ellipsis in the strip; the whole of it is the title.
      label.title = name;
      pos.appendChild(label);
      pos.appendChild(document.createTextNode(" \u00b7 "));
    }
    pos.appendChild(el("span", "atlr-pos-n", (i >= 0 ? i + 1 : "\u2013") + " of " + (current ? group.length : list.length)));
    if (current && !named) pos.appendChild(el("span", "articles-sr", " in " + name));
    // A passage a filter hides is no stop of the stepper: from it, both buttons lead back in.
    var noPrev = !list.length || at === 0;
    var noNext = !list.length || at === list.length - 1;
    // A button about to be disabled under keyboard focus hands it to the other one (at the
    // article's last passage, "\u2039"), so focus is not dropped to the page.
    var focused = document.activeElement;
    if ((focused === nextBtn && noNext) || (focused === prevBtn && noPrev)) {
      var other = focused === nextBtn ? (noPrev ? backBtn : prevBtn) : (noNext ? backBtn : nextBtn);
      other.focus({ preventScroll: true });
    }
    prevBtn.disabled = noPrev;
    nextBtn.disabled = noNext;
  }
  function setHash(hash, state) {
    try { history.replaceState(state || null, "", hash ? location.pathname + location.search + hash : location.pathname + location.search); }
    catch (e) { /* a sandboxed frame */ }
    // The switch to the card list carries a passage, never a section (the card list has none).
    if (toCards) toCards.setAttribute("href", self + "?view=cards" + (/^#p-/.test(hash || "") ? hash : ""));
  }
  // Safari cuts a quote that holds a formula off at the height it takes the lines to have at first, through the last
  // of them. Laid out a second time it ends below its third line. Now and then Safari lays the whole page out again by
  // itself, and the quote is as at first: when its height is no longer the one it was left at, it is cut once more.
  // (Not without end, should another Safari not hold still.)
  var cutAt = 0, recuts = 0;
  var quoteWatch = safari && typeof ResizeObserver === "function" && new ResizeObserver(function () {
    setTimeout(function () {
      var quote = current && quoteOf(current), high = quote ? quote.offsetHeight : 0;
      if (high && Math.abs(high - cutAt) > 1 && !quote.closest(".is-open") && ++recuts < 20) clampText(current.el);
    }, 0);
  });
  function clampAnew(quote) {
    if (!safari || !quote || !quote.querySelector("math, .articles-math")) return;
    quote.style.webkitLineClamp = "4";
    void quote.offsetHeight;
    quote.style.webkitLineClamp = "";
    cutAt = quote.offsetHeight;
    if (!quoteWatch) return;
    quoteWatch.disconnect();
    quoteWatch.observe(quote);
  }
  // Shown whole, a quote with a long formula scrolls in its own box, as the formula does in the article, and not the
  // whole sheet with it.
  function fitQuote(quote, open) {
    if (!quote) return;
    var far = open && quote.scrollWidth > quote.clientWidth + 1;
    if (far) {
      quote.setAttribute("tabindex", "0");
      fade(quote);
      return;
    }
    quote.classList.remove("atlr-on-left", "atlr-on-right");
    quote.removeAttribute("tabindex");
    quote.scrollLeft = 0;
  }
  slot.addEventListener("scroll", function (e) {
    if (e.target.classList && e.target.classList.contains("articles-quote") && e.target.hasAttribute("tabindex")) fade(e.target);
  }, { capture: true, passive: true });
  function clampText(section) {
    var box = section.querySelector(".atlr-clamp");
    var more = section.querySelector(".atlr-more");
    if (!box || !more) return;
    box.classList.remove("is-open");
    more.textContent = "Show all";
    more.setAttribute("aria-expanded", "false");
    var quote = box.querySelector(".articles-quote");
    clampAnew(quote);
    fitQuote(quote, false);
    // Longer than three lines, or wider than the sheet, or a part of a sentence whose sentence "Show all" adds.
    more.hidden = !quote || (quote.scrollHeight <= quote.clientHeight + 2 && quote.scrollWidth <= quote.clientWidth + 2 &&
      !quote.querySelector(".articles-affix"));
  }
  function select(p, opts) {
    opts = opts || {};
    hidePeek();
    revealPanel();
    if (current && current !== p) {
      current.marks.forEach(function (m) { m.classList.remove("is-sel"); });
      current.el.hidden = true;
      if (current.row) current.row.removeAttribute("aria-current");
    }
    current = p;
    recuts = 0;
    p.marks.forEach(function (m) { m.classList.add("is-sel"); });
    // Beside the article the panel leaves out the passage's text, which is highlighted there.
    // A highlight the reader hides (inside a navigation box) does not count: its text is shown.
    p.el.classList.toggle("atlr-in-text", p.marks.some(function (m) { return m.getClientRects().length > 0; }));
    // "More detail" stays as the reader left it, from passage to passage, as the viewer's does.
    var detail = p.el.querySelector(".articles-detail");
    if (detail) detail.open = detailOpen;
    // Signing in from the panel comes back to this passage, not to the top of the article.
    each(p.el.querySelectorAll("a.articles-fb-signin[href]"), function (a) {
      var href = a.getAttribute("href"), at = href.indexOf("returnTo=");
      if (at >= 0) a.setAttribute("href", href.slice(0, at + 9) + encodeURIComponent(self + "#p-" + p.hex));
    });
    try { quoteAsInText(p); } catch (e) { /* the store's quote stays */ }
    p.el.hidden = false;
    restretch(p.el);
    if (p.row) p.row.setAttribute("aria-current", "true");
    index.hidden = true;
    nav.hidden = false;
    // The selected passage is about to be in view (it is scrolled there if it is not).
    if (p.sec && p.sec !== inView) { inView = p.sec; renderList(); }
    nameBack();
    missing.hidden = true;
    updateStepper();
    if (opts.hash !== false) setHash("#p-" + p.hex);
    else if (toCards) toCards.setAttribute("href", self + "?view=cards#p-" + p.hex);
    openSheet();
    if (!phone.matches) noteAnew();
    panel.scrollTop = 0;
    clampText(p.el);
    // articles.js makes a formula box wider than the panel focusable on resize.
    try { window.dispatchEvent(new Event("resize")); } catch (e) { /* old engines */ }
    // Noted at once: a tab behind the one in front hears of its own scroll only when one goes there, and if the window has
    // changed its width by then, the place would still be the top of the article.
    if (opts.scroll) { scrollToPassage(p, opts.smooth); if (!settling) noteAnew(); }
    else if (opts.reveal && p.marks.length) {
      // On a phone or in a narrow window the sheet must not cover the passage just chosen.
      var r = p.marks[0].getBoundingClientRect();
      if (r.top < headerH || r.top > window.innerHeight - sheetHeight() - 24) scrollToPassage(p, true);
    }
    placeBar();
    if (opts.focus) {
      var head = p.el.querySelector(".articles-p-h");
      if (head) head.focus({ preventScroll: true });
    }
  }
  function showIndex() {
    if (current) {
      current.marks.forEach(function (m) { m.classList.remove("is-sel"); });
      current.el.hidden = true;
      if (current.row) current.row.removeAttribute("aria-current");
    }
    var was = current;
    // Back to the section in view, which is the passage's own while it is on screen.
    inView = sectionAt();
    current = null;
    index.hidden = false;
    nav.hidden = true;
    mbar.hidden = true;
    renderList();
    setHash(sectionHash());
    return was;
  }
  function step(delta) {
    var list = visible();
    if (!list.length) return;
    var at = current ? list.indexOf(current) : -1;
    var next = at === -1 ? fromView(list, delta) : list[at + delta];
    if (next) select(next, { scroll: true, smooth: true });
  }
  // With nothing selected the arrows start where the reader is: the first passage of the
  // section in view or after it (right), the last one in it or before it (left).
  function fromView(list, delta) {
    var placed = list.filter(function (p) { return p.sec; });
    if (delta > 0) {
      for (var i = 0; i < placed.length; i++) if (placed[i].sec.at >= inView.at) return placed[i];
      return list[0];
    }
    for (var j = placed.length - 1; j >= 0; j--) if (placed[j].sec.at <= inView.at) return placed[j];
    return list[list.length - 1];
  }
  prevBtn.addEventListener("click", function () { step(-1); });
  nextBtn.addEventListener("click", function () { step(1); });
  backBtn.addEventListener("click", function () {
    var was = showIndex();
    // Its row, unless the reader has scrolled to another section meanwhile: then the heading.
    if (was && was.row && was.row.getClientRects().length) was.row.focus({ preventScroll: false });
    else if (tocHead) tocHead.focus({ preventScroll: true });
    else panel.focus({ preventScroll: true });
  });

  // ---- the article: click, keyboard, hover ----
  function markOf(target) {
    var mark = target && target.closest ? target.closest("mark.atl[data-p]") : null;
    return mark && art.contains(mark) ? mark : null;
  }
  art.addEventListener("click", function (e) {
    // The number of a note is followed and nothing else: to select its passage as well would scroll back to
    // the passage, and on a phone the sheet about it would lie over the note.
    if (isJump(e.target)) { if (phone.matches && !elsewhere(e)) closeSheet(); return; }
    var mark = markOf(e.target);
    if (!mark || mark.classList.contains("is-off")) return;
    var p = info[mark.getAttribute("data-p")];
    // Another link inside the passage still opens; the passage is selected as well. After a click of the
    // mouse the keys go on scrolling the article; without one (a screen reader's press) the panel is next.
    if (p) select(p, { focus: !phone.matches && !e.detail && !e.target.closest("a"), reveal: true });
  });
  // Chrome begins no selection at the first letters of something that can take the focus, and so a
  // statement could not be copied from its start: while the mouse is down its highlight cannot take it.
  art.addEventListener("pointerdown", function (e) {
    var mark = e.pointerType === "mouse" ? markOf(e.target) : null;
    if (!mark || !mark.hasAttribute("tabindex")) return;
    mark.removeAttribute("tabindex");
    var back = function () {
      window.removeEventListener("pointerup", back, true);
      window.removeEventListener("pointercancel", back, true);
      mark.setAttribute("tabindex", mark.classList.contains("is-off") ? "-1" : "0");
    };
    window.addEventListener("pointerup", back, true);
    window.addEventListener("pointercancel", back, true);
  });
  art.addEventListener("keydown", function (e) {
    if (e.key !== "Enter" && e.key !== " ") return;
    var mark = markOf(e.target);
    if (!mark || mark.getAttribute("role") !== "button") return;
    e.preventDefault();
    var p = info[mark.getAttribute("data-p")];
    if (p) select(p, { focus: true, reveal: true });
  });

  var hovered = null;
  function hoverOff() {
    if (hovered) hovered.marks.forEach(function (m) { m.classList.remove("is-hover"); });
    if (hovered && hovered.row) hovered.row.classList.remove("is-hover");
    hovered = null;
    hidePeek();
  }
  function hidePeek() {
    if (!peek.hidden) peek.hidden = true;
  }
  function showPeek(p, mark) {
    var st = STATUS[p.status];
    peek.textContent = "";
    var word = el("span", "atlr-peek-st", (st[0] ? st[0] + " " : "") + st[1]);
    word.setAttribute("data-status", p.status);
    peek.appendChild(word);
    if (p.lead) {
      peek.appendChild(document.createTextNode(" \u00b7 "));
      peek.appendChild(el("code", null, p.lead));
      if (p.more) peek.appendChild(document.createTextNode(" +" + p.more));
      if (p.rel) peek.appendChild(document.createTextNode(" \u00b7 " + p.rel));
    } else if (p.searched) {
      peek.appendChild(document.createTextNode(" \u00b7 searched " + p.searched + " libraries"));
    }
    var rects = mark.getClientRects();
    var r = rects.length ? rects[0] : mark.getBoundingClientRect();
    peek.hidden = false;
    var h = peek.offsetHeight, w = peek.offsetWidth;
    var top = r.top - h - 6;
    if (top < headerH + 4) top = r.bottom + 6;
    peek.style.top = Math.round(top) + "px";
    peek.style.left = Math.round(Math.max(8, Math.min(r.left, window.innerWidth - w - 8))) + "px";
  }
  function hoverOn(p, mark) {
    if (hovered !== p) {
      hoverOff();
      hovered = p;
      p.marks.forEach(function (m) { m.classList.add("is-hover"); });
    }
    if (mark && finePointer.matches && !phone.matches && current !== p) showPeek(p, mark);
    else hidePeek();
  }
  art.addEventListener("mouseover", function (e) {
    var mark = markOf(e.target);
    if (!mark || mark.classList.contains("is-off")) { hoverOff(); return; }
    var p = info[mark.getAttribute("data-p")];
    if (p) hoverOn(p, mark);
  });
  art.addEventListener("mouseleave", hoverOff);
  window.addEventListener("scroll", hidePeek, { passive: true });

  // ---- the index ----
  index.addEventListener("click", function (e) {
    var row = e.target.closest ? e.target.closest("a.atlr-row[data-p]") : null;
    if (!row) return;
    var p = info[row.getAttribute("data-p")];
    if (!p) return;
    e.preventDefault();
    select(p, { scroll: true, smooth: true, focus: true });
  });
  index.addEventListener("mouseover", function (e) {
    var row = e.target.closest ? e.target.closest("a.atlr-row[data-p]") : null;
    var p = row ? info[row.getAttribute("data-p")] : null;
    if (p) { hoverOn(p, null); row.classList.add("is-hover"); } else hoverOff();
  });
  index.addEventListener("mouseleave", hoverOff);

  // ---- the panel's own controls ----
  slot.addEventListener("click", function (e) {
    var more = e.target.closest ? e.target.closest(".atlr-more") : null;
    if (more) {
      var box = more.previousElementSibling;
      var open = !box.classList.contains("is-open");
      box.classList.toggle("is-open", open);
      if (!open) clampAnew(box.querySelector(".articles-quote"));
      fitQuote(box.querySelector(".articles-quote"), open);
      more.textContent = open ? "Show less" : "Show all";
      more.setAttribute("aria-expanded", open ? "true" : "false");
      return;
    }
    var copy = e.target.closest ? e.target.closest(".atlr-copy[data-p]") : null;
    if (!copy) return;
    var msg = copy.parentNode.querySelector(".atlr-copy-msg");
    var url = location.origin + self + "#p-" + copy.getAttribute("data-p");
    var say = function (words) { if (msg) msg.textContent = words; };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(url).then(function () { say("Link copied."); }, function () { say(url); });
    } else {
      say(url);
    }
  });

  // ---- keys: the left and right arrows step, Esc goes back one level ----
  function typing(target) {
    if (!target || !target.tagName) return false;
    // A player winds with them.
    if (/^(INPUT|TEXTAREA|SELECT|VIDEO|AUDIO)$/.test(target.tagName) || target.isContentEditable) return true;
    // A formula or table box that scrolls sideways keeps its arrow keys.
    return target.getAttribute("tabindex") === "0" && target.scrollWidth > target.clientWidth + 1;
  }
  document.addEventListener("keydown", function (e) {
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || typing(e.target)) return;
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault();
      step(e.key === "ArrowRight" ? 1 : -1);
    } else if (e.key === "Escape") {
      if (!peek.hidden) { hidePeek(); return; }
      if (current) {
        var was = showIndex();
        var back = was.stop;
        if (back && back.getAttribute("tabindex") === "0") back.focus({ preventScroll: false });
        else if (was.row && was.row.getClientRects().length) was.row.focus();
        else if (tocHead) tocHead.focus({ preventScroll: true });
        return;
      }
      if (html.classList.contains("atlr-sheet-open")) shutSheet();
    }
  });

  // ---- #p-<hex> links ----
  // ``back``: to the address of a passage that was chosen before, from a note, or by loading the page anew. It is chosen
  // still, or again, and the place is where one was (popstate, or the browser's own), not the passage; on a phone its
  // sheet stays closed.
  function fromHash(smooth, back) {
    var m = /^#p-([0-9a-f]{8,16})$/.exec(location.hash);
    if (!m) return false;
    var p = info[m[1]];
    if (back && p && p === current) return true;
    if (!p) {
      showIndex();
      missing.textContent = "No passage #" + m[1] + " on this page; here are its passages.";
      missing.hidden = false;
      // "Here are its passages": all of them, whatever section the page opened at.
      if (!listAll) { listAll = true; renderList(); }
      openSheet();
      return true;
    }
    if (!matches(p)) {
      active.status = null;
      active.library = null;
      active.central = false;
      applyFilter(true);
    }
    select(p, { scroll: !back, smooth: smooth, hash: false });
    if (back) closeSheet();
    return true;
  }
  window.addEventListener("hashchange", function () { fromHash(true, kept("shut", "boolean")); });

  // ---- images that do not load (offline) give way to their description ----
  // The description takes the image's own box (its width and height), so nothing below it moves. An icon
  // has no room for words: it keeps its place in the line, as its own short description or an empty box.
  // In a table, words need more room than a picture, which shrinks: what is too wide now is found again (fitWide).
  var stale = false;
  function refit() { stale = true; relayout(); }
  function imageOff(img) {
    if (!img || img.tagName !== "IMG" || img.classList.contains("atlr-img-off")) return;
    var w = Number(img.getAttribute("width")), h = Number(img.getAttribute("height"));
    var sized = w > 0 && h > 0, icon = sized && (w < 48 || h < 24), said = img.getAttribute("alt"), own = getComputedStyle(img);
    var alt = el("span", "atlr-img-alt", said || (icon ? "" : "Image not loaded (it loads from Wikimedia when online)."));
    if (icon) {
      alt.classList.add("is-icon");
      if (!said) { alt.style.width = w + "px"; alt.style.height = h + "px"; alt.style.verticalAlign = own.verticalAlign; }
    } else if (sized) {
      alt.classList.add("is-sized");
      // It stands in the line as the picture does and shrinks with a table's cell as the picture would.
      if (own.display === "block") alt.style.display = "block";
      alt.style.verticalAlign = own.verticalAlign;
      alt.style.maxWidth = w + "px";
      alt.style.minWidth = img.style.minWidth;
      alt.style.aspectRatio = w + " / " + h;
      alt.style.setProperty("--atlr-wide", w + "px");
    }
    img.classList.add("atlr-img-off");
    img.parentNode.insertBefore(alt, img.nextSibling);
    // One who had the picture before him, and no letter beside it, has its description there now.
    if (place && place.box === img) place.box = alt;
    refit();
    // Wikimedia now and then refuses one of the many pictures a page asks for at once: it is asked for once more.
    setTimeout(function () {
      img.addEventListener("load", function () {
        img.classList.remove("atlr-img-off");
        if (place && place.box === alt) place.box = img;
        if (alt.parentNode) alt.parentNode.removeChild(alt);
        refit();
      }, { once: true });
      img.loading = "eager";
      img.src = img.src;
    }, 2000 + 2000 * Math.random());
  }
  // A picture may shrink to its cell, so it counts for no width when a table sets its columns, and between
  // wide formulas a plot was left a strip of 28px. It keeps three fifths of its own width, up to 160px, and
  // an icon all of it; a table that has no room for that scrolls.
  each(art.querySelectorAll("td img[width], th img[width]"), function (img) {
    var own = Number(img.getAttribute("width"));
    if (own) img.style.minWidth = Math.min(own, Math.max(48, Math.min(own * 0.6, 160))) + "px";
  });
  art.addEventListener("error", function (e) { imageOff(e.target); }, true);
  // An image that failed before this script ran.
  each(art.querySelectorAll("img"), function (img) { if (img.complete && !img.naturalWidth) imageOff(img); });

  // ---- formulas and tables wider than the column scroll in their own box (and take keyboard focus) ----
  // Nothing else says that they do (a Mac shows no scroll bar), so such a box fades out at the side where it goes on,
  // as far in as something is missing there: where that is a table's border or a full stop, nothing turns grey.
  function fade(box) {
    var left = Math.round(box.scrollLeft), right = Math.round(box.scrollWidth - box.clientWidth - box.scrollLeft);
    [["left", left], ["right", right]].forEach(function (side) {
      var name = "atlr-on-" + side[0], far = Math.max(0, Math.min(side[1], 60)) + "px";
      box.classList.toggle(name, side[1] > 2);
      if (box.style.getPropertyValue("--" + name) !== far) box.style.setProperty("--" + name, far);
    });
  }
  art.addEventListener("scroll", function (e) { if (wide.indexOf(e.target) !== -1) fade(e.target); }, { capture: true, passive: true });
  // Where a highlighted formula in a line of text fades out, the band and the stroke of the text's own highlight would
  // show through behind it. So the ground of the page is laid between the two.
  function under(box) {
    var ground = box.parentNode;
    if (!ground.classList.contains("atlr-under")) {
      ground = el("span", "atlr-under");
      box.parentNode.insertBefore(ground, box);
      ground.appendChild(box);
    }
    ground.classList.add("is-wide");
  }
  var wide = [], broad = [], below = [], single = [];
  function fitWide() {
    // A box inside another one that is measured anew has nothing to scroll for that moment, and would start over.
    var across = wide.map(function (box) { return box.scrollLeft; });
    wide.forEach(function (box) {
      box.classList.remove("atlr-wide", "atlr-on-left", "atlr-on-right");
      if (box.parentNode.classList.contains("atlr-under")) box.parentNode.classList.remove("is-wide");
    });
    single.forEach(function (box) { box.classList.remove("atlr-single"); });
    broad.forEach(function (box) { box.classList.remove("atlr-broad"); });
    below.forEach(function (box) { box.classList.remove("atlr-below"); box.style.maxWidth = ""; });
    var style = getComputedStyle(art);
    var edge = art.getBoundingClientRect().left;
    var left = edge + parseFloat(style.paddingLeft) - 1;
    var right = edge + art.clientWidth - parseFloat(style.paddingRight) + 1;
    // A box beside the text that takes most of the column (two drawings side by side, a table) left the
    // lines next to it a few letters each, words broken in the middle; so did boxes on the left and on the
    // right at the same height. Such a box, the later of several, stands above the text instead.
    broad = [];
    var beside = [], column = right - left;
    each(art.querySelectorAll('.infobox, .sidebar, .floatright, .floatleft, .tright, .tleft, figure, table, [style*="float"]'), function (box) {
      var r = box.getBoundingClientRect();
      if (getComputedStyle(box).float === "none" || !r.width || box.parentNode.closest("td, th, figure") ||
          beside.concat(broad).some(function (other) { return other.contains(box); })) return;
      // A float never starts above an earlier one, so any that ends below this one's top stands beside it.
      var room = beside.reduce(function (free, other) {
        var q = other.getBoundingClientRect();
        return q.top < r.bottom && r.top < q.bottom ? free - q.width : free;
      }, column - r.width);
      if (r.width > column * 0.6 || room < Math.min(200, column * 0.4)) {
        box.classList.add("atlr-broad");
        broad.push(box);
      } else beside.push(box);
    });
    // A box with a single column (a proof, a listing) is as wide as its longest formula, and so were the lines of its
    // text, every one of them cut at the edge of a phone's screen. Its cells become plain blocks: the text has the
    // column's width, and only the formula scrolls.
    single = Array.prototype.filter.call(art.querySelectorAll("table"), function (box) {
      return Math.max(box.scrollWidth, box.getBoundingClientRect().width) > Math.min(column, box.parentNode.clientWidth) + 1 &&
        !box.parentNode.closest("table") &&
        Array.prototype.every.call(box.rows, function (row) { return row.cells.length < 2; });
    });
    single.forEach(function (box) { box.classList.add("atlr-single"); });
    // A formula beside such a box has what the box leaves of the line. A display formula that needs more was cut off
    // there: it stands below the box, if that is near. In a line of text it drops below the box by itself, and left
    // the column empty for as long as the box is: where that is far, it stays in its line, and scrolls.
    below = [];
    var stays = [], NEAR = 240;
    if (beside.length) {
      var held = null;
      each(art.querySelectorAll(".mwe-math-element-block"), function (box) {
        if (box.scrollWidth <= box.clientWidth + 1) return;
        var r = box.getBoundingClientRect(), foot = -Infinity, stands = false, gap = document.createRange();
        // Set below, it passes every such box before it in the article, the box's own margin included.
        beside.forEach(function (other) {
          if (!(other.compareDocumentPosition(box) & Node.DOCUMENT_POSITION_FOLLOWING)) return;
          var end = other.getBoundingClientRect().bottom + parseFloat(getComputedStyle(other).marginBottom);
          if (r.top < end) stands = true;
          foot = Math.max(foot, end);
        });
        if (!stands) return;
        // Formulas that follow one another without a word between them stay together.
        if (held) {
          gap.setStartAfter(held);
          gap.setEndBefore(box);
          if (/\S/.test(gap.toString())) held = null;
        }
        if (held || foot - r.top > NEAR || box.scrollWidth > right - Math.min(r.left, left + 40)) { held = box; return; }
        box.classList.add("atlr-below");
        below.push(box);
      });
      var widest = Math.max.apply(null, beside.map(function (box) { return box.getBoundingClientRect().width; }));
      each(art.querySelectorAll(".mwe-math-element-inline"), function (box) {
        var r = box.getBoundingClientRect();
        if (r.width < column - widest - 24 || !box.parentNode.closest(PIECE)) return;
        var line = box.parentNode.closest(PIECE), before = document.createRange();
        before.setStart(line, 0);
        before.setEndBefore(box);
        var pieces = before.getClientRects(), end = pieces.length ? pieces[pieces.length - 1].bottom : line.getBoundingClientRect().top;
        if (r.top - end <= NEAR) return;
        var room = beside.reduce(function (free, other) {
          var q = other.getBoundingClientRect();
          return q.top < r.top && end < q.bottom ? Math.min(free, column - q.width - 24) : free;
        }, column);
        if (room === column) return;
        room -= Math.max(0, line.getBoundingClientRect().left - left);
        if (room < 160) return;
        box.style.maxWidth = Math.floor(room) + "px";
        mark(box);
        // It stands below the box all the same? There the whole line is free.
        if (box.getBoundingClientRect().top - end > NEAR) {
          box.style.maxWidth = "";
          box.classList.remove("atlr-wide");
          return;
        }
        below.push(box);
        stays.push(box);
      });
    }
    var over = [];
    function scrolls(box) { return /^(auto|scroll)$/.test(getComputedStyle(box).overflowX); }
    // What sticks out inside something that scrolls can be reached there already. (Not in a box with a single column:
    // there the text would go along.)
    function reached(box) {
      for (var up = box.parentElement; up && up !== art; up = up.parentElement) {
        if (single.indexOf(up) === -1 && (over.indexOf(up) !== -1 || scrolls(up))) return true;
      }
      return false;
    }
    function mark(box) { box.classList.add("atlr-wide"); }
    // A table (or a box Wikipedia lays out as one) wider than the column was cut at the article's edge,
    // whole cells of it out of reach: the outermost one gets a box of its own to scroll in.
    each(art.querySelectorAll("table, .equation-box, .thumbinner"), function (box) {
      if (!box.getClientRects().length || scrolls(box)) return;
      var r = box.getBoundingClientRect();
      if ((r.right > right || r.left < left) && !reached(box)) over.push(box);
    });
    over.forEach(mark);
    // A formula's MathML can reach past its own box, so its extent is that of its contents.
    var range = document.createRange();
    var formulas = Array.prototype.filter.call(art.querySelectorAll(".mwe-math-element-inline"), function (box) {
      range.selectNodeContents(box);
      return Math.max(box.getBoundingClientRect().right, range.getBoundingClientRect().right) > right && !reached(box);
    });
    formulas.forEach(mark);
    over = over.concat(formulas, stays.filter(function (box) { return formulas.indexOf(box) === -1; }));
    // Display formulas, and on a phone tables and code, scroll sideways in their own box.
    each(art.querySelectorAll(".mwe-math-element-block, table, pre, .mw-highlight, .numblk"), function (box) {
      if (over.indexOf(box) === -1 && box.scrollWidth > box.clientWidth + 1 && getComputedStyle(box).overflowX !== "visible") over.push(box);
    });
    // Only a box that has something to scroll to is a stop for the keyboard. (One that still has keeps it throughout, or
    // it would lose the focus.)
    wide.forEach(function (box) { if (over.indexOf(box) === -1 || box.scrollWidth <= box.clientWidth + 1) box.removeAttribute("tabindex"); });
    // (A table that scrolls again after the phone was turned has its place back from the browser: it was noted as 0.)
    wide.forEach(function (box, i) { if (box.scrollLeft < across[i]) box.scrollLeft = across[i]; });
    over.forEach(function (box) {
      if (box.scrollWidth <= box.clientWidth + 1) return;
      if (box.matches("mark.atl .mwe-math-element-inline")) under(box);
      box.setAttribute("tabindex", "0");
      fade(box);
    });
    wide = over;
  }

  // ---- layout changes ----
  var timer = null;
  var lastWidth = 0;
  function rewrap() {
    var turned = art.clientWidth !== lastWidth;
    if (!turned) {
      // Beside a side list that was opened, too, the lines have broken anew.
      if (!stale) return restretch(art);
      // Only a picture has failed: the place is where the reader is now, who may be in the middle of a scroll.
      notePlace();
    }
    lastWidth = art.clientWidth;
    stale = false;
    fitWide();
    restretch(art);
    // On the way to a passage it is the passage that counts: at once where the lines have broken anew, else where the
    // way ends (settle).
    if (!settling) keepPlace();
    else if (turned) scrollToPassage(settling, false);
    if (turned && current) {
      if (current.el.querySelector(".atlr-clamp.is-open")) fitQuote(quoteOf(current), true);
      else clampText(current.el);
    }
  }
  function relayout() {
    clearTimeout(timer);
    timer = setTimeout(function () {
      measure();
      rewrap();
      followReader(false);
      placeBar();
    }, 100);
  }
  window.addEventListener("resize", relayout);
  if (typeof ResizeObserver === "function") new ResizeObserver(relayout).observe(art);
  if (phone.addEventListener) phone.addEventListener("change", function () {
    // The column may be as wide on this side of the limit as on the other, but what stands above the text is not as high:
    // the lines are somewhere else, as after any other turn (rewrap).
    lastWidth = 0;
    if (!phone.matches) closeSheet();
    // Turned back: the passage chosen is still so, and the sheet shows it again. Not where the sheet was closed, or the
    // list beside the article hidden, or where one is at a note, which it would lie over.
    else if (current && /^#p-/.test(location.hash) && !closed() && !document.body.classList.contains("atlr-no-panel")) openSheet();
    relayout();
  });

  lastWidth = art.clientWidth;
  fitWide();
  inView = sectionAt();
  applyFilter(false);
  // Not before the list is down to the section in view: the hundreds of rows that a long article has besides
  // need no layout then.
  order.forEach(function (p) {
    try { rowAsInText(p); } catch (e) { /* the quote stays */ }
    try { if (p.stop) describedBy(p, p.stop); } catch (e) { /* named by its words alone */ }
  });
  if (!fromHash(false, kept("shut", "boolean"))) updateStepper();
  // The browser's own jump to #p-<hex> happens before layout settles: place the passage again.
  // Not when the reader has gone on meanwhile (a video's still picture can hold the load up for seconds).
  window.addEventListener("load", function () {
    measure();
    if (current && /^#p-/.test(location.hash) && !readerMoved) {
      if (!kept("shut", "boolean")) scrollToPassage(current, false);
      // The browser gives the focus to what the address names, which would frame the passage's first piece alone.
      if (document.activeElement === current.marks[0]) current.marks[0].blur();
    }
    followReader(false);
    placeBar();
  });
  // Now that the sheet is out of sight it may slide: before, it slid away while the page loaded.
  setTimeout(function () { html.classList.add("atlr-slides"); }, 50);

  // On paper the page is in the light theme: dark on white, whatever the screen shows.
  var printed = null;
  window.addEventListener("beforeprint", function () {
    if (html.getAttribute("data-theme") !== "dark") return;
    printed = "dark";
    html.setAttribute("data-theme", "light");
    followTheme();
  });
  window.addEventListener("afterprint", function () {
    if (printed) html.setAttribute("data-theme", printed);
    printed = null;
  });
})();
