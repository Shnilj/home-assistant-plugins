/* Boodschappen UI. Plain JS, no build step. Every URL is relative (ingress). */
(function () {
  "use strict";

  var state = null;
  var view = "list";
  var openTicket = null;
  var ticketCache = {};

  var CHECK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12l5 5 9-10"/></svg>';
  var PLUS = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>';
  var CROSS = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>';
  var TICK = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12l5 5 9-10"/></svg>';
  var RECEIPT = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 3h12v18l-3-2-3 2-3-2-3 2zM9 8h6M9 12h6"/></svg>';
  var CHEVRON = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>';
  var DAYS = ["zo", "ma", "di", "wo", "do", "vr", "za"];
  var MONTHS = ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"];

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function day(iso) {
    if (!iso) { return ""; }
    var d = new Date(String(iso).slice(0, 10) + "T12:00:00");
    if (isNaN(d)) { return iso; }
    var year = d.getFullYear() === new Date().getFullYear() ? "" : " " + d.getFullYear();
    return DAYS[d.getDay()] + " " + d.getDate() + " " + MONTHS[d.getMonth()] + year;
  }
  function euro(n) { return "€ " + Number(n || 0).toFixed(2).replace(".", ","); }

  function api(method, path, body) {
    return fetch(path, {
      method: method,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined
    }).then(function (resp) {
      return resp.json().catch(function () { return {}; }).then(function (data) {
        if (!resp.ok) { throw new Error(data.error || ("Fout " + resp.status)); }
        return data;
      });
    });
  }

  var toastTimer = null;
  function toast(text) {
    var el = document.getElementById("toast");
    el.textContent = text;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.hidden = true; }, 3200);
  }

  var busyTimer = null;
  function load() {
    if (view === "insights") { loadInsights(); }
    if (view === "regulars" && productsMode === "promos") { loadPromos(); }
    return api("GET", "api/state").then(function (data) {
      state = data;
      render();
      // While the add-on is busy, follow along every few seconds.
      clearTimeout(busyTimer);
      if (state.status && state.status.syncing) { busyTimer = setTimeout(load, 3000); }
    })
      .catch(function (err) { toast(err.message); });
  }
  function act(promise) {
    return promise.then(function (data) { if (data && data.summary) { state = data; render(); } })
      .catch(function (err) { toast(err.message); });
  }

  // -- pieces ------------------------------------------------------------

  function ring(done, total) {
    var r = 25, c = 2 * Math.PI * r;
    var part = total ? Math.max(0, Math.min(1, done / total)) * c : 0;
    return '<svg width="60" height="60" viewBox="0 0 60 60" role="img" aria-label="' + done + " van " + total + ' gekocht">' +
      '<circle class="hs-ring-track" cx="30" cy="30" r="25" fill="none" stroke-width="7"/>' +
      (part ? '<circle class="hs-ring-fill" cx="30" cy="30" r="25" fill="none" stroke-width="7" stroke-linecap="round" stroke-dasharray="' + part.toFixed(1) + " " + c.toFixed(1) + '" transform="rotate(-90 30 30)"/>' : "") +
      '<text class="hs-ring-text" x="30" y="34" text-anchor="middle">' + done + "/" + total + "</text></svg>";
  }

  function notices(onTickets) {
    var s = state.status, out = "";
    if (!s.ai) {
      out += '<div class="notice is-warning"><h2>Geen Claude API-key</h2><p>Zonder sleutel kan de add-on geen gedeelde tickets lezen en worden ticketlijnen enkel op woorden vergeleken. Vul hem in bij de opties van de add-on.</p></div>';
    }
    if (!s.lidl_configured) {
      if (onTickets) {
        out += '<div class="notice"><h2>Lidl Plus ophalen staat uit</h2><p>Optioneel: koppel je Lidl Plus-account en de add-on haalt je Lidl-tickets elk uur zelf op. Delen werkt ook zonder.</p>' +
          '<div><button class="pill-button" type="button" data-lidl-connect>Koppel Lidl Plus</button></div></div>';
      }
    } else if (s.lidl === "auth" || s.lidl === "error") {
      out += '<div class="notice is-warning"><h2>Lidl Plus werkt niet</h2><p>' + esc(s.error) + "</p>" +
        (onTickets ? '<div><button class="pill-button" type="button" data-lidl-connect>Opnieuw koppelen</button></div>' : "") + "</div>";
    }
    if (onTickets) {
      if (!s.ah_configured) {
        out += '<div class="notice"><h2>Albert Heijn ophalen staat uit</h2><p>Optioneel: koppel je AH-account en de add-on haalt je kassabonnen elk uur zelf op.</p>' +
          '<div><button class="pill-button" type="button" data-ah-connect>Koppel Albert Heijn</button></div></div>';
      } else if (s.ah === "auth" || s.ah === "error") {
        out += '<div class="notice is-warning"><h2>Albert Heijn werkt niet</h2><p>' + esc(s.ah_error) + "</p>" +
          '<div><button class="pill-button" type="button" data-ah-connect>Opnieuw koppelen</button></div></div>';
      }
    }
    if (!s.list_ok) {
      out += '<div class="notice is-warning"><h2>De lijst ' + esc(s.entity) + " is niet bereikbaar</h2><p>" + esc(s.error || "Controleer de entiteit in de opties.") + "</p></div>";
    }
    return out;
  }

  function summaryCard() {
    var s = state.summary, last = s.last_receipt;
    var parts = [
      [s.by_ticket, "data-1", "Via ticket"],
      [s.done - s.by_ticket, "data-2", "Zelf afgevinkt"],
      [s.open, "data-3", "Open"]
    ];
    var bar = s.total ? '<div class="hs-stack" aria-hidden="true">' + parts.filter(function (p) { return p[0] > 0; }).map(function (p) {
      return '<span class="hs-' + p[1].replace("data-", "d") + '" style="flex:' + p[0] + '"></span>';
    }).join("") + "</div>" +
      '<div class="hs-legend">' + parts.filter(function (p) { return p[0] > 0 || p[2] === "Open"; }).map(function (p) {
        return '<span><i class="hs-dot hs-' + p[1].replace("data-", "d") + '"></i>' + p[2] + " <b>" + p[0] + "</b></span>";
      }).join("") + "</div>" : "";
    var foot = last ? '<div class="hs-summary-foot">Laatste ticket: <b>' + esc(last.store) + "</b> · " + esc(day(last.date)) + " · " + last.count + " artikels · " + euro(last.total) + "</div>" : "";
    return '<section class="hs-summary">' +
      '<div class="hs-summary-top"><div><div class="hs-eyebrow">Op de lijst</div>' +
      '<div class="hs-figure"><span class="hs-figure-n">' + s.open + '</span><span class="hs-figure-label">te kopen</span></div></div>' +
      (s.total ? ring(s.done, s.total) : "") + "</div>" + bar + foot + "</section>";
  }

  function question() {
    var q = state.question;
    if (!q) { return ""; }
    var more = state.questions > 1 ? " · nog " + (state.questions - 1) : "";
    return '<div class="hs-prompt"><span class="hs-prompt-icon">' + RECEIPT + "</span>" +
      '<span class="hs-prompt-text"><span class="hs-prompt-title">' + esc(q.raw) + "</span>" +
      '<span class="hs-prompt-sub">Is dit ' + esc(q.product_name) + "? Afgevinkt: " + esc(q.summary) + esc(more) + "</span></span>" +
      '<button class="hs-round" type="button" data-answer="no" data-q="' + esc(q.id) + '" aria-label="Nee, terug op de lijst">' + CROSS + "</button>" +
      '<button class="hs-round is-accent" type="button" data-answer="yes" data-q="' + esc(q.id) + '" aria-label="Ja, onthouden">' + TICK + "</button></div>";
  }

  var CART = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 4h2l2.4 10.5a1 1 0 0 0 1 .8h8.9a1 1 0 0 0 1-.8L20 8H6.2"/><circle cx="9" cy="19.5" r="1.2"/><circle cx="17" cy="19.5" r="1.2"/></svg>';

  // Two boxes per item: left "in the cart" (kept by the add-on), right
  // "bought" (Home Assistant's own done). By hand, bought only after cart;
  // a ticket ticks bought straight away.
  function row(item, done) {
    var sub = done && item.raw ? '<span class="hs-row-sub">' + esc(item.raw) + (item.date ? " · " + esc(day(item.date)) : "") + "</span>" : "";
    var cart = done ? '<span class="cart-spacer" aria-hidden="true"></span>' :
      '<button class="hs-check cart-check" type="button" role="checkbox" aria-checked="' + (item.in_cart ? "true" : "false") + '" data-cart="' + esc(item.uid) + '" aria-label="' + esc(item.summary) + (item.in_cart ? " uit je winkelwagen halen" : " in je winkelwagen") + '">' + CART + "</button>";
    var canTick = done || item.in_cart;
    var tick = '<button class="done-check" type="button" role="checkbox" aria-checked="' + (done ? "true" : "false") + '" data-uid="' + esc(item.uid) + '"' +
      (canTick ? "" : ' aria-disabled="true"') + ' aria-label="' + esc(item.summary) + (done ? " terugzetten" : canTick ? " afvinken als gekocht" : " afvinken: leg het eerst in je winkelwagen") + '">' + CHECK + "</button>";
    return '<div class="hs-row' + (done ? " is-done" : "") + (item.in_cart ? " is-in-cart" : "") + '">' + cart +
      '<button class="row-button" type="button" data-item="' + esc(item.uid) + '" data-summary="' + esc(item.summary) + '" aria-label="' + esc(item.summary) + ' aanpassen of verwijderen">' +
      '<span class="hs-row-main"><span class="hs-row-name">' + esc(item.summary) + "</span>" + sub + "</span></button>" + tick + "</div>";
  }

  function renderList() {
    var toBuy = state.open.filter(function (i) { return !i.in_cart; });
    var inCart = state.open.filter(function (i) { return i.in_cart; });
    var open = toBuy.map(function (i) { return row(i, false); }).join("") ||
      '<div class="empty-row">' + (inCart.length ? "Alles ligt in je winkelwagen." : "Niets meer te kopen.") + "</div>";
    var cart = inCart.map(function (i) { return row(i, false); }).join("");
    var done = state.done.map(function (i) { return row(i, true); }).join("");
    return notices(false) + summaryCard() + question() + promoTeaser() +
      '<form class="add-row" id="add-form">' +
      '<input id="add-input" type="text" autocomplete="off" role="combobox" aria-controls="add-suggest" aria-expanded="false" placeholder="Iets toevoegen" aria-label="Iets toevoegen aan de lijst">' +
      '<button class="hs-round is-accent" type="submit" aria-label="Toevoegen">' + PLUS + "</button>" +
      '<button class="hs-round" type="button" data-pick-receipt aria-label="Ticket toevoegen (foto of PDF)" title="Ticket toevoegen">' + RECEIPT + "</button></form>" +
      '<div id="add-suggest" hidden></div>' +
      '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>Te kopen</span><span>' + toBuy.length + "</span></div>" +
      '<div class="hs-group">' + open + "</div></div>" +
      (cart ? '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>In je winkelwagen</span>' +
        '<button class="text-button eyebrow-button" type="button" data-checkout>Alles afvinken (' + inCart.length + ")</button></div>" +
        '<div class="hs-group">' + cart + "</div></div>" : "") +
      (done ? '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>Gekocht</span><span>Tik ✓ om terug te zetten</span></div><div class="hs-group">' + done + "</div></div>" : "") +
      '<p class="list-hint">Links: in je winkelwagen. Rechts: gekocht. Een ticket vinkt rechts vanzelf af.</p>';
  }

  // Suggestions under the add field: a handful, the closest and most bought first.
  var MAX_SUGGESTIONS = 5;
  function suggestions(text) {
    var q = plain(text).trim();
    if (!q) { return []; }
    var ranked = [[], [], []];
    (state.product_names || []).forEach(function (name) {
      var n = plain(name), at = n.indexOf(q);
      if (at === -1) { return; }
      ranked[at === 0 ? 0 : /[^a-z0-9]/.test(n.charAt(at - 1)) ? 1 : 2].push(name);
    });
    return ranked[0].concat(ranked[1], ranked[2]).slice(0, MAX_SUGGESTIONS);
  }
  function paintSuggestions() {
    var field = document.getElementById("add-input"), box = document.getElementById("add-suggest");
    if (!field || !box) { return; }
    var names = suggestions(field.value);
    var listed = state.open.map(function (i) { return plain(i.summary); });
    box.hidden = !names.length;
    field.setAttribute("aria-expanded", String(names.length > 0));
    box.innerHTML = names.length ? '<div class="hs-group">' + names.map(function (name) {
      if (listed.indexOf(plain(name)) !== -1) {
        return '<div class="hs-row"><span class="hs-row-main"><span class="hs-row-name">' + esc(name) + '</span><span class="hs-row-sub">Staat al op de lijst</span></span></div>';
      }
      return '<div class="hs-row"><button class="row-button" type="button" data-suggest="' + esc(name) + '"><span class="hs-row-main"><span class="hs-row-name">' + esc(name) + "</span></span>" + PLUS + "</button></div>";
    }).join("") + "</div>" : "";
  }
  document.addEventListener("input", function (event) {
    if (event.target.id === "add-input") { paintSuggestions(); }
  });
  // On a phone the keyboard covers half the page: bring the field to the top.
  document.addEventListener("focusin", function (event) {
    if (event.target.id !== "add-input" || restoring || !window.matchMedia("(pointer: coarse)").matches) { return; }
    setTimeout(function () {
      var form = document.getElementById("add-form");
      if (form) { form.scrollIntoView({ block: "start" }); }
    }, 300);
  });

  // -- products: the overview, combining and fixing -----------------------

  var productsMode = "regular";      // "regular" | "promos" | "all"
  var allProducts = null;
  var productQuery = "";
  var productSort = "times";         // "times" | "name" | "last"
  var selecting = false;
  var selected = {};

  function loadProducts() {
    return api("GET", "api/products/overview").then(function (d) {
      allProducts = d.products || [];
      render();
    }).catch(function (err) { toast(err.message); });
  }
  function refreshProducts() {
    return Promise.all([load(), loadProducts()]);
  }
  function selectedIds() { return Object.keys(selected).filter(function (k) { return selected[k]; }); }

  function renderProductsTab() {
    var seg = '<div class="hs-segmented" role="group" aria-label="Weergave">' +
      '<button type="button" data-products-mode="regular" aria-pressed="' + (productsMode === "regular") + '">Vaak gekocht</button>' +
      '<button type="button" data-products-mode="all" aria-pressed="' + (productsMode === "all") + '">Alle</button>' +
      '<button type="button" data-products-mode="promos" aria-pressed="' + (productsMode === "promos") + '">Promo’s</button></div>';
    return seg + (productsMode === "regular" ? renderRegulars() : productsMode === "promos" ? renderPromos() : renderAllProducts());
  }

  // -- promotions --------------------------------------------------------

  var promos = null;
  var promoFilter = "mine";          // "mine" (what you often buy) | "all"
  var promoStore = "";               // "" | "Albert Heijn" | "Lidl"
  var promoQuery = "";
  var SOURCES = { ah: "AH-bonus", coupons: "Lidl Plus-coupons", folder: "Lidl-folder" };

  function loadPromos() {
    return api("GET", "api/promos").then(function (d) { promos = d; render(); })
      .catch(function (err) { toast(err.message); });
  }
  function dayLong(iso) { return iso ? day(iso) : ""; }
  function validity(o) {
    var now = new Date(), today = now.getFullYear() + "-" + ("0" + (now.getMonth() + 1)).slice(-2) + "-" + ("0" + now.getDate()).slice(-2);
    if (o.start && o.start > today) { return "vanaf " + dayLong(o.start) + (o.end ? " t.e.m. " + dayLong(o.end) : ""); }
    return o.end ? "t.e.m. " + dayLong(o.end) : "";
  }
  function activateIn(o) { return o.store === "Lidl" ? "Lidl Plus-app" : "AH-app"; }

  function renderPromos() {
    if (promos === null) { return '<div class="notice"><p>Laden…</p></div>'; }
    if (!promos.on) {
      return '<div class="notice"><h2>Promo’s zoeken staat uit</h2><p>Zet de optie “Promo’s zoeken” aan bij de opties van de add-on.</p></div>';
    }
    if (!promos.ready) {
      return '<div class="notice"><h2>Nog geen winkel gekoppeld</h2><p>Koppel Albert Heijn of Lidl Plus bij Tickets. Daarna zoekt de add-on elke dag promo’s voor wat je geregeld koopt.</p></div>';
    }
    var busy = state.status.syncing;
    var mine = promos.offers.filter(function (o) { return o.products.length; }).length;
    var names = Object.keys(promos.sources);
    var foot = names.map(function (n) {
      return SOURCES[n] + ": <b>" + (promos.sources[n].ok ? promos.sources[n].count : "mislukt") + "</b>";
    }).join(" · ");
    var head = '<section class="hs-summary"><div class="hs-summary-top"><div><div class="hs-eyebrow">Promo’s voor jou</div>' +
      '<div class="hs-figure"><span class="hs-figure-n">' + mine + '</span><span class="hs-figure-label">van ' + promos.offers.length + " promo’s</span></div></div>" +
      '<button class="pill-button is-quiet" type="button" data-promos-search' + (busy ? " disabled" : "") + ">" + (busy ? "Bezig…" : "Nu zoeken") + "</button></div>" +
      '<div class="hs-summary-foot">' + (foot ? foot + "<br>" : "") + "Voor wat je de laatste " + promos.days + " dagen minstens twee keer kocht." +
      (promos.checked ? " Gezocht " + esc(day(promos.checked)) + " " + esc(promos.checked.slice(11, 16)) + "." : "") + "</div></section>";
    if (busy && state.status.task) {
      head += '<div class="notice"><div class="task-head"><span class="spinner" aria-hidden="true"></span><h2>' + esc(state.status.task.name) + "</h2>" +
        (state.status.task.total ? '<span class="task-count">' + (state.status.task.done || 0) + "/" + state.status.task.total + "</span>" : "") + "</div></div>";
    }
    names.forEach(function (n) {
      if (!promos.sources[n].ok) {
        head += '<div class="notice is-warning"><h2>' + SOURCES[n] + " lukte niet</h2><p>" + esc(promos.sources[n].error) + "</p></div>";
      }
    });
    if (promos.offers.length) {
      head += segment("Filter", "data-promo-filter", promoFilter, [["mine", "Vaak gekocht"], ["all", "Alle promo’s"]]);
      if (promoFilter === "all") {
        head += '<form id="promo-search-form" class="add-row" role="search"><input id="promo-search" type="search" autocomplete="off" placeholder="Zoek een promo" aria-label="Zoek een promo" value="' + esc(promoQuery) + '"></form>';
        if (promoStores().length > 1) {
          head += segment("Winkel", "data-promo-store", promoStore, [["", "Alle winkels"], ["Albert Heijn", "Albert Heijn"], ["Lidl", "Lidl"]]);
        }
      }
    }
    var muted = promoFilter === "mine" && promos.muted.length ? '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>Geen promo’s voor</span></div><div class="hs-group">' +
      promos.muted.map(function (p) {
        return '<div class="hs-row"><span class="hs-row-main"><span class="hs-row-name">' + esc(p.name) + '</span></span><button class="text-button" type="button" data-promo-unmute="' + esc(p.id) + '">Weer tonen</button></div>';
      }).join("") + "</div></div>" : "";
    return head + '<div id="promo-rows" class="view">' + promoRowsHtml() + "</div>" + muted;
  }

  function segment(label, attr, current, options) {
    return '<div class="hs-segmented" role="group" aria-label="' + label + '">' + options.map(function (o) {
      return '<button type="button" ' + attr + '="' + o[0] + '" aria-pressed="' + (o[0] === current) + '">' + o[1] + "</button>";
    }).join("") + "</div>";
  }
  function promoStores() {
    return ["Albert Heijn", "Lidl"].filter(function (s) { return promos.offers.some(function (o) { return o.store === s; }); });
  }
  function plain(text) { return String(text).toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, ""); }

  function promoRowsHtml() {
    var all = promoFilter === "all", stores = promoStores();
    var words = all ? plain(promoQuery).split(/\s+/).filter(Boolean) : [];
    // A store that has nothing this time must not leave the page empty.
    var only = all && stores.length > 1 ? promoStore : "";
    var shown = promos.offers.filter(function (o) {
      if (!all && !o.products.length) { return false; }
      if (only && o.store !== only) { return false; }
      var hay = plain([o.title, o.deal, o.detail].concat(o.products.map(function (p) { return p.name; })).join(" "));
      return words.every(function (w) { return hay.indexOf(w) !== -1; });
    });
    if (!shown.length) {
      return '<div class="notice"><p>' + (!promos.checked && !promos.offers.length ? "Er is nog niet gezocht. Dat gebeurt elke dag vanaf 9 uur, of tik op Nu zoeken."
        : words.length ? "Geen promo’s gevonden voor “" + esc(promoQuery) + "”."
        : promos.offers.length ? "Nu geen promo’s voor wat je geregeld koopt." : "Er zijn nu geen promo’s gevonden.") + "</p></div>";
    }
    var body = "";
    stores.forEach(function (store) {
      var rows = shown.filter(function (o) { return o.store === store; });
      if (!rows.length) { return; }
      if (!all) { rows.sort(function (a, b) { return a.products[0].name.localeCompare(b.products[0].name) || a.title.localeCompare(b.title); }); }
      body += '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>' + esc(store) + "</span><span>" + rows.length + '</span></div><div class="hs-group">' +
        rows.map(all ? promoRowAll : promoRow).join("") + "</div></div>";
    });
    return body;
  }

  function promoDeal(o) {
    var value = o.deal || (o.price != null ? euro(o.price) : "");
    return '<span class="promo-deal">' + (value ? '<span class="saving">' + esc(value) + "</span>" : "") +
      '<span class="promo-when">' + esc(validity(o)) + (o.activate ? " · eerst activeren" : "") + "</span></span>";
  }
  function promoAddButton(o) {
    var p = o.products[0], name = p ? p.name : o.title;
    if (p ? p.on_list : o.on_list) {
      return '<span class="hs-round" aria-label="Staat al op de lijst" title="Staat al op de lijst">' + TICK + "</span>";
    }
    return '<button class="hs-round" type="button" ' + (p ? 'data-add-product="' + esc(p.id) : 'data-promo-add="' + esc(o.id)) + '" aria-label="' + esc(name) + ' op de lijst zetten">' + PLUS + "</button>";
  }

  // In the full list the store's own title leads; what you buy yourself is a tag.
  function promoRowAll(o) {
    var many = o.products.length > 1;
    return '<div class="hs-row promo-row"><button class="row-button" type="button" data-promo="' + esc(o.id) + '">' +
      '<span class="hs-row-main"><span class="promo-name">' + esc(o.title) + "</span>" +
      (o.products.length ? '<span class="promo-title">Vaak gekocht: ' + esc(o.products.map(function (p) { return p.name; }).join(", ")) + "</span>" : "") +
      promoDeal(o) + "</span>" + (many ? CHEVRON : "") + "</button>" + (many ? "" : promoAddButton(o)) + "</div>";
  }

  function promoRow(o) {
    var names = o.products.map(function (p) { return p.name; }).join(", ");
    var add = o.products.length === 1 ? promoAddButton(o) : "";
    return '<div class="hs-row promo-row"><button class="row-button" type="button" data-promo="' + esc(o.id) + '">' +
      '<span class="hs-row-main"><span class="hs-row-name">' + esc(names) + "</span>" +
      '<span class="promo-title">' + esc(o.title) + "</span>" +
      promoDeal(o) + "</span>" +
      (add ? "" : CHEVRON) + "</button>" + add + "</div>";
  }

  function openPromo(id) {
    var o = (promos.offers || []).filter(function (x) { return x.id === id; })[0];
    if (!o) { closeSheet(); return; }
    sheet = { mode: "promo", raw: null, pid: null, name: o.title, query: "", offer: id };
    var facts = [];
    if (o.deal) { facts.push(["Actie", o.deal]); }
    if (o.price != null) { facts.push(["Promoprijs", euro(o.price)]); }
    if (validity(o)) { facts.push(["Geldig", validity(o)]); }
    if (o.detail) { facts.push(["Info", o.detail]); }
    openSheet('<div class="sheet-head"><div><div class="hs-eyebrow">' + esc(o.store) + " · " +
      ({ bonus: "Bonus", personal: "Persoonlijke bonus", coupon: "Coupon", folder: "Folder" }[o.source] || "") + "</div>" +
      '<h2 id="sheet-title" class="sheet-title">' + esc(o.title) + "</h2></div>" +
      '<button class="hs-round" type="button" data-close-sheet aria-label="Sluiten">' + CROSS + "</button></div>" +
      '<dl class="share-facts">' + facts.map(function (f) { return "<dt>" + f[0] + "</dt><dd>" + esc(f[1]) + "</dd>"; }).join("") + "</dl>" +
      (o.activate ? '<p class="sheet-note">Activeer deze eerst zelf in de ' + activateIn(o) + ". De add-on doet dat niet.</p>" : "") +
      (o.products.length ? "" : '<div class="sheet-actions">' + (o.on_list ? '<span class="sheet-note">Staat al op de lijst</span>'
        : '<button class="pill-button" type="button" data-promo-add="' + esc(o.id) + '">Op de lijst</button>') + "</div>") +
      o.products.map(function (p) {
        return '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>Voor ' + esc(p.name) + '</span></div><div class="sheet-actions">' +
          (p.on_list ? '<span class="sheet-note">Staat al op de lijst</span>' : '<button class="pill-button" type="button" data-add-product="' + esc(p.id) + '">Op de lijst</button>') +
          '<span class="button-row"><button class="text-button" type="button" data-promo-wrong="' + esc(p.id) + '">Hoort niet bij elkaar</button>' +
          '<button class="text-button" type="button" data-promo-mute="' + esc(p.id) + '">Geen promo’s hiervoor</button></span></div></div>';
      }).join(""));
  }

  function promoAct(path, body, text) {
    api("POST", path, body).then(function (d) { promos = d; closeSheet(); load(); toast(text); })
      .catch(function (err) { toast(err.message); });
  }

  function promoTeaser() {
    var n = state.summary.promos;
    if (!n) { return ""; }
    return '<div class="hs-group"><div class="hs-row"><button class="row-button" type="button" data-open-promos><span class="hs-row-main"><span class="hs-row-name">' +
      (n === 1 ? "1 promo voor jou" : n + " promo’s voor jou") + '</span><span class="hs-row-sub">Op wat je geregeld koopt</span></span>' + CHEVRON + "</button></div></div>";
  }

  function productMatches(p, q) {
    if (!q) { return true; }
    var hay = (p.name + " " + p.texts.map(function (t) { return t.raw; }).join(" ")).toLowerCase()
      .normalize("NFD").replace(/[\u0300-\u036f]/g, "");
    return q.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").split(/\s+/).filter(Boolean)
      .every(function (w) { return hay.indexOf(w) !== -1; });
  }

  function productRowsHtml() {
    var list = (allProducts || []).filter(function (p) { return productMatches(p, productQuery); });
    list.sort(function (a, b) {
      if (productSort === "times") { return b.times - a.times || a.name.localeCompare(b.name); }
      if (productSort === "last") { return String(b.last || "").localeCompare(String(a.last || "")); }
      return a.name.localeCompare(b.name);
    });
    if (!list.length) { return '<div class="hs-group"><div class="empty-row">Geen producten gevonden.</div></div>'; }
    return '<div class="hs-group">' + list.map(function (p) {
      var tag = p.unnamed ? '<span class="tag-unsure">tekst</span>' : p.unsure ? '<span class="tag-unsure">gok</span>' : "";
      var sub = p.times + "× · " + p.texts.length + (p.texts.length === 1 ? " tickettekst" : " ticketteksten") +
        (p.last ? " · laatst " + esc(shortDay(p.last)) : "");
      var main = '<span class="hs-row-main"><span class="hs-row-name">' + esc(p.name) + tag + '</span><span class="hs-row-sub">' + sub + "</span></span>" +
        (p.unit_price != null ? '<span class="hs-row-value">' + euro(p.unit_price) + "</span>" : "");
      if (selecting) {
        var on = !!selected[p.id];
        return '<div class="hs-row"><button class="hs-check" type="button" role="checkbox" aria-checked="' + on + '" data-select="' + esc(p.id) + '" aria-label="' + esc(p.name) + ' selecteren">' + CHECK + "</button>" + main + "</div>";
      }
      return '<div class="hs-row"><button class="row-button" type="button" data-product="' + esc(p.id) + '">' + main + CHEVRON + "</button></div>";
    }).join("") + "</div>";
  }

  function renderAllProducts() {
    if (allProducts === null) { return '<div class="notice"><p>Laden…</p></div>'; }
    var unnamed = allProducts.filter(function (p) { return p.unnamed; }).length;
    var unsure = allProducts.filter(function (p) { return p.unsure; }).length;
    var sorts = [["times", "Vaakst"], ["name", "A–Z"], ["last", "Recent"]].map(function (o) {
      return '<button type="button" data-product-sort="' + o[0] + '" aria-pressed="' + (productSort === o[0]) + '">' + o[1] + "</button>";
    }).join("");
    return '<section class="hs-summary"><div class="hs-summary-top"><div><div class="hs-eyebrow">Alle producten</div>' +
      '<div class="hs-figure"><span class="hs-figure-n">' + allProducts.length + '</span><span class="hs-figure-label">producten</span></div></div>' +
      '<button class="pill-button is-quiet" type="button" data-toggle-select>' + (selecting ? "Klaar" : "Selecteren") + "</button></div>" +
      '<div class="hs-summary-foot">' + (unsure ? "<b>" + unsure + "</b> met een gok van Claude · " : "") + (unnamed ? "<b>" + unnamed + "</b> met enkel de tickettekst · " : "") +
      "Tik op een product om het te hernoemen, samen te voegen of zijn tickets te bekijken." + (selecting ? " Vink er twee of meer aan om ze samen te voegen." : "") + "</div></section>" +
      '<form id="product-search-form" class="add-row" role="search"><input id="product-search" type="search" autocomplete="off" placeholder="Zoek een product of tickettekst" aria-label="Zoek een product" value="' + esc(productQuery) + '"></form>' +
      '<div class="hs-segmented" role="group" aria-label="Sorteren">' + sorts + "</div>" +
      '<div id="product-rows">' + productRowsHtml() + "</div>";
  }

  function paintSelectBar() {
    var bar = document.getElementById("select-bar");
    var n = selectedIds().length;
    var show = view === "regulars" && productsMode === "all" && selecting && n > 0;
    bar.hidden = !show;
    if (show) {
      bar.innerHTML = "<span><b>" + n + "</b> geselecteerd</span>" +
        '<button class="pill-button" type="button" data-merge-selected' + (n < 2 ? " disabled" : "") + ">Samenvoegen</button>";
    }
  }

  function productById(id) { return (allProducts || []).filter(function (p) { return p.id === id; })[0]; }

  function openProductSheet(id) {
    var p = productById(id);
    if (!p) { return; }
    sheet = { mode: "product", raw: null, pid: p.id, name: p.name, query: "" };
    var stats = [p.times + "× gekocht"];
    if (p.last) { stats.push("laatst " + shortDay(p.last)); }
    if (p.unit_price != null) { stats.push(euro(p.unit_price)); }
    if (p.stores.length) { stats.push(p.stores.join(", ")); }
    openSheet(
      '<div class="sheet-head"><div><div class="hs-eyebrow">Product</div>' +
      '<h2 id="sheet-title" class="sheet-title">' + esc(p.name) + "</h2>" +
      '<div class="hs-prompt-sub">' + esc(stats.join(" · ")) + "</div></div>" +
      '<button class="hs-round" type="button" data-close-sheet aria-label="Sluiten">' + CROSS + "</button></div>" +
      '<div class="sheet-actions"><span class="button-row"><button class="pill-button is-quiet" type="button" data-start-rename>Hernoemen</button>' +
      '<button class="pill-button is-quiet" type="button" data-merge-with>Samenvoegen met…</button></span>' +
      '<span class="button-row">' + (p.unsure ? '<button class="text-button" type="button" data-confirm-product>Klopt</button>' : "") +
      '<button class="text-button" type="button" data-not-grocery>Geen boodschap</button></span></div>' +
      '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>Op het ticket als</span><span>Tik om te verplaatsen</span></div><div class="hs-group">' +
      p.texts.map(function (t) {
        var tag = t.source === "raw" ? '<span class="tag-unsure">tekst</span>' : !t.confirmed ? '<span class="tag-unsure">gok</span>' : "";
        return '<div class="hs-row"><button class="row-button" type="button" data-line="' + esc(t.raw) + '" data-pid="' + esc(p.id) + '">' +
          '<span class="hs-row-main"><span class="hs-row-raw">' + esc(t.raw) + tag + "</span></span>" + CHEVRON + "</button></div>";
      }).join("") + "</div></div>" +
      '<p class="sheet-note">Een tickettekst verplaatsen naar een ander product geldt voor al je tickets, ook de oude.</p>'
    );
  }

  function openMergeWith() {
    var me = productById(sheet.pid);
    var q = "";
    function rows() {
      var words = q.toLowerCase().split(/\s+/).filter(Boolean);
      return (allProducts || []).filter(function (p) {
        return p.id !== me.id && words.every(function (w) { return p.name.toLowerCase().indexOf(w) !== -1; });
      }).slice(0, 12).map(function (p) {
        return '<div class="hs-row"><button class="row-button" type="button" data-merge-target="' + esc(p.id) + '">' +
          '<span class="hs-row-main"><span class="hs-row-name">' + esc(p.name) + '</span><span class="hs-row-sub">' + p.times + "× gekocht</span></span></button></div>";
      }).join("") || '<div class="empty-row">Geen ander product gevonden.</div>';
    }
    openSheet(
      '<div class="sheet-head"><div><div class="hs-eyebrow">Samenvoegen</div>' +
      '<h2 id="sheet-title" class="sheet-title">' + esc(me.name) + " samenvoegen met…</h2></div>" +
      '<button class="hs-round" type="button" data-close-sheet aria-label="Sluiten">' + CROSS + "</button></div>" +
      '<form class="add-row" onsubmit="return false"><input id="merge-search" type="search" autocomplete="off" placeholder="Zoek het andere product" aria-label="Zoek het andere product"></form>' +
      '<div class="hs-group sheet-results" id="merge-results">' + rows() + "</div>"
    );
    document.getElementById("merge-search").addEventListener("input", function (e) {
      q = e.target.value;
      document.getElementById("merge-results").innerHTML = rows();
    });
  }

  function openMergeName(ids) {
    var names = ids.map(function (id) { return productById(id); }).filter(Boolean);
    sheet = { mode: "merge", ids: ids };
    openSheet(
      '<div class="sheet-head"><div><div class="hs-eyebrow">Samenvoegen</div>' +
      '<h2 id="sheet-title" class="sheet-title">' + names.length + " producten tot één</h2>" +
      '<div class="hs-prompt-sub">Kies de naam die blijft, of typ een nieuwe. Al hun ticketteksten gaan mee.</div></div>' +
      '<button class="hs-round" type="button" data-close-sheet aria-label="Sluiten">' + CROSS + "</button></div>" +
      '<div class="hs-group">' + names.map(function (p) {
        return '<div class="hs-row"><button class="row-button" type="button" data-merge-name="' + esc(p.name) + '">' +
          '<span class="hs-row-main"><span class="hs-row-name">' + esc(p.name) + '</span><span class="hs-row-sub">' + p.times + "× gekocht · " + p.texts.length + " ticketteksten</span></span></button></div>";
      }).join("") + "</div>" +
      '<form id="merge-form" class="add-row"><input id="merge-new" type="text" autocomplete="off" placeholder="Of een nieuwe naam" aria-label="Nieuwe naam">' +
      '<button class="pill-button" type="submit">Samenvoegen</button></form>'
    );
  }

  function doMerge(ids, name) {
    return act(api("POST", "api/products/merge", { ids: ids, name: name })).then(function () {
      selected = {};
      selecting = false;
      ticketCache = {};
      closeSheet();
      toast("Samengevoegd tot " + name);
      return refreshProducts();
    });
  }

  function paintProductRows() {
    var box = document.getElementById("product-rows");
    if (box) { box.innerHTML = productRowsHtml(); }
  }

  document.addEventListener("input", function (event) {
    if (event.target.id === "promo-search") {
      promoQuery = event.target.value.trim();
      document.getElementById("promo-rows").innerHTML = promoRowsHtml();
      return;
    }
    if (event.target.id !== "product-search") { return; }
    productQuery = event.target.value.trim();
    paintProductRows();
  });

  function renderRegulars() {
    var regs = state.regulars;
    if (!regs.length) {
      return '<div class="notice"><h2>Nog te weinig tickets</h2><p>Iets komt hier zodra het op minstens drie verschillende dagen op een ticket stond. Zo zie je wat je geregeld koopt, en of het weer tijd is. Enkel het laatste jaar telt mee.</p></div>';
    }
    var due = regs.filter(function (r) { return r.ratio >= 1; });
    function line(r) {
      var pct = Math.min(100, Math.round(r.ratio * 100));
      var color = r.ratio >= 1 ? "hs-d1" : "hs-d2";
      return '<div class="hs-row"><button class="row-button" type="button" data-rename="' + esc(r.product_id) + '" data-name="' + esc(r.name) + '" aria-label="' + esc(r.name) + ' hernoemen"><span class="hs-row-main"><span class="hs-row-name">' + esc(r.name) + "</span>" +
        '<span class="hs-row-sub">' + r.times + "× · laatst " + esc(day(r.last).replace(/^\S+ /, "")) + "</span></span></button>" +
        '<span class="hs-meter" aria-hidden="true"><span class="' + color + '" style="width:' + pct + '%"></span></span>' +
        '<span class="hs-row-value" style="width:54px;text-align:right" title="' + r.since + " dagen sinds de laatste keer, gewoonlijk om de " + r.interval + ' dagen">' + r.since + "/" + r.interval + " d</span>" +
        (r.on_list ? '<span class="hs-round" aria-label="Staat al op de lijst" title="Staat al op de lijst">' + TICK + "</span>"
          : '<button class="hs-round" type="button" data-add-product="' + esc(r.product_id) + '" aria-label="' + esc(r.name) + ' op de lijst zetten">' + PLUS + "</button>") +
        "</div>";
    }
    return '<section class="hs-summary"><div class="hs-summary-top"><div><div class="hs-eyebrow">Vaak gekocht</div>' +
      '<div class="hs-figure"><span class="hs-figure-n">' + due.length + '</span><span class="hs-figure-label">is weer tijd</span></div></div></div>' +
      '<div class="hs-summary-foot">De balk toont hoe lang het geleden is, gemeten aan hoe vaak je het gewoonlijk koopt. Oranje: meer dan gewoonlijk. Wat je al lang niet meer kocht, valt weg.</div></section>' +
      '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>Producten</span><span>Dagen / gewoonlijk</span></div>' +
      '<div class="hs-group">' + regs.map(line).join("") + "</div></div>";
  }

  var searchQuery = "";
  var searchResults = null;
  var searchTimer = null;

  function searchHtml() {
    if (!searchQuery) { return ""; }
    if (searchResults === null) { return '<div class="hs-group"><div class="empty-row">Zoeken…</div></div>'; }
    if (!searchResults.length) {
      return '<div class="hs-group"><div class="empty-row">Niets gevonden voor “' + esc(searchQuery) + '”.</div></div>';
    }
    return '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>Gevonden</span><span>Op het ticket</span></div><div class="hs-group">' +
      searchResults.map(function (r) {
        var price = r.unit_price != null ? " · " + euro(r.unit_price) : "";
        return '<div class="hs-row"><button class="row-button" type="button" data-line="' + esc(r.raw) + '" data-pid="' + esc(r.product_id || "") + '" aria-label="' + esc(r.raw) + ' aanpassen">' +
          '<span class="hs-row-main"><span class="hs-row-name">' + (r.product ? esc(r.product) : '<span style="color:var(--ink-muted)">Geen boodschap</span>') + "</span>" +
          '<span class="hs-row-raw">' + esc(r.raw) + "</span>" +
          '<span class="hs-row-sub">' + r.times + "× · laatst " + esc(day(r.last)) + price + (r.stores.length ? " · " + esc(r.stores.join(", ")) : "") + "</span></span></button></div>";
      }).join("") + "</div></div>";
  }

  function runSearch() {
    var q = searchQuery;
    if (!q) { searchResults = null; paintSearch(); return; }
    api("GET", "api/search?q=" + encodeURIComponent(q)).then(function (data) {
      if (data.query !== searchQuery) { return; }
      searchResults = data.results || [];
      paintSearch();
    }).catch(function (err) { toast(err.message); });
  }

  function paintSearch() {
    var box = document.getElementById("search-results");
    if (box) { box.innerHTML = searchHtml(); }
    var list = document.getElementById("ticket-list");
    if (list) { list.hidden = !!searchQuery; }
  }

  document.addEventListener("input", function (event) {
    if (event.target.id !== "search-input") { return; }
    searchQuery = event.target.value.trim();
    searchResults = null;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(runSearch, 200);
    paintSearch();
  });

  // -- insights ------------------------------------------------------------

  var insights = null;
  var pickedMonth = null;
  var UP = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 19V5M6 11l6-6 6 6"/></svg>';
  var DOWN = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 5v14M6 13l6 6 6-6"/></svg>';

  function loadInsights() {
    api("GET", "api/insights").then(function (data) { insights = data; render(); })
      .catch(function (err) { toast(err.message); });
  }
  function pct(x) { return (x > 0 ? "+" : x < 0 ? "−" : "") + Math.abs(Math.round(x * 100)) + "%"; }
  function shortDay(iso) { return day(iso).replace(/^\S+ /, ""); }
  function eur0(n) { return "€ " + Math.round(Number(n || 0)); }

  function monthChart(months) {
    // Stacked: what you paid (data-2) with what discounts saved you on top (data-1),
    // so the whole bar is what it would have cost without them.
    var max = Math.max.apply(null, months.map(function (m) { return m.spent + m.saved; }).concat([1]));
    var picked = pickedMonth || months[months.length - 1].month;
    var sel = months.filter(function (m) { return m.month === picked; })[0] || months[months.length - 1];
    var anySaved = months.some(function (m) { return m.saved > 0; });
    var bars = months.map(function (m) {
      var hs = m.spent ? Math.max(4, Math.round(m.spent / max * 120)) : 0;
      var hv = m.saved > 0 ? Math.max(3, Math.round(m.saved / max * 120)) : 0;
      var on = m.month === sel.month;
      return '<button type="button" class="bar-col' + (on ? " is-on" : "") + '" data-month="' + m.month + '" aria-label="' + m.label + ": " + euro(m.spent) + " uitgegeven, " + euro(m.saved) + ' bespaard" aria-pressed="' + on + '">' +
        '<span class="bar-track"><span class="bar-stack">' +
        (hv ? '<span class="bar bar-saved" style="height:' + hv + 'px"></span>' : "") +
        (hs ? '<span class="bar bar-spent" style="height:' + hs + 'px"></span>' : "") +
        '</span></span><span class="bar-label">' + m.label + "</span></button>";
    }).join("");
    var legend = anySaved ? '<div class="hs-legend chart-legend"><span><i class="hs-dot hs-d2"></i>Uitgegeven</span><span><i class="hs-dot hs-d1"></i>Bespaard</span></div>' : "";
    return '<div class="hs-group chart-card"><div class="chart-caption"><b>' + esc(sel.label) + "</b> · " + euro(sel.spent) +
      " uitgegeven" + (sel.saved > 0 ? " · " + euro(sel.saved) + " bespaard" : "") + " · " + sel.receipts + (sel.receipts === 1 ? " ticket" : " tickets") + "</div>" +
      legend + '<div class="bar-chart" role="group" aria-label="Uitgaven en besparingen per maand">' + bars + "</div></div>";
  }

  function renderInsights() {
    var d = insights;
    if (!d) { return '<div class="notice"><p>Laden…</p></div>'; }
    if (!d.receipts) {
      return '<div class="notice"><h2>Nog geen tickets</h2><p>Zodra er tickets zijn, zie je hier wat je uitgeeft, wat je bespaart en welke prijzen veranderen.</p></div>';
    }
    var m = d.month;
    var change = m.change == null || m.previous < 10 ? "" : " · " + pct(m.change);
    var head = '<section class="hs-summary"><div class="hs-summary-top"><div><div class="hs-eyebrow">' + esc(m.label) + " tot nu</div>" +
      '<div class="hs-figure"><span class="hs-figure-n">' + eur0(m.spent) + '</span><span class="hs-figure-label">uitgegeven</span></div></div></div>' +
      '<div class="hs-summary-foot">' + esc(m.previous_label) + " tot dezelfde dag: <b>" + euro(m.previous) + "</b>" + change +
      (d.saved_total > 0 ? " · <b>" + euro(d.saved_total) + "</b> bespaard in 6 maanden" : "") + "</div></section>";

    var months = '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>Per maand</span><span>Tik op een maand</span></div>' + monthChart(d.months) + "</div>";

    var prices = d.prices.length ? '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>Prijzen die veranderden</span><span>Per ' + "stuk/kg" + "</span></div><div class=\"hs-group\">" +
      d.prices.map(function (p) {
        var up = p.change > 0;
        return '<div class="hs-row"><span class="hs-row-main"><span class="hs-row-name">' + esc(p.name) + "</span>" +
          '<span class="hs-row-sub">' + euro(p.first) + " → " + euro(p.last) + (p.unit === "kg" ? "/kg" : "") + " · sinds " + esc(shortDay(p.first_date)) + "</span></span>" +
          '<span class="trend ' + (up ? "is-up" : "is-down") + '">' + (up ? UP : DOWN) + "</span>" +
          '<span class="hs-row-value" style="width:48px;text-align:right;color:var(--ink)">' + pct(p.change) + "</span></div>";
      }).join("") + "</div></div>" : "";

    var L = d.list, listed = "";
    if (L.share != null) {
      var on = L.on_list, off = L.off_list;
      listed = '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>Op de lijst of impuls</span><span>' + L.receipts + (L.receipts === 1 ? " ticket" : " tickets") + "</span></div>" +
        '<div class="hs-summary"><div class="hs-figure"><span class="hs-figure-n">' + Math.round(L.share * 100) + '%</span><span class="hs-figure-label">stond op je lijst</span></div>' +
        '<div class="hs-stack" aria-hidden="true"><span class="hs-d2" style="flex:' + on + '"></span><span class="hs-d3" style="flex:' + off + '"></span></div>' +
        '<div class="hs-legend"><span><i class="hs-dot hs-d2"></i>Op de lijst <b>' + on + '</b></span><span><i class="hs-dot hs-d3"></i>Niet op de lijst <b>' + off + "</b></span></div></div>" +
        (L.impulse.length ? '<div class="hs-group">' + L.impulse.map(function (i) {
          return '<div class="hs-row"><span class="hs-row-main"><span class="hs-row-name">' + esc(i.name) + '</span><span class="hs-row-sub">vaak gekocht zonder dat het op de lijst stond</span></span><span class="hs-row-value">' + i.times + "×</span></div>";
        }).join("") + "</div>" : "") + "</div>";
    }

    var top = d.top.length ? '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>Wat het meest kost</span><span>90 dagen</span></div><div class="hs-group">' +
      d.top.map(function (t) {
        return '<div class="hs-row"><span class="hs-row-main"><span class="hs-row-name">' + esc(t.name) + '</span><span class="hs-row-sub">' + t.times + "× gekocht</span></span>" +
          '<span class="hs-row-value" style="color:var(--ink)">' + euro(t.spent) + "</span></div>";
      }).join("") + "</div></div>" : "";

    var stores = d.stores.length > 1 ? '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>Per winkel</span><span>90 dagen</span></div><div class="hs-group">' +
      d.stores.map(function (st) {
        return '<div class="hs-row"><span class="hs-row-main"><span class="hs-row-name">' + esc(st.store) + '</span><span class="hs-row-sub">' + st.receipts + " tickets</span></span>" +
          '<span class="hs-row-value" style="color:var(--ink)">' + euro(st.spent) + "</span></div>";
      }).join("") + "</div></div>" : "";

    var note = d.receipts < 8 ? '<div class="notice"><p>Gebaseerd op ' + d.receipts + " tickets. Vergelijkingen worden pas echt zinvol na een paar maanden.</p></div>" : "";
    return head + months + prices + listed + top + stores + note;
  }

  function sourceState(v) {
    return ({ ok: "verbonden", missing: "niet gekoppeld", auth: "aanmelding geweigerd", error: "fout", unknown: "nog niet geprobeerd" }[v] || esc(v));
  }

  function renderTickets() {
    var s = state.status;
    var status = '<section class="hs-summary"><div class="hs-summary-top"><div><div class="hs-eyebrow">Tickets</div>' +
      '<div class="hs-figure"><span class="hs-figure-n">' + state.receipts.length + '</span><span class="hs-figure-label">recent</span></div></div>' +
      '<span class="button-pair"><button class="pill-button" type="button" data-pick-receipt>Ticket toevoegen</button>' +
      (s.lidl_configured || s.ah_configured ? '<button class="pill-button is-quiet" type="button" id="sync">Nu ophalen</button>' : "") + "</span></div>" +
      '<div class="hs-summary-foot">Lidl Plus: <b>' + sourceState(s.lidl) + "</b> · Albert Heijn: <b>" + sourceState(s.ah) + "</b> · Claude: <b>" + (s.ai ? "aan" : "uit") + "</b>" +
      (s.last_sync ? " · opgehaald " + esc(day(s.last_sync)) + " " + esc(String(s.last_sync).slice(11, 16)) : "") + "</div></section>";
    var list = state.receipts.map(function (r) {
      var expanded = openTicket === r.id;
      var detail = "";
      if (expanded) {
        var t = ticketCache[r.id];
        detail = t ? '<div class="ticket-lines">' + t.lines.map(function (l) {
          var unsure = l.product && !l.confirmed && l.source !== "raw" ? '<span class="tag-unsure">gok</span>' : "";
          var value = l.discount > 0
            ? '<span class="price-pair"><span class="hs-row-value">' + euro(l.amount - l.discount) + '</span><span class="was">' + euro(l.amount) + '</span><span class="saving">−' + euro(l.discount) + "</span></span>"
            : '<span class="hs-row-value">' + euro(l.amount) + "</span>";
          return '<div class="hs-row"><button class="row-button" type="button" data-line="' + esc(l.raw) + '" data-pid="' + esc(l.product_id || "") + '" aria-label="' + esc(l.raw) + ' aanpassen">' +
            '<span class="hs-row-main"><span class="hs-row-name">' + (l.product ? esc(l.product) : '<span style="color:var(--ink-muted)">Geen boodschap</span>') + unsure + "</span>" +
            '<span class="hs-row-sub">' + esc(l.raw) + "</span></span>" + value + "</button></div>";
        }).join("") +
        (t.discounts || []).map(function (d) {
          return '<div class="hs-row discount-row"><span class="hs-row-main"><span class="hs-row-name">' + esc(d.name) + '</span><span class="hs-row-sub">Korting op het hele ticket</span></span>' +
            '<span class="saving">−' + euro(d.amount) + "</span></div>";
        }).join("") +
        (t.saved > 0 ? '<div class="hs-row saved-row"><span class="hs-row-main"><span class="hs-row-name">Voordeel op dit ticket</span></span><span class="saving is-total">−' + euro(t.saved) + "</span></div>" : "") +
        "</div>" : '<div class="empty-row">Laden…</div>';
      }
      return '<div class="hs-row"><button class="row-button" type="button" data-ticket="' + esc(r.id) + '" aria-expanded="' + expanded + '">' +
        '<span class="hs-row-main"><span class="hs-row-name">' + esc(day(r.date)) + "</span>" +
        '<span class="hs-row-sub">' + esc(r.store_name || r.store) + " · " + r.count + " artikels</span></span>" +
        (r.saved > 0 ? '<span class="price-pair"><span class="hs-row-value">' + euro(r.total) + '</span><span class="saving" title="Voordeel op dit ticket">−' + euro(r.saved) + "</span></span>"
          : '<span class="hs-row-value">' + euro(r.total) + "</span>") + CHEVRON + "</button></div>" + detail;
    }).join("") || '<div class="empty-row">Nog geen tickets.</div>';
    var log = (s.log || []).map(function (e) {
      return '<div class="hs-row"><span class="hs-row-main"><span class="hs-row-name" style="font-size:14px;font-weight:500">' + esc(e.text) + '</span><span class="hs-row-sub">' + esc(day(e.at)) + " " + esc(String(e.at).slice(11, 16)) + "</span></span></div>";
    }).join("");
    var up = state.upload || {};
    var host = location.hostname;
    try { host = window.parent.location.hostname || host; } catch (e) { /* not same-origin */ }
    var share = up.port && up.token ? '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>Delen vanaf je gsm</span><span>HTTP Shortcuts</span></div>' +
      '<div class="notice"><p>Deel een kassabon vanuit de Lidl- of AH-app naar een snelkoppeling in <b>HTTP Shortcuts</b>. Werkt als je gsm thuis op de wifi zit.</p>' +
      '<dl class="share-facts"><dt>Methode</dt><dd>POST</dd>' +
      '<dt>Adres</dt><dd><code>http://' + esc(host) + ":" + up.port + '/upload</code></dd>' +
      '<dt>Header</dt><dd><code>Authorization: Bearer ' + esc(up.token) + '</code> <button class="text-button" type="button" data-copy="' + esc(up.token) + '">Kopieer sleutel</button></dd>' +
      "<dt>Body</dt><dd>het gedeelde bestand</dd></dl>" +
      '<p>Gebruik het IP-adres van Home Assistant als je HA via een andere naam opent.</p></div></div>' : "";
    var search = '<form id="search-form" class="add-row" role="search"><input id="search-input" type="search" autocomplete="off" placeholder="Zoek een product in alle tickets" aria-label="Zoek een product in alle tickets" value="' + esc(searchQuery) + '"></form>' +
      '<div id="search-results">' + searchHtml() + "</div>";
    var task = s.task ? '<div class="notice task"><div class="task-head"><span class="spinner" aria-hidden="true"></span><h2>' + esc(s.task.name) + "</h2>" +
      (s.task.total ? '<span class="task-count">' + s.task.done + " / " + s.task.total + "</span>" : "") + "</div>" +
      (s.task.total ? '<div class="hs-meter task-meter" role="progressbar" aria-valuemin="0" aria-valuemax="' + s.task.total + '" aria-valuenow="' + s.task.done + '"><span class="hs-d2" style="width:' + Math.round(s.task.done / s.task.total * 100) + '%"></span></div>' : "") +
      (s.task.detail ? "<p>" + esc(s.task.detail) + "</p>" : "") + "</div>" : "";
    var u = s.claude_usage;
    var usage = u && u.calls ? '<div class="hs-summary-foot usage-line">Claude sinds de laatste start: <b>' + u.calls + "</b> vragen, <b>" +
      Math.round((u.input_tokens + u.output_tokens) / 1000) + "k</b> tokens (" + Math.round(u.input_tokens / 1000) + "k in, " + Math.round(u.output_tokens / 1000) + "k uit)</div>" : "";
    var unnamed = s.ai && s.unnamed ? '<div class="notice"><h2>' + s.unnamed + (s.unnamed === 1 ? " regel heeft" : " regels hebben") + ' nog geen nette naam</h2>' +
      "<p>Ze kregen de tekst van het ticket als naam, omdat Claude ze toen niet kon benoemen. Dat wordt elk uur opnieuw geprobeerd, of nu meteen.</p>" +
      '<div><button class="pill-button" type="button" data-rename-unnamed' + (s.syncing ? " disabled" : "") + ">" + (s.syncing ? "Bezig…" : "Opnieuw benoemen") + "</button></div></div>" : "";
    return notices(true) + status + task + usage + unnamed + search +
      '<div id="ticket-list"' + (searchQuery ? " hidden" : "") + ">" + share +
      '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>Ontvangen</span><span>Totaal</span></div><div class="hs-group">' + list + "</div></div>" +
      (log ? '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>Wat er gebeurde</span><span></span></div><div class="hs-group">' + log + "</div></div>" : "") + "</div>";
  }

  var restoring = false;
  function render() {
    if (!state) { return; }
    // Redrawing must not take away what someone is typing.
    var typing = document.activeElement;
    var kept = typing && typing.id && typing.matches("#main input") ? { id: typing.id, value: typing.value, at: typing.selectionStart } : null;
    var draft = document.getElementById("add-input");
    draft = draft ? draft.value : "";
    paint();
    document.getElementById("add-input").value = draft;
    paintSuggestions();
    var field = kept && document.getElementById(kept.id);
    if (field) {
      restoring = true;
      field.value = kept.value;
      field.focus({ preventScroll: true });
      field.setSelectionRange(kept.at, kept.at);
      restoring = false;
    }
  }
  function paint() {
    document.getElementById("view-list").innerHTML = renderList();
    document.getElementById("view-regulars").innerHTML = renderProductsTab();
    paintSelectBar();
    document.getElementById("view-tickets").innerHTML = renderTickets();
    document.getElementById("view-insights").innerHTML = renderInsights();
    ["list", "regulars", "tickets", "insights"].forEach(function (name) {
      document.getElementById("view-" + name).hidden = name !== view;
    });
    document.querySelectorAll(".hs-tabbar [data-view]").forEach(function (b) {
      if (b.getAttribute("data-view") === view) { b.setAttribute("aria-current", "page"); } else { b.removeAttribute("aria-current"); }
    });
  }

  // -- events ------------------------------------------------------------

  document.addEventListener("click", function (event) {
    if (event.target.classList && event.target.classList.contains("sheet-backdrop")) { closeSheet(); return; }
    var el = event.target.closest("button");
    if (!el) { return; }
    if (el.hasAttribute("data-view")) {
      view = el.getAttribute("data-view");
      if (view === "insights") { loadInsights(); }
      if (view === "regulars" && productsMode === "all") { loadProducts(); }
      if (view === "regulars" && productsMode === "promos") { loadPromos(); }
      render();
      window.scrollTo(0, 0);
    } else if (el.hasAttribute("data-cart")) {
      var inCartNow = el.getAttribute("aria-checked") !== "true";
      el.setAttribute("aria-checked", String(inCartNow));
      act(api("POST", "api/items/" + encodeURIComponent(el.getAttribute("data-cart")) + "/cart", { in_cart: inCartNow }));
    } else if (el.hasAttribute("data-checkout")) {
      act(api("POST", "api/cart/checkout")).then(function () { toast("Winkelwagen afgevinkt"); });
    } else if (el.hasAttribute("data-uid")) {
      if (el.getAttribute("aria-disabled") === "true") { toast("Leg het eerst in je winkelwagen (links)."); return; }
      var done = el.getAttribute("aria-checked") !== "true";
      el.setAttribute("aria-checked", String(done));
      act(api("POST", "api/items/" + encodeURIComponent(el.getAttribute("data-uid")) + "/done", { done: done }));
    } else if (el.hasAttribute("data-answer")) {
      var yes = el.getAttribute("data-answer") === "yes";
      act(api("POST", "api/questions/" + encodeURIComponent(el.getAttribute("data-q")), { yes: yes }))
        .then(function () { toast(yes ? "Onthouden" : "Teruggezet op de lijst"); });
    } else if (el.hasAttribute("data-add-product")) {
      act(api("POST", "api/items", { product_id: el.getAttribute("data-add-product") }))
        .then(function () {
          toast("Op de lijst gezet");
          if (productsMode === "promos" && view === "regulars") {
            loadPromos().then(function () { if (sheet && sheet.mode === "promo") { openPromo(sheet.offer); } });
          }
        });
    } else if (el.hasAttribute("data-promo-add")) {
      var offer = promos.offers.filter(function (o) { return o.id === el.getAttribute("data-promo-add"); })[0];
      if (!offer) { return; }
      el.disabled = true;
      act(api("POST", "api/items", { summary: offer.title }).then(function (data) { toast("Op de lijst gezet"); return data; }))
        .then(loadPromos).then(function () { if (sheet && sheet.mode === "promo") { openPromo(sheet.offer); } });
    } else if (el.hasAttribute("data-promo-filter")) {
      promoFilter = el.getAttribute("data-promo-filter");
      render();
    } else if (el.hasAttribute("data-promo-store")) {
      promoStore = el.getAttribute("data-promo-store");
      render();
    } else if (el.hasAttribute("data-suggest")) {
      var addField = document.getElementById("add-input");
      addField.value = "";
      paintSuggestions();
      addField.focus({ preventScroll: true });
      act(api("POST", "api/items", { summary: el.getAttribute("data-suggest") }));
    } else if (el.hasAttribute("data-open-promos")) {
      view = "regulars"; productsMode = "promos"; promoFilter = "mine";
      loadPromos(); render(); window.scrollTo(0, 0);
    } else if (el.hasAttribute("data-promo")) {
      openPromo(el.getAttribute("data-promo"));
    } else if (el.hasAttribute("data-promo-wrong")) {
      promoAct("api/promos/unmatch", { offer_id: sheet.offer, product_id: el.getAttribute("data-promo-wrong") }, "Onthouden");
    } else if (el.hasAttribute("data-promo-mute")) {
      promoAct("api/promos/mute", { product_id: el.getAttribute("data-promo-mute"), muted: true }, "Geen promo’s meer hiervoor");
    } else if (el.hasAttribute("data-promo-unmute")) {
      promoAct("api/promos/mute", { product_id: el.getAttribute("data-promo-unmute"), muted: false }, "Promo’s staan weer aan");
    } else if (el.hasAttribute("data-promos-search")) {
      el.disabled = true;
      api("POST", "api/promos/search").then(function () { toast("Promo’s zoeken…"); setTimeout(load, 1000); })
        .catch(function (err) { toast(err.message); load(); });
    } else if (el.hasAttribute("data-ticket")) {
      var id = el.getAttribute("data-ticket");
      openTicket = openTicket === id ? null : id;
      render();
      if (openTicket && !ticketCache[id]) {
        api("GET", "api/receipts/" + encodeURIComponent(id)).then(function (t) { ticketCache[id] = t; render(); })
          .catch(function (err) { toast(err.message); });
      }
    } else if (el.hasAttribute("data-rename-unnamed")) {
      el.disabled = true;
      el.textContent = "Bezig…";
      api("POST", "api/rename-unnamed").then(function (r) {
        toast("Claude benoemt " + r.lines + " regels…");
        ticketCache = {};
        [10000, 30000, 60000, 120000].forEach(function (ms) { setTimeout(load, ms); });
      }).catch(function (err) { toast(err.message); load(); });
    } else if (el.hasAttribute("data-ah-connect")) {
      api("POST", "api/ah/login").then(function (r) { showAhSheet(r.url, r.site); })
        .catch(function (err) { toast(err.message); });
    } else if (el.hasAttribute("data-lidl-connect")) {
      openLidlSheet();
    } else if (el.hasAttribute("data-item")) {
      openItemSheet(el.getAttribute("data-item"), el.getAttribute("data-summary"));
    } else if (el.hasAttribute("data-item-to")) {
      renameItem(el.getAttribute("data-item-to"));
    } else if (el.hasAttribute("data-item-remove")) {
      var gone = sheet.name;
      act(api("POST", "api/items/" + encodeURIComponent(sheet.uid) + "/remove"))
        .then(function () { closeSheet(); toast(gone + " verwijderd"); });
    } else if (el.hasAttribute("data-products-mode")) {
      productsMode = el.getAttribute("data-products-mode");
      selecting = false; selected = {};
      if (productsMode === "all") { loadProducts(); }
      if (productsMode === "promos") { loadPromos(); }
      render();
    } else if (el.hasAttribute("data-product-sort")) {
      productSort = el.getAttribute("data-product-sort");
      render();
    } else if (el.hasAttribute("data-toggle-select")) {
      selecting = !selecting;
      if (!selecting) { selected = {}; }
      render();
    } else if (el.hasAttribute("data-select")) {
      var sid = el.getAttribute("data-select");
      selected[sid] = !selected[sid];
      el.setAttribute("aria-checked", String(!!selected[sid]));
      paintSelectBar();
    } else if (el.hasAttribute("data-merge-selected")) {
      openMergeName(selectedIds());
    } else if (el.hasAttribute("data-merge-name")) {
      doMerge(sheet.ids, el.getAttribute("data-merge-name"));
    } else if (el.hasAttribute("data-product")) {
      openProductSheet(el.getAttribute("data-product"));
    } else if (el.hasAttribute("data-merge-with")) {
      openMergeWith();
    } else if (el.hasAttribute("data-merge-target")) {
      var other = productById(el.getAttribute("data-merge-target"));
      openMergeName([sheet.pid, other.id]);
    } else if (el.hasAttribute("data-confirm-product")) {
      var cpid = sheet.pid, cname = sheet.name;
      act(api("POST", "api/products/" + encodeURIComponent(cpid) + "/confirm")).then(function () {
        closeSheet(); toast(cname + ": onthouden"); return refreshProducts();
      });
    } else if (el.hasAttribute("data-not-grocery")) {
      var pid = sheet.pid, pname = sheet.name;
      if (!window.confirm("Alle ticketteksten van " + pname + " als 'geen boodschap' markeren?")) { return; }
      act(api("POST", "api/products/" + encodeURIComponent(pid) + "/not-grocery")).then(function () {
        closeSheet(); toast(pname + " is geen boodschap meer"); return refreshProducts();
      });
    } else if (el.hasAttribute("data-month")) {
      pickedMonth = el.getAttribute("data-month");
      render();
    } else if (el.hasAttribute("data-line")) {
      openLine(el.getAttribute("data-line"), el.getAttribute("data-pid"));
    } else if (el.hasAttribute("data-rename")) {
      openRename(el.getAttribute("data-rename"), el.getAttribute("data-name"));
    } else if (el.hasAttribute("data-choose")) {
      relabel(el.getAttribute("data-choose") || null);
    } else if (el.hasAttribute("data-start-rename")) {
      openRename(sheet.pid, sheet.name);
    } else if (el.hasAttribute("data-close-sheet")) {
      closeSheet();
    } else if (el.hasAttribute("data-pick-receipt")) {
      picker().click();
    } else if (el.hasAttribute("data-copy")) {
      var value = el.getAttribute("data-copy");
      (navigator.clipboard ? navigator.clipboard.writeText(value) : Promise.reject())
        .then(function () { toast("Sleutel gekopieerd"); }, function () { toast(value); });
    } else if (el.id === "sync") {
      el.disabled = true;
      el.textContent = "Bezig…";
      api("POST", "api/sync").then(function (r) {
        ticketCache = {};
        toast(r.error ? r.error : (r.new ? r.new + " nieuwe ticket(s)" : "Geen nieuwe tickets"));
        return load();
      }).catch(function (err) { toast(err.message); load(); });
    }
  });

  document.addEventListener("submit", function (event) {
    if (event.target.id === "rename-form") {
      event.preventDefault();
      var name = document.getElementById("rename-input").value.trim();
      if (!name) { return; }
      act(api("POST", "api/products/" + encodeURIComponent(sheet.pid), { name: name }))
        .then(function () { ticketCache = {}; closeSheet(); reopenTicket(); if (allProducts) { loadProducts(); } toast("Opgeslagen"); });
      return;
    }
    if (event.target.id === "item-form") {
      event.preventDefault();
      var itemName = document.getElementById("item-input").value.trim();
      if (itemName && itemName !== sheet.name) { renameItem(itemName); } else { closeSheet(); }
      return;
    }
    if (event.target.id === "merge-form") {
      event.preventDefault();
      var newName = document.getElementById("merge-new").value.trim();
      if (newName) { doMerge(sheet.ids, newName); }
      return;
    }
    if (event.target.id === "product-search-form" || event.target.id === "promo-search-form") {
      event.preventDefault();
      return;
    }
    if (event.target.id === "ah-form") {
      event.preventDefault();
      var ahPasted = document.getElementById("ah-pasted").value.trim();
      if (!ahPasted) { return; }
      act(api("POST", "api/ah/code", { pasted: ahPasted }))
        .then(function () {
          if (state && state.status && state.status.ah === "ok") {
            closeSheet();
            toast("Albert Heijn gekoppeld. Je kassabonnen worden opgehaald.");
            setTimeout(load, 3000);
          }
        });
      return;
    }
    if (event.target.id === "lidl-form") {
      event.preventDefault();
      var pasted = document.getElementById("lidl-pasted").value.trim();
      if (!pasted) { return; }
      act(api("POST", "api/lidl/code", { pasted: pasted, state: lidlState }))
        .then(function () {
          if (state && state.status && state.status.lidl === "ok") {
            closeSheet();
            toast("Lidl Plus gekoppeld. Je tickets worden opgehaald.");
            setTimeout(load, 8000);
          }
        });
      return;
    }
    if (event.target.id === "search-form") {
      event.preventDefault();
      var field = document.getElementById("search-input");
      if (field) { field.blur(); }
      return;
    }
    if (event.target.id === "line-form") {
      event.preventDefault();
      var typed = document.getElementById("line-input").value.trim();
      if (typed) { relabel(typed); }
      return;
    }
    if (event.target.id !== "add-form") { return; }
    event.preventDefault();
    var input = document.getElementById("add-input");
    var text = input.value.trim();
    if (!text) { return; }
    input.value = "";
    paintSuggestions();
    act(api("POST", "api/items", { summary: text }));
  });

  // -- the sheet: fixing what a receipt line is, renaming a product ---------

  var sheet = { mode: null, raw: null, pid: null, name: null, query: "" };
  var productList = [];
  var lastFocus = null;

  function productName(pid) {
    var p = productList.filter(function (x) { return x.id === pid; })[0];
    return p ? p.name : null;
  }

  function openSheet(html) {
    lastFocus = document.activeElement;
    document.getElementById("sheet-panel").innerHTML = html;
    document.getElementById("sheet").hidden = false;
    document.body.classList.add("has-sheet");
    var first = document.querySelector("#sheet-panel input, #sheet-panel button");
    if (first) { first.focus(); }
  }
  function closeSheet() {
    document.getElementById("sheet").hidden = true;
    document.body.classList.remove("has-sheet");
    sheet.mode = null;
    if (lastFocus && lastFocus.focus) { lastFocus.focus(); }
  }
  function reopenTicket() {
    var id = openTicket;
    if (!id) { return; }
    api("GET", "api/receipts/" + encodeURIComponent(id)).then(function (t) { ticketCache[id] = t; render(); });
  }

  function lineResults() {
    var q = sheet.query.toLowerCase();
    var words = q.split(/\s+/).filter(Boolean);
    var hits = productList.filter(function (p) {
      var n = p.name.toLowerCase();
      return words.every(function (w) { return n.indexOf(w) !== -1; });
    }).slice(0, 8);
    var exact = productList.some(function (p) { return p.name.toLowerCase() === q.trim(); });
    var rows = hits.map(function (p) {
      var current = p.id === sheet.pid;
      return '<div class="hs-row"><button class="row-button" type="button" data-choose="' + esc(p.name) + '">' +
        '<span class="hs-row-main"><span class="hs-row-name">' + esc(p.name) + "</span></span>" +
        (current ? '<span class="hs-row-value">nu</span>' : "") + "</button></div>";
    });
    if (q.trim() && !exact) {
      rows.unshift('<div class="hs-row"><button class="row-button" type="button" data-choose="' + esc(sheet.query.trim()) + '">' +
        '<span class="hs-row-main"><span class="hs-row-name">Nieuw: ' + esc(sheet.query.trim()) + '</span><span class="hs-row-sub">Maak een nieuw product met deze naam</span></span></button></div>');
    }
    return rows.join("") || '<div class="empty-row">Geen producten gevonden. Typ een naam om er een te maken.</div>';
  }

  function renderLineSheet() {
    var current = sheet.pid ? productName(sheet.pid) : null;
    openSheet(
      '<div class="sheet-head"><div><div class="hs-eyebrow">Ticketregel</div>' +
      '<h2 id="sheet-title" class="sheet-title">' + esc(sheet.raw) + "</h2>" +
      '<div class="hs-prompt-sub">Nu: ' + (current ? esc(current) : "geen boodschap") + "</div></div>" +
      '<button class="hs-round" type="button" data-close-sheet aria-label="Sluiten">' + CROSS + "</button></div>" +
      '<form id="line-form" class="add-row"><input id="line-input" type="text" autocomplete="off" placeholder="Zoek of typ een productnaam" aria-label="Product zoeken of nieuwe naam" value="' + esc(sheet.query) + '"></form>' +
      '<div class="hs-group sheet-results" id="line-results">' + lineResults() + "</div>" +
      '<div class="sheet-actions"><button class="pill-button is-quiet" type="button" data-choose="">Geen boodschap</button>' +
      (current ? '<button class="text-button" type="button" data-start-rename>Naam van ' + esc(current) + " wijzigen</button>" : "") +
      '</div><p class="sheet-note">Geldt voor elk ticket met deze regel, ook de oude.</p>'
    );
    var field = document.getElementById("line-input");
    field.addEventListener("input", function () {
      sheet.query = field.value;
      document.getElementById("line-results").innerHTML = lineResults();
    });
  }

  function openLine(raw, pid) {
    sheet = { mode: "line", raw: raw, pid: pid || null, name: null, query: "" };
    api("GET", "api/products").then(function (data) {
      productList = data.products || [];
      sheet.name = sheet.pid ? productName(sheet.pid) : null;
      renderLineSheet();
    }).catch(function (err) { toast(err.message); });
  }

  function openRename(pid, name) {
    sheet = { mode: "rename", raw: sheet.raw, pid: pid, name: name, query: "" };
    openSheet(
      '<div class="sheet-head"><div><div class="hs-eyebrow">Product</div>' +
      '<h2 id="sheet-title" class="sheet-title">' + esc(name) + " hernoemen</h2>" +
      '<div class="hs-prompt-sub">Kies je de naam van een ander product, dan worden ze samengevoegd.</div></div>' +
      '<button class="hs-round" type="button" data-close-sheet aria-label="Sluiten">' + CROSS + "</button></div>" +
      '<form id="rename-form" class="add-row"><input id="rename-input" type="text" autocomplete="off" aria-label="Nieuwe naam" value="' + esc(name) + '">' +
      '<button class="hs-round is-accent" type="submit" aria-label="Opslaan">' + TICK + "</button></form>"
    );
    var field = document.getElementById("rename-input");
    field.select();
  }

  var lidlState = null;
  function openLidlSheet() {
    // Get the link first, so it is a real link: a tab opened after an await is a popup browsers block.
    api("POST", "api/lidl/login").then(function (r) {
      lidlState = r.state;
      showLidlSheet(r.url);
    }).catch(function (err) { toast(err.message); });
  }
  function showLidlSheet(url) {
    var mac = /Mac/.test(navigator.platform || navigator.userAgent);
    var keys = mac ? "⌥⌘I" : "F12";
    openSheet(
      '<div class="sheet-head"><div><div class="hs-eyebrow">Lidl Plus</div>' +
      '<h2 id="sheet-title" class="sheet-title">Koppel je account</h2>' +
      '<div class="hs-prompt-sub">Doe dit op een computer, in Chrome, Edge of Firefox. Op een gsm lukt stap 3 niet.</div></div>' +
      '<button class="hs-round" type="button" data-close-sheet aria-label="Sluiten">' + CROSS + "</button></div>" +
      '<ol class="steps">' +
      "<li>Tik op <b>Open de Lidl-login</b>. Er gaat een nieuw tabblad open.</li>" +
      "<li>Open in dat tabblad meteen de ontwikkelaarstools (<b>" + keys + "</b>) en kies <b>Console</b>. Log daarna in zoals in de app: telefoonnummer of e-mail, wachtwoord, sms-code.</li>" +
      "<li>Na het inloggen blijft de pagina leeg of hangt ze. In de Console staat dan een rode melding met <code>com.lidlplus.app://callback?code=…</code>. Kopieer dat hele adres. Staat het er niet, zoek dan in <b>Netwerk</b> naar <i>callback</i> en kopieer de <i>location</i>-header.</li>" +
      "<li>Plak het hieronder en tik op <b>Koppel</b>. Een code werkt maar een paar minuten.</li></ol>" +
      '<div><a class="pill-button link-button" href="' + esc(url) + '" target="_blank" rel="noopener">Open de Lidl-login</a></div>' +
      '<form id="lidl-form" class="add-row">' +
      '<input id="lidl-pasted" type="text" autocomplete="off" spellcheck="false" placeholder="com.lidlplus.app://callback?code=…" aria-label="Adres of code van na het inloggen">' +
      '<button class="pill-button" type="submit">Koppel</button></form>' +
      '<p class="sheet-note">De add-on ziet je wachtwoord nooit: je logt in bij Lidl zelf. Hij bewaart alleen de token die Lidl teruggeeft, in zijn eigen privémap.</p>'
    );
  }

  function showAhSheet(url, site) {
    var mac = /Mac/.test(navigator.platform || navigator.userAgent);
    var keys = mac ? "⌥⌘I" : "F12";
    openSheet(
      '<div class="sheet-head"><div><div class="hs-eyebrow">Albert Heijn ' + (site === "nl" ? "Nederland" : "België") + "</div>" +
      '<h2 id="sheet-title" class="sheet-title">Koppel je account</h2>' +
      '<div class="hs-prompt-sub">Doe dit op een computer, in Chrome, Edge of Firefox. Is je account Nederlands, zet dan eerst <code>ah_site</code> op nl in de opties.</div></div>' +
      '<button class="hs-round" type="button" data-close-sheet aria-label="Sluiten">' + CROSS + "</button></div>" +
      '<ol class="steps">' +
      "<li>Tik op <b>Open de AH-login</b>. Er gaat een nieuw tabblad open.</li>" +
      "<li>Open in dat tabblad meteen de ontwikkelaarstools (<b>" + keys + "</b>) en kies <b>Console</b>. Log daarna in met je AH-account.</li>" +
      "<li>Na het inloggen probeert de pagina de AH-app te openen en blijft ze hangen. In de Console staat een rode melding met <code>appie://login-exit?code=…</code>. Kopieer dat hele adres. Staat het er niet, zoek dan in <b>Netwerk</b> naar <i>login-exit</i>.</li>" +
      "<li>Plak het hieronder en tik op <b>Koppel</b>. Een code werkt maar kort.</li></ol>" +
      '<div><a class="pill-button link-button" href="' + esc(url) + '" target="_blank" rel="noopener">Open de AH-login</a></div>' +
      '<form id="ah-form" class="add-row">' +
      '<input id="ah-pasted" type="text" autocomplete="off" spellcheck="false" placeholder="appie://login-exit?code=…" aria-label="Adres of code van na het inloggen">' +
      '<button class="pill-button" type="submit">Koppel</button></form>' +
      '<p class="sheet-note">Je logt in bij Albert Heijn zelf: de add-on ziet je wachtwoord nooit.</p>'
    );
  }

  function openItemSheet(uid, summary) {
    sheet = { mode: "item", uid: uid, name: summary, query: summary };
    api("GET", "api/products").then(function (data) {
      productList = data.products || [];
      renderItemSheet();
    }).catch(function () { productList = []; renderItemSheet(); });
  }
  function itemResults() {
    var q = sheet.query.toLowerCase().trim();
    var words = q.split(/\s+/).filter(Boolean);
    var hits = productList.filter(function (p) {
      var n = p.name.toLowerCase();
      return p.name !== sheet.name && words.some(function (w) { return n.indexOf(w) !== -1; });
    }).slice(0, 8);
    return hits.map(function (p) {
      return '<div class="hs-row"><button class="row-button" type="button" data-item-to="' + esc(p.name) + '">' +
        '<span class="hs-row-main"><span class="hs-row-name">' + esc(p.name) + "</span></span></button></div>";
    }).join("") || '<div class="empty-row">Geen bestaand product dat erop lijkt. Typ om te zoeken.</div>';
  }
  function renderItemSheet() {
    openSheet(
      '<div class="sheet-head"><div><div class="hs-eyebrow">Op de lijst</div>' +
      '<h2 id="sheet-title" class="sheet-title">' + esc(sheet.name) + "</h2></div>" +
      '<button class="hs-round" type="button" data-close-sheet aria-label="Sluiten">' + CROSS + "</button></div>" +
      '<form id="item-form" class="add-row"><input id="item-input" type="text" autocomplete="off" aria-label="Naam op de lijst" value="' + esc(sheet.name) + '">' +
      '<button class="hs-round is-accent" type="submit" aria-label="Opslaan">' + TICK + "</button></form>" +
      '<div class="hs-section"><div class="hs-section-head hs-eyebrow"><span>Of kies een bestaand product</span><span></span></div>' +
      '<div class="hs-group sheet-results" id="item-results">' + itemResults() + "</div></div>" +
      '<div class="sheet-actions"><button class="text-button is-danger" type="button" data-item-remove>Verwijderen van de lijst</button></div>' +
      '<p class="sheet-note">Een bestaande productnaam helpt het afvinken: het ticket noemt het product dan op dezelfde manier.</p>'
    );
    var field = document.getElementById("item-input");
    field.addEventListener("input", function () {
      sheet.query = field.value;
      document.getElementById("item-results").innerHTML = itemResults();
    });
  }
  function renameItem(name) {
    act(api("POST", "api/items/" + encodeURIComponent(sheet.uid) + "/rename", { summary: name }))
      .then(function () { closeSheet(); toast("Aangepast: " + name); });
  }

  function relabel(name) {
    act(api("POST", "api/lines", { raw: sheet.raw, product: name }))
      .then(function () {
        ticketCache = {};
        closeSheet();
        reopenTicket();
        if (searchQuery) { runSearch(); }
        if (allProducts) { loadProducts(); }
        toast(name ? "Onthouden: " + name : "Onthouden: geen boodschap");
      });
  }

  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && !document.getElementById("sheet").hidden) { closeSheet(); }
  });

  var input = null;
  function picker() {
    if (input) { return input; }
    input = document.createElement("input");
    input.type = "file";
    input.accept = "image/*,application/pdf";
    input.hidden = true;
    input.addEventListener("change", function () {
      var file = input.files && input.files[0];
      input.value = "";
      if (!file) { return; }
      upload(file);
    });
    document.body.appendChild(input);
    return input;
  }

  function upload(file) {
    var form = new FormData();
    form.append("file", file, file.name || "ticket");
    toast("Ticket lezen…");
    fetch("api/upload", { method: "POST", body: form }).then(function (resp) {
      return resp.json().catch(function () { return {}; }).then(function (data) {
        if (!resp.ok) { throw new Error(data.error || ("Fout " + resp.status)); }
        return data;
      });
    }).then(function (data) {
      ticketCache = {};
      toast(data.message || "Ticket gelezen");
      return load();
    }).catch(function (err) { toast(err.message); });
  }

  load();
  setInterval(function () {
    if (document.visibilityState === "visible" && !document.activeElement.matches("input")) { load(); }
  }, 30000);
})();
