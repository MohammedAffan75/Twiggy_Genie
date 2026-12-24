/* Twiggy Genie — Modern Vanilla JS Frontend (zero build step) */

const CUISINES = [
  "North Indian",
  "South Indian",
  "Biryani",
  "Chinese",
  "Street Food",
  "Desserts",
  "Healthy",
  "Seafood",
];

const CUISINE_THEME = {
  "North Indian": { bg1: "#c2410c", bg2: "#ea580c", accent: "#fed7aa", icon: "curry" },
  "South Indian": { bg1: "#15803d", bg2: "#16a34a", accent: "#dcfce7", icon: "dosa" },
  "Biryani": { bg1: "#b45309", bg2: "#d97706", accent: "#fef3c7", icon: "pot" },
  "Chinese": { bg1: "#b91c1c", bg2: "#dc2626", accent: "#fee2e2", icon: "bowl" },
  "Street Food": { bg1: "#c2410c", bg2: "#f59e0b", accent: "#ffedd5", icon: "plate" },
  "Desserts": { bg1: "#9d174d", bg2: "#db2777", accent: "#fce7f3", icon: "cake" },
  "Healthy": { bg1: "#0f766e", bg2: "#14b8a6", accent: "#ccfbf1", icon: "leaf" },
  "Seafood": { bg1: "#0369a1", bg2: "#0ea5e9", accent: "#e0f2fe", icon: "wave" },
};

const ORDER_STEPS = [
  { key: "PLACED", label: "Placed" },
  { key: "ACCEPTED", label: "Accepted" },
  { key: "PREPARING", label: "Preparing" },
  { key: "OUT_FOR_DELIVERY", label: "On the way" },
  { key: "DELIVERED", label: "Delivered" },
];

const FRIENDLY_TOOL_LABELS = {
  search_restaurants: "Searched restaurants & sorted dishes",
  get_menu: "Checked restaurant menu & allergen safety",
  add_to_cart: "Added safe dish to cart",
  update_cart_item: "Updated item quantity",
  remove_from_cart: "Removed item from cart",
  clear_cart: "Cleared cart",
  view_cart: "Reviewed your cart",
  preview_order: "Prepared order preview & ETA",
  place_order: "Placed order",
  track_order: "Checked live order status",
  cancel_order: "Cancelled order",
  get_profile: "Applied your dietary profile",
};

const state = {
  token: localStorage.getItem("twiggy_token") || "",
  sessionId: localStorage.getItem("twiggy_session") || newSessionId(),
  profile: null,
  cart: { items: [], total: 0, restaurant: null, eta: null },
  orders: [],
  activeTab: "chat",
  exploreCuisine: "",
  exploreTimer: null,
  menuData: null,
  inFlight: new Set(),
  chatBusy: false,
  ordersPollTimer: null,
  activeOrderStreamId: null,
  orderStreamAbort: null,
  voiceLang: "en-IN",
  ttsEnabled: false,
  recognition: null,
  isListening: false,
  checkoutPreview: null,
};

const $ = (id) => document.getElementById(id);

function newSessionId() {
  // Unguessable id; a fresh one on every login/logout so one user's Genie context
  // never carries into the next account on the same browser.
  const rand = window.crypto?.randomUUID ? window.crypto.randomUUID() : `${Date.now()}_${Math.random().toString(36).slice(2)}`;
  return `sess_${rand}`;
}

function resetChatSession() {
  state.sessionId = newSessionId();
  localStorage.setItem("twiggy_session", state.sessionId);
}

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function rupee(amount) {
  return `₹${Number(amount || 0).toLocaleString("en-IN")}`;
}

function dietDotHtml(vegType) {
  const cls = vegType === "nonveg" ? "nonveg" : vegType === "egg" ? "egg" : "veg";
  const label = vegType === "nonveg" ? "Non-veg" : vegType === "egg" ? "Contains egg" : "Vegetarian";
  return `<span class="diet-dot ${cls}" title="${label}" aria-label="${label}"></span>`;
}

function cuisineArtUrl(cuisine) {
  const t = CUISINE_THEME[cuisine] || CUISINE_THEME["North Indian"];
  const svg = `
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 180">
      <defs>
        <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stop-color="${t.bg1}"/>
          <stop offset="100%" stop-color="${t.bg2}"/>
        </linearGradient>
      </defs>
      <rect width="400" height="180" fill="url(#g)"/>
      <circle cx="330" cy="40" r="85" fill="${t.accent}" fill-opacity="0.16"/>
      <circle cx="70" cy="150" r="65" fill="${t.accent}" fill-opacity="0.14"/>
      <circle cx="290" cy="95" r="44" fill="#ffffff" fill-opacity="0.16"/>
      <circle cx="290" cy="95" r="30" fill="none" stroke="#ffffff" stroke-opacity="0.55" stroke-width="3"/>
      <text x="22" y="42" fill="#ffffff" fill-opacity="0.88" font-family="system-ui,sans-serif" font-size="18" font-weight="700">${esc(cuisine)}</text>
    </svg>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

function renderRichText(text) {
  let out = esc(text || "");
  out = out.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/`([^`]+)`/g, "<code>$1</code>");
  out = out.replace(/\n/g, "<br/>");
  return out;
}

function toast(message, kind = "info") {
  const box = $("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  box.appendChild(el);
  setTimeout(() => el.remove(), 3400);
}

function friendlyHttpError(status, payload) {
  if (payload && typeof payload.message === "string" && payload.code && payload.code !== "INTERNAL_ERROR") {
    return payload.hint ? `${payload.message} ${payload.hint}` : payload.message;
  }
  if (status === 401) return "Your session expired. Please log in again.";
  if (status === 404) return "We couldn't find that item or restaurant.";
  if (status === 429) return "You're sending requests too quickly. Please wait a moment and try again.";
  if (status >= 500) return "Our servers are taking a quick breather. Please try again in a moment.";
  return "Something went wrong. Please try again.";
}

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (state.token) headers["Authorization"] = `Bearer ${state.token}`;
  if (opts.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";

  let resp;
  try {
    resp = await fetch(path, { ...opts, headers });
  } catch {
    throw new Error("Network connection lost. Please check your internet and try again.");
  }

  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    if (resp.status === 401 && path !== "/api/auth/login" && path !== "/api/auth/signup") {
      setSignedOut();
    }
    const err = new Error(friendlyHttpError(resp.status, data));
    err.status = resp.status;
    err.code = data.code || "";
    throw err;
  }
  return data;
}

function greetingForNow() {
  const hr = new Date().getHours();
  if (hr < 12) return "Good morning";
  if (hr < 17) return "Good afternoon";
  return "Good evening";
}

function cartQtyForDish(dishId) {
  const found = (state.cart.items || []).find((i) => i.dish_id === dishId);
  return found ? Number(found.qty) : 0;
}

/* ==================== NAVIGATION & AUTH ==================== */

function showTab(name) {
  state.activeTab = name;
  for (const v of ["chat", "explore", "orders", "profile", "tokens"]) {
    const el = $(`${v}-view`);
    if (el) el.classList.toggle("hidden", v !== name);
  }
  document.querySelectorAll("#nav-tabs .nav-btn, #mobile-nav .mnav-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === name);
  });

  if (state.ordersPollTimer) {
    clearInterval(state.ordersPollTimer);
    state.ordersPollTimer = null;
  }

  if (name === "explore") loadExploreRestaurants();
  if (name === "orders") {
    refreshOrders();
    state.ordersPollTimer = setInterval(() => {
      if (state.activeTab === "orders" && state.token) refreshOrders(true);
    }, 15000);
  }
  if (name === "profile") loadProfile();
  if (name === "tokens") loadTokens();
}

function setSignedIn(profile) {
  state.profile = profile;
  $("auth-view").classList.add("hidden");
  $("nav-tabs").classList.remove("hidden");
  $("topbar-actions").classList.remove("hidden");
  $("location-pill").classList.remove("hidden");
  $("mobile-nav").classList.remove("hidden");

  const firstName = (profile.name || "there").split(" ")[0];
  $("greeting-title").textContent = `${greetingForNow()}, ${firstName}!`;
  $("greeting-sub").textContent = `Delivering to ${profile.address} · ${profile.diet}` +
    (profile.allergens.length ? ` · avoiding ${profile.allergens.join(", ")}` : "");
  $("user-badge").textContent = `${profile.city} · ${profile.diet}` +
    (profile.allergens.length ? ` · no ${profile.allergens.join(", ")}` : "");
  $("explore-subtitle").textContent = `Filtered for ${profile.city}, ${profile.diet}` +
    (profile.allergens.length ? ` & no ${profile.allergens.join(", ")}` : "");

  renderCuisineShortcuts();
  restoreChatHistory();
  showTab("chat");
  refreshCart();
  refreshOrders(true).then(() => {
    const latest = state.orders[0];
    if (latest && latest.status !== "DELIVERED" && latest.status !== "CANCELLED") {
      startOrderTrackingStream(latest.order_id);
    }
  });
  loadHomePopular();
}

function setSignedOut() {
  if (state.orderStreamAbort) {
    state.orderStreamAbort.abort();
    state.orderStreamAbort = null;
  }
  state.activeOrderStreamId = null;
  resetChatSession();
  state.token = "";
  state.profile = null;
  state.cart = { items: [], total: 0, restaurant: null, eta: null };
  state.orders = [];
  localStorage.removeItem("twiggy_token");
  if (state.ordersPollTimer) clearInterval(state.ordersPollTimer);

  $("auth-view").classList.remove("hidden");
  $("nav-tabs").classList.add("hidden");
  $("topbar-actions").classList.add("hidden");
  $("location-pill").classList.add("hidden");
  $("mobile-nav").classList.add("hidden");
  $("mobile-cart-bar").classList.add("hidden");
  for (const v of ["chat", "explore", "orders", "profile", "tokens"]) {
    $(`${v}-view`).classList.add("hidden");
  }
}

/* ==================== CUISINES & EXPLORE ==================== */

function renderCuisineShortcuts() {
  const homeStrip = $("home-cuisine-strip");
  homeStrip.innerHTML = CUISINES.map(
    (c) => `<button type="button" class="cuisine-shortcut" data-cuisine="${esc(c)}">${esc(c)}</button>`
  ).join("");
  homeStrip.querySelectorAll(".cuisine-shortcut").forEach((btn) => {
    btn.onclick = () => {
      state.exploreCuisine = btn.dataset.cuisine;
      showTab("explore");
    };
  });

  const explorePills = $("explore-cuisines");
  explorePills.innerHTML = [`<button type="button" class="cuisine-pill ${!state.exploreCuisine ? "active" : ""}" data-cuisine="">All Cuisines</button>`]
    .concat(
      CUISINES.map(
        (c) => `<button type="button" class="cuisine-pill ${state.exploreCuisine === c ? "active" : ""}" data-cuisine="${esc(c)}">${esc(c)}</button>`
      )
    )
    .join("");
  explorePills.querySelectorAll(".cuisine-pill").forEach((btn) => {
    btn.onclick = () => {
      state.exploreCuisine = btn.dataset.cuisine;
      explorePills.querySelectorAll(".cuisine-pill").forEach((b) => b.classList.toggle("active", b === btn));
      loadExploreRestaurants();
    };
  });
}

function restaurantCardHtml(r) {
  const desc = r.description && typeof r.description === "object" ? r.description.text : r.description;
  const openTag = r.is_open_now
    ? `<span class="cover-tag">${esc(r.eta?.total_min ?? 25)} min · ${esc(r.distance_km)} km</span>`
    : `<span class="cover-tag closed">Closed · ${esc(r.open_hours)}</span>`;
  const topDish = (r.matching_dishes || [])[0];
  const dishLine = topDish
    ? `Try <strong>${esc(topDish.name)}</strong> · ${rupee(topDish.price)}`
    : `${esc(r.cuisine)} · ${esc(r.open_hours)}`;

  return `
    <article class="rest-card" data-rest-id="${esc(r.id)}" tabindex="0" role="button" aria-label="Open menu for ${esc(r.name)}">
      <div class="rest-cover" style="background-image:url('${cuisineArtUrl(r.cuisine)}')">
        ${openTag}
        <span class="rating-badge">★ ${esc(r.rating)}</span>
      </div>
      <div class="rest-body">
        <h3 class="rest-title">${esc(r.name)}</h3>
        <div class="rest-meta">
          <span>${esc(r.cuisine)}</span>
          <span>•</span>
          <span>${"₹".repeat(Math.max(1, r.price_band || 2))}</span>
        </div>
        <div class="muted small-text" style="display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;">${esc(desc || "")}</div>
        <div class="rest-dish-preview">${dishLine}</div>
      </div>
    </article>`;
}

function bindRestaurantCards(container) {
  container.querySelectorAll(".rest-card").forEach((card) => {
    const open = () => openMenuModal(card.dataset.restId);
    card.onclick = open;
    card.onkeydown = (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); }
    };
  });
}

async function loadHomePopular() {
  const grid = $("home-popular-grid");
  grid.innerHTML = `<div class="skeleton" style="height:200px"></div>`.repeat(3);
  try {
    const data = await api("/api/restaurants?sort=rating&limit=3");
    const rests = data.restaurants || [];
    if (!rests.length) {
      grid.innerHTML = `<div class="empty-state"><h4>No open matches right now</h4><p>Try exploring all cuisines or relaxing filters.</p></div>`;
      return;
    }
    grid.innerHTML = rests.map(restaurantCardHtml).join("");
    bindRestaurantCards(grid);
  } catch {
    grid.innerHTML = `<div class="empty-state"><p>Couldn't load popular restaurants right now.</p></div>`;
  }
}

async function loadExploreRestaurants() {
  const grid = $("explore-grid");
  grid.innerHTML = `<div class="skeleton" style="height:240px"></div>`.repeat(6);
  const params = new URLSearchParams();
  const q = $("explore-search").value.trim();
  if (q) params.set("query", q);
  if (state.exploreCuisine) params.set("cuisine", state.exploreCuisine);
  if ($("explore-veg-only").checked) params.set("veg_only", "true");
  params.set("sort", $("explore-sort").value || "rating");
  params.set("limit", "20");

  try {
    const data = await api(`/api/restaurants?${params.toString()}`);
    const rests = data.restaurants || [];
    if (!rests.length) {
      const tips = (data.suggestions || []).map((s) => `<li>${esc(s)}</li>`).join("");
      grid.innerHTML = `
        <div class="card empty-state" style="grid-column:1/-1">
          <h4>No matching restaurants found</h4>
          <p>All filters include your saved dietary &amp; allergen rules.</p>
          ${tips ? `<ul style="text-align:left;display:inline-block;margin:0 auto 0.85rem;font-size:0.84rem">${tips}</ul>` : ""}
          <div><button type="button" class="btn-ghost small" id="reset-explore-btn">Clear filters</button></div>
        </div>`;
      const resetBtn = $("reset-explore-btn");
      if (resetBtn) resetBtn.onclick = () => {
        $("explore-search").value = "";
        $("explore-veg-only").checked = false;
        state.exploreCuisine = "";
        renderCuisineShortcuts();
        loadExploreRestaurants();
      };
      return;
    }
    grid.innerHTML = rests.map(restaurantCardHtml).join("");
    bindRestaurantCards(grid);
  } catch (err) {
    grid.innerHTML = `<div class="card empty-state" style="grid-column:1/-1"><h4>Unable to load restaurants</h4><p>${esc(err.message)}</p><button type="button" class="btn-primary small" id="retry-explore-btn">Retry</button></div>`;
    const btn = $("retry-explore-btn");
    if (btn) btn.onclick = loadExploreRestaurants;
  }
}

/* ==================== MENU MODAL ==================== */

function dishControlHtml(dishId, isOpen) {
  const qty = cartQtyForDish(dishId);
  if (!isOpen) return `<span class="tag-chip warn">Closed</span>`;
  if (qty > 0) {
    return `
      <div class="qty-control" data-dish-id="${esc(dishId)}">
        <button type="button" class="qty-btn" data-action="dec" data-dish-id="${esc(dishId)}" aria-label="Decrease quantity">−</button>
        <span class="qty-val">${qty}</span>
        <button type="button" class="qty-btn" data-action="inc" data-dish-id="${esc(dishId)}" aria-label="Increase quantity">+</button>
      </div>`;
  }
  return `<button type="button" class="add-btn" data-action="add" data-dish-id="${esc(dishId)}">ADD</button>`;
}

function renderMenuBody() {
  if (!state.menuData) return;
  const { restaurant, dishes = [], excluded = [] } = state.menuData;
  const q = $("menu-search").value.trim().toLowerCase();
  const filtered = dishes.filter((d) => !q || d.name.toLowerCase().includes(q));
  const body = $("menu-modal-body");

  if (!filtered.length) {
    body.innerHTML = `<div class="empty-state"><h4>No matching dishes</h4><p>Try a different dish name.</p></div>`;
    return;
  }

  const rows = filtered.map((d) => {
    const spice = d.spice_level >= 4 ? `<span class="tag-chip spice">Spicy (${d.spice_level}/5)</span>` :
      d.spice_level <= 1 ? `<span class="tag-chip">Mild</span>` : "";
    const jain = d.jain_friendly ? `<span class="tag-chip jain">Jain friendly</span>` : "";
    const allergens = (d.allergens || []).map((a) => `<span class="tag-chip">${esc(a)}</span>`).join("");
    return `
      <div class="dish-row">
        <div class="dish-left">
          <div class="dish-title-line">${dietDotHtml(d.veg_type)} <span>${esc(d.name)}</span></div>
          <div class="dish-price">${rupee(d.price)} <span class="muted small-text">· ★ ${esc(d.rating)} · ${esc(d.eta?.total_min ?? d.prep_minutes)} min</span></div>
          <div class="dish-tags">${spice}${jain}${allergens}</div>
        </div>
        <div>${dishControlHtml(d.id, restaurant.is_open_now)}</div>
      </div>`;
  }).join("");

  const excludedHtml = excluded.length
    ? `<details class="trace-details" style="margin-top:1rem">
         <summary>${excluded.length} dish(es) hidden for your diet/allergens</summary>
         ${excluded.map((ex) => `
           <div class="trace-step">
             <span class="trace-dot warn"></span>
             <span><strong>${esc(ex.name)}</strong> (${rupee(ex.price)}) — ${esc((ex.safety?.reasons || []).join(", "))}</span>
           </div>`).join("")}
       </details>`
    : "";

  body.innerHTML = rows + excludedHtml;
  bindDishButtons(body, restaurant.id);
}

function bindDishButtons(container, restaurantId = null) {
  container.querySelectorAll("[data-action]").forEach((btn) => {
    btn.onclick = async (e) => {
      e.stopPropagation();
      const dishId = btn.dataset.dishId;
      const action = btn.dataset.action;
      if (action === "add" || action === "inc") {
        await mutateCartAdd(dishId, 1, btn, restaurantId);
      } else if (action === "dec") {
        const nextQty = Math.max(0, cartQtyForDish(dishId) - 1);
        await mutateCartQty(dishId, nextQty, btn);
      }
    };
  });
}

async function openMenuModal(restaurantId) {
  $("menu-modal").classList.remove("hidden");
  $("menu-modal-title").textContent = "Loading menu...";
  $("menu-modal-meta").textContent = "";
  $("menu-modal-banner").innerHTML = "";
  $("menu-search").value = "";
  $("menu-modal-body").innerHTML = `<div class="skeleton" style="height:64px;margin-bottom:10px"></div>`.repeat(4);

  try {
    const data = await api(`/api/restaurants/${encodeURIComponent(restaurantId)}/menu`);
    state.menuData = data;
    const r = data.restaurant;
    $("menu-modal-title").textContent = r.name;
    $("menu-modal-meta").textContent = `${r.cuisine} · ★ ${r.rating} · ${r.open_hours} · ${r.distance_km} km (~${r.travel_min} min travel)`;
    $("menu-modal-banner").innerHTML = r.is_open_now
      ? ""
      : `<div class="inline-alert warn" style="margin:0.65rem 1.25rem 0">This restaurant is currently closed (${esc(r.open_hours)} IST) and cannot accept orders right now.</div>`;
    renderMenuBody();
  } catch (err) {
    $("menu-modal-body").innerHTML = `<div class="empty-state"><h4>Could not load menu</h4><p>${esc(err.message)}</p></div>`;
  }
}

/* ==================== CART & CHECKOUT ==================== */

async function mutateCartAdd(dishId, quantity, btnEl = null) {
  const lockKey = `add:${dishId}`;
  if (state.inFlight.has(lockKey)) return;
  state.inFlight.add(lockKey);
  if (btnEl) btnEl.disabled = true;

  try {
    const updated = await api("/api/cart/items", {
      method: "POST",
      body: JSON.stringify({ dish_id: dishId, quantity }),
    });
    state.cart = updated;
    renderAllCarts();
    renderMenuBody();
    toast("Added to your cart!", "success");
  } catch (err) {
    toast(err.message, "error");
  } finally {
    state.inFlight.delete(lockKey);
    if (btnEl) btnEl.disabled = false;
  }
}

async function mutateCartQty(dishId, quantity, btnEl = null) {
  const lockKey = `qty:${dishId}`;
  if (state.inFlight.has(lockKey)) return;
  state.inFlight.add(lockKey);
  if (btnEl) btnEl.disabled = true;

  try {
    const updated = await api(`/api/cart/items/${encodeURIComponent(dishId)}`, {
      method: "PATCH",
      body: JSON.stringify({ quantity }),
    });
    state.cart = updated;
    renderAllCarts();
    renderMenuBody();
  } catch (err) {
    toast(err.message, "error");
  } finally {
    state.inFlight.delete(lockKey);
    if (btnEl) btnEl.disabled = false;
  }
}

async function clearCartAction() {
  try {
    state.cart = await api("/api/cart", { method: "DELETE" });
    renderAllCarts();
    renderMenuBody();
    toast("Cart cleared.");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function refreshCart() {
  try {
    state.cart = await api("/api/cart");
    renderAllCarts();
  } catch { /* ignore */ }
}

function buildCartMarkup(cart, { compact = false } = {}) {
  const items = cart.items || [];
  if (!items.length) {
    return `
      <div class="empty-state">
        <h4>Your cart is empty</h4>
        <p>Add dishes from Genie chat or browse restaurants in Explore.</p>
        <button type="button" class="btn-ghost small" data-go-explore="1">Browse restaurants</button>
      </div>`;
  }

  const multiRest = new Set(items.map((it) => it.restaurant_id).filter(Boolean)).size > 1;
  const rows = items.map((it) => `
    <div class="cart-item-row">
      <div class="cart-item-info">
        <div class="cart-item-name">${esc(it.name)}</div>
        ${multiRest && it.restaurant_name ? `<div class="muted small-text">${esc(it.restaurant_name)}</div>` : ""}
        <div class="cart-item-price">${rupee(it.unit_price)} × ${it.qty} = <strong>${rupee(it.line_total)}</strong></div>
      </div>
      <div class="qty-control">
        <button type="button" class="qty-btn" data-action="dec" data-dish-id="${esc(it.dish_id)}" aria-label="Decrease">−</button>
        <span class="qty-val">${it.qty}</span>
        <button type="button" class="qty-btn" data-action="inc" data-dish-id="${esc(it.dish_id)}" aria-label="Increase">+</button>
      </div>
    </div>`).join("");

  const warnings = [];
  if (cart.over_profile_budget) {
    warnings.push(`<div class="inline-alert warn">Above your saved budget of ${rupee(state.profile?.default_budget)}.</div>`);
  }
  if (cart.requires_high_value) {
    warnings.push(`<div class="inline-alert warn">High-value order (above ₹2,000) — we'll ask you to confirm twice before placing.</div>`);
  }

  const etaLine = cart.eta ? `Est. delivery: <strong>${esc(cart.eta.total_min)} min</strong>` : "";
  return `
    <div class="small-text" style="margin-bottom:0.4rem">
      <strong>${esc(cart.restaurant?.name || "")}</strong>
      ${etaLine ? ` · ${etaLine}` : ""}
    </div>
    ${rows}
    <div class="bill-box">
      <div class="bill-row"><span>Item Subtotal</span><span>${rupee(cart.total)}</span></div>
      <div class="bill-row"><span>Delivery Fee</span><span class="free-tag">FREE</span></div>
      <div class="bill-row"><span>Taxes &amp; Charges</span><span>₹0</span></div>
      <div class="bill-row total"><span>To Pay</span><span>${rupee(cart.total)}</span></div>
    </div>
    ${warnings.join("")}
    <div style="display:flex;gap:0.5rem;margin-top:0.85rem">
      ${!compact ? `<button type="button" class="btn-ghost" data-clear-cart="1">Clear</button>` : ""}
      <button type="button" class="btn-primary full" data-open-checkout="1">Proceed to Checkout →</button>
    </div>`;
}

function bindCartActions(container) {
  bindDishButtons(container);
  container.querySelectorAll("[data-clear-cart]").forEach((btn) => { btn.onclick = clearCartAction; });
  container.querySelectorAll("[data-open-checkout]").forEach((btn) => {
    btn.onclick = () => {
      $("cart-drawer").classList.add("hidden");
      openCheckoutModal();
    };
  });
  container.querySelectorAll("[data-go-explore]").forEach((btn) => {
    btn.onclick = () => {
      $("cart-drawer").classList.add("hidden");
      showTab("explore");
    };
  });
}

function renderAllCarts() {
  const items = state.cart.items || [];
  const count = items.reduce((acc, it) => acc + Number(it.qty || 0), 0);
  const total = Number(state.cart.total || 0);

  $("cart-badge-count").textContent = String(count);
  $("cart-badge-total").textContent = rupee(total);
  $("mobile-cart-count").textContent = `${count} item${count === 1 ? "" : "s"}`;
  $("mobile-cart-total").textContent = rupee(total);
  $("mobile-cart-bar").classList.toggle("hidden", count === 0 || !state.token);
  $("sidebar-clear-cart-btn").classList.toggle("hidden", count === 0);

  const sideEl = $("sidebar-cart-body");
  sideEl.innerHTML = buildCartMarkup(state.cart, { compact: true });
  bindCartActions(sideEl);

  const drawerEl = $("drawer-cart-body");
  drawerEl.innerHTML = buildCartMarkup(state.cart, { compact: false });
  bindCartActions(drawerEl);
}

async function openCheckoutModal() {
  $("checkout-modal").classList.remove("hidden");
  const body = $("checkout-body");
  body.innerHTML = `<div class="skeleton" style="height:140px"></div>`;

  try {
    const preview = await api("/api/orders/preview", { method: "POST", body: JSON.stringify({}) });
    state.checkoutPreview = preview;
    const itemRows = (preview.items || []).map((it) => `
      <div class="bill-row">
        <span>${it.qty}× ${esc(it.name)}</span>
        <span>${rupee(it.line_total)}</span>
      </div>`).join("");
    const warns = (preview.warnings || []).map((w) => `<div class="inline-alert warn">${esc(w)}</div>`).join("");
    const hvBox = preview.requires_high_value
      ? `<label class="inline-alert warn" style="display:flex;gap:0.55rem;align-items:flex-start;cursor:pointer">
           <input type="checkbox" id="hv-confirm-checkbox" style="margin-top:3px" />
           <span>I confirm placing this high-value order of <strong>${rupee(preview.total)}</strong> (above ₹2,000).</span>
         </label>`
      : "";

    body.innerHTML = `
      <div class="bill-box" style="margin-top:0">
        <div class="small-text muted">Delivering from</div>
        <strong>${esc(preview.restaurant?.name)} (${esc(preview.restaurant?.city)})</strong>
        <div class="small-text muted" style="margin-top:0.5rem">Delivery address</div>
        <strong>${esc(preview.delivery_address)}</strong>
        <div class="small-text muted" style="margin-top:0.5rem">Estimated arrival</div>
        <strong>${esc(preview.eta?.total_min)} min</strong> (${esc(preview.eta?.prep_min)}m prep + ${esc(preview.eta?.travel_min)}m travel)
      </div>
      <div class="bill-box">${itemRows}
        <div class="bill-row total"><span>Total to Pay (Pay on Delivery)</span><span>${rupee(preview.total)}</span></div>
      </div>
      ${warns}
      ${hvBox}
      <div style="display:flex;gap:0.6rem;margin-top:1rem">
        <button type="button" class="btn-ghost" id="cancel-checkout-btn">Back</button>
        <button type="button" class="btn-primary full" id="confirm-place-order-btn">Place Order · ${rupee(preview.total)}</button>
      </div>`;

    $("cancel-checkout-btn").onclick = () => $("checkout-modal").classList.add("hidden");
    $("confirm-place-order-btn").onclick = async () => {
      const btn = $("confirm-place-order-btn");
      const hvChecked = preview.requires_high_value ? Boolean($("hv-confirm-checkbox")?.checked) : false;
      if (preview.requires_high_value && !hvChecked) {
        toast("Please tick the box to confirm orders above ₹2,000.", "error");
        return;
      }
      if (state.inFlight.has("place_order")) return;
      state.inFlight.add("place_order");
      btn.disabled = true;
      btn.textContent = "Placing order...";

      try {
        const order = await api("/api/orders", {
          method: "POST",
          body: JSON.stringify({
            confirmation_id: preview.confirmation_id,
            high_value_confirmed: hvChecked,
          }),
        });
        $("checkout-modal").classList.add("hidden");
        state.checkoutPreview = null;
        await refreshCart();
        await refreshOrders(true);
        startOrderTrackingStream(order.order_id);
        toast(`Order placed! Arriving in ~${order.eta?.total_min} min.`, "success");
        showTab("orders");
      } catch (err) {
        toast(err.message, "error");
      } finally {
        state.inFlight.delete("place_order");
        btn.disabled = false;
        btn.textContent = `Place Order · ${rupee(preview.total)}`;
      }
    };
  } catch (err) {
    body.innerHTML = `<div class="empty-state"><h4>Can't preview order</h4><p>${esc(err.message)}</p><button type="button" class="btn-ghost small" onclick="document.getElementById('checkout-modal').classList.add('hidden')">Close</button></div>`;
  }
}

/* ==================== ORDERS & TRACKING ==================== */

function renderStepper(status) {
  if (status === "CANCELLED") {
    return `<div class="inline-alert error">This order was cancelled.</div>`;
  }
  const activeIdx = ORDER_STEPS.findIndex((s) => s.key === status);
  return `
    <div class="stepper">
      ${ORDER_STEPS.map((s, idx) => {
        const cls = idx < activeIdx ? "done" : idx === activeIdx ? "active" : "";
        return `
          <div class="step ${cls}">
            <div class="step-dot">${idx < activeIdx ? "✓" : idx + 1}</div>
            <div class="step-label">${esc(s.label)}</div>
          </div>`;
      }).join("")}
    </div>`;
}

function renderSidebarOrder() {
  const el = $("sidebar-order-body");
  const latest = state.orders[0];
  if (!latest) {
    el.innerHTML = `<div class="muted small-text">No active orders yet.</div>`;
    return;
  }
  el.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem">
      <strong>${esc(latest.restaurant_name)}</strong>
      <span class="status-pill ${esc(latest.status)}">${esc(latest.status)}</span>
    </div>
    <div class="muted small-text" style="margin-top:0.25rem">
      ${rupee(latest.total)} · ETA remaining: <strong>${esc(latest.eta_remaining_min)} min</strong>
    </div>
    <button type="button" class="link-btn" style="margin-top:0.5rem" id="sidebar-track-btn">Track full progress →</button>`;
  $("sidebar-track-btn").onclick = () => showTab("orders");
}

function renderOrdersList() {
  const el = $("orders-list");
  if (!state.orders.length) {
    el.innerHTML = `
      <div class="card empty-state">
        <h4>No orders yet</h4>
        <p>When you place an order, you'll track it live right here.</p>
        <button type="button" class="btn-primary small" id="orders-browse-btn">Explore restaurants</button>
      </div>`;
    $("orders-browse-btn").onclick = () => showTab("explore");
    return;
  }

  el.innerHTML = state.orders.map((ord) => {
    const canCancel = ord.status === "PLACED" || ord.status === "ACCEPTED";
    const items = (ord.items || []).map((it) => `${it.qty}× ${esc(it.name)}`).join(", ");
    return `
      <article class="card order-card">
        <div class="order-head">
          <div>
            <h3>${esc(ord.restaurant_name)}</h3>
            <div class="muted small-text">${items}</div>
            <div class="muted small-text">Delivering to: ${esc(ord.delivery_address)}</div>
          </div>
          <div style="text-align:right">
            <span class="status-pill ${esc(ord.status)}">${esc(ord.status.replace(/_/g, " "))}</span>
            <div style="font-weight:800;margin-top:0.3rem">${rupee(ord.total)}</div>
            ${ord.status !== "DELIVERED" && ord.status !== "CANCELLED"
              ? `<div class="muted small-text">ETA: ${esc(ord.eta_remaining_min)} min</div>`
              : ""}
          </div>
        </div>
        ${renderStepper(ord.status)}
        <div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem;flex-wrap:wrap">
          <div class="muted small-text">Order ID: <code>${esc(ord.order_id.slice(0, 8))}</code></div>
          ${canCancel ? `<button type="button" class="btn-ghost danger small" data-cancel-order="${esc(ord.order_id)}">Cancel Order</button>` : ""}
        </div>
      </article>`;
  }).join("");

  el.querySelectorAll("[data-cancel-order]").forEach((btn) => {
    btn.onclick = async () => {
      if (!confirm("Cancel this order?")) return;
      btn.disabled = true;
      try {
        await api(`/api/orders/${encodeURIComponent(btn.dataset.cancelOrder)}/cancel`, {
          method: "POST",
          body: JSON.stringify({ reason: "Cancelled from web app" }),
        });
        toast("Order cancelled.", "info");
        await refreshOrders(true);
      } catch (err) {
        toast(err.message, "error");
        btn.disabled = false;
      }
    };
  });
}

async function refreshOrders(silent = false) {
  try {
    state.orders = await api("/api/orders");
    renderSidebarOrder();
    if (state.activeTab === "orders") renderOrdersList();
  } catch (err) {
    if (!silent) toast(err.message, "error");
  }
}

function appendSystemOrderMessage(order) {
  const box = $("messages");
  if (!box) return;
  const wrap = document.createElement("div");
  wrap.className = "msg system";
  const pill = document.createElement("div");
  const isCancelled = order.status === "CANCELLED";
  pill.className = `system-pill${isCancelled ? " cancelled" : ""}`;
  const statusText = String(order.status || "").replace(/_/g, " ");
  const etaText =
    order.status !== "DELIVERED" && order.status !== "CANCELLED"
      ? ` · ETA ${order.eta_remaining_min} min`
      : "";
  pill.textContent = `Order update · ${statusText} — ${order.restaurant_name}${etaText}`;
  wrap.appendChild(pill);
  box.appendChild(wrap);
  box.scrollTop = box.scrollHeight;
}

async function startOrderTrackingStream(orderId) {
  if (!orderId || !state.token || state.activeOrderStreamId === orderId) return;
  if (state.orderStreamAbort) state.orderStreamAbort.abort();

  const ctrl = new AbortController();
  state.orderStreamAbort = ctrl;
  state.activeOrderStreamId = orderId;
  let lastStatus = null;

  try {
    const resp = await fetch(`/api/orders/${encodeURIComponent(orderId)}/events`, {
      headers: { Authorization: `Bearer ${state.token}` },
      signal: ctrl.signal,
    });
    if (!resp.ok || !resp.body) return;

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const blocks = buf.split("\n\n");
      buf = blocks.pop() || "";

      for (const block of blocks) {
        let ev = "message";
        let dataStr = "";
        for (const line of block.split("\n")) {
          if (line.startsWith("event:")) ev = line.slice(6).trim();
          if (line.startsWith("data:")) dataStr += line.slice(5).trim();
        }
        if (!dataStr) continue;
        const payload = JSON.parse(dataStr);

        if (ev === "status") {
          if (payload.status !== lastStatus) {
            lastStatus = payload.status;
            appendSystemOrderMessage(payload);
            const idx = state.orders.findIndex((o) => o.order_id === payload.order_id);
            if (idx >= 0) state.orders[idx] = payload;
            else state.orders.unshift(payload);
            renderSidebarOrder();
            if (state.activeTab === "orders") renderOrdersList();
          }
        } else if (ev === "done") {
          state.activeOrderStreamId = null;
          return;
        }
      }
    }
  } catch (err) {
    if (err.name !== "AbortError") { /* stream closed */ }
  } finally {
    if (state.activeOrderStreamId === orderId) state.activeOrderStreamId = null;
  }
}

/* ==================== GENIE CHAT ==================== */

function chatHistoryKey() {
  return `twiggy_chat_${state.profile?.user_id || "anon"}`;
}

function saveChatHistory() {
  const entries = [];
  $("messages").querySelectorAll(".msg").forEach((m) => {
    const role = m.classList.contains("user") ? "user" : "assistant";
    const text = m.dataset.rawText || "";
    if (text) entries.push({ role, text });
  });
  try {
    localStorage.setItem(chatHistoryKey(), JSON.stringify(entries.slice(-30)));
  } catch { /* ignore storage quota */ }
}

function restoreChatHistory() {
  const box = $("messages");
  box.innerHTML = "";
  let saved = [];
  try {
    saved = JSON.parse(localStorage.getItem(chatHistoryKey()) || "[]");
  } catch { saved = []; }

  if (!saved.length) {
    appendMessage(
      "assistant",
      "Hi! I'm **Genie**. Tell me what you're craving, your budget, or spice preference — I'll handle diet, allergens, and ETA safely."
    );
    return;
  }
  saved.forEach((m) => appendMessage(m.role, m.text));
}

function appendMessage(role, text = "") {
  const wrap = document.createElement("div");
  wrap.className = `msg ${role}`;
  wrap.dataset.rawText = text;

  const avatar = document.createElement("div");
  avatar.className = "avatar";
  avatar.textContent = role === "assistant" ? "G" : (state.profile?.name || "U")[0].toUpperCase();

  const content = document.createElement("div");
  content.className = "msg-content";

  const bubble = document.createElement("div");
  bubble.className = "bubble";
  if (text) bubble.innerHTML = renderRichText(text);

  content.appendChild(bubble);
  wrap.appendChild(avatar);
  wrap.appendChild(content);
  $("messages").appendChild(wrap);
  $("messages").scrollTop = $("messages").scrollHeight;
  return { wrap, content, bubble };
}

function renderInlineCards(container, toolName, payload) {
  if (!payload || typeof payload !== "object") return;

  if (toolName === "search_restaurants" && Array.isArray(payload.restaurants) && payload.restaurants.length) {
    const grid = document.createElement("div");
    grid.className = "chat-cards-grid";
    grid.innerHTML = payload.restaurants.slice(0, 3).map((r) => {
      const dishes = (r.matching_dishes || []).slice(0, 2).map((d) => `
        <div class="mini-dish-row">
          <div class="mini-dish-info">
            ${dietDotHtml(d.veg_type)}
            <span class="mini-dish-name" title="${esc(d.name)}">${esc(d.name)}</span>
          </div>
          <div style="display:flex;align-items:center;gap:0.38rem">
            <span class="small-text"><strong>${rupee(d.price)}</strong></span>
            <button type="button" class="mini-add-btn" data-action="add" data-dish-id="${esc(d.id)}">+ Add</button>
          </div>
        </div>`).join("");
      return `
        <div class="mini-rest-card">
          <div class="mini-rest-head">
            <div>
              <h4>${esc(r.name)}</h4>
              <div class="muted small-text">${esc(r.cuisine)} · ${esc(r.eta?.total_min)} min</div>
            </div>
            <span class="rating-badge">★ ${esc(r.rating)}</span>
          </div>
          ${dishes}
          <button type="button" class="link-btn" style="font-size:0.78rem;text-align:left" data-open-menu="${esc(r.id)}">View full menu →</button>
        </div>`;
    }).join("");
    container.appendChild(grid);
    bindDishButtons(grid);
    grid.querySelectorAll("[data-open-menu]").forEach((b) => { b.onclick = () => openMenuModal(b.dataset.openMenu); });
  }

  if (toolName === "preview_order" && payload.confirmation_id) {
    const card = document.createElement("div");
    card.className = "inline-preview-card";
    const rows = (payload.items || []).map((it) => `
      <div class="bill-row"><span>${it.qty}× ${esc(it.name)}</span><span>${rupee(it.line_total)}</span></div>`).join("");
    card.innerHTML = `
      <h4>Order Preview · ${esc(payload.restaurant?.name || "")}</h4>
      ${rows}
      <div class="bill-row total"><span>Total (${esc(payload.eta?.total_min)} min ETA)</span><span>${rupee(payload.total)}</span></div>
      <div class="muted small-text">Address: ${esc(payload.delivery_address)}</div>
      <div style="margin-top:0.35rem;display:flex;gap:0.5rem">
        <button type="button" class="btn-primary small" data-chat-checkout="1">Review &amp; Place Order</button>
      </div>`;
    container.appendChild(card);
    card.querySelector("[data-chat-checkout]").onclick = openCheckoutModal;
  }
}

async function sendChat(text, { isRetry = false } = {}) {
  if (state.chatBusy) return;
  if (!navigator.onLine) {
    toast("You're offline. Please reconnect to chat with Genie.", "error");
    return;
  }

  state.chatBusy = true;
  $("send-btn").disabled = true;

  if (!isRetry) appendMessage("user", text);

  const { wrap, content, bubble } = appendMessage("assistant", "");
  bubble.classList.add("hidden");

  const statusLine = document.createElement("div");
  statusLine.className = "status-line";
  statusLine.innerHTML = `<span class="typing-dots"><span></span><span></span><span></span></span><span class="status-text">Thinking...</span>`;
  const statusText = statusLine.querySelector(".status-text");
  content.insertBefore(statusLine, bubble);

  const cardsWrap = document.createElement("div");
  content.appendChild(cardsWrap);

  const details = document.createElement("details");
  details.className = "trace-details hidden";
  const summary = document.createElement("summary");
  summary.textContent = "Activity (0)";
  details.appendChild(summary);
  content.appendChild(details);

  let stepCount = 0;
  let accumulatedText = "";

  try {
    const resp = await fetch("/api/genie/chat", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Authorization": `Bearer ${state.token}`,
      },
      body: JSON.stringify({ message: text, session_id: state.sessionId }),
    });

    if (!resp.ok || !resp.body) {
      const errJson = await resp.json().catch(() => ({}));
      throw new Error(friendlyHttpError(resp.status, errJson));
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const blocks = buf.split("\n\n");
      buf = blocks.pop() || "";

      for (const block of blocks) {
        let ev = "message";
        let dataStr = "";
        for (const line of block.split("\n")) {
          if (line.startsWith("event:")) ev = line.slice(6).trim();
          if (line.startsWith("data:")) dataStr += line.slice(5).trim();
        }
        if (!dataStr) continue;
        const payload = JSON.parse(dataStr);

        if (ev === "status") {
          statusText.textContent = payload.message || "Working...";
        } else if (ev === "token") {
          statusLine.classList.add("hidden");
          bubble.classList.remove("hidden");
          accumulatedText += payload.delta || "";
          wrap.dataset.rawText = accumulatedText;
          bubble.innerHTML = renderRichText(accumulatedText);
        } else if (ev === "tool_call") {
          stepCount += 1;
          details.classList.remove("hidden");
          summary.textContent = `Tool calls (${stepCount})`;
          const step = document.createElement("div");
          step.className = "trace-step";
          step.innerHTML = `<span class="trace-dot"></span><code>-> ${esc(payload.name)}(${esc(JSON.stringify(payload.args || {}))})</code>`;
          details.appendChild(step);
        } else if (ev === "tool_result") {
          details.classList.remove("hidden");
          const step = document.createElement("div");
          step.className = "trace-step";
          const code = payload.code || (payload.ok ? "OK" : "ERROR");
          step.innerHTML = `<span class="trace-dot ${payload.ok ? "" : "warn"}"></span><span><code>&lt;- ${esc(payload.name)} [${esc(code)}]</code> ${esc(payload.summary)}</span>`;
          details.appendChild(step);
          if (payload.ok && payload.data) renderInlineCards(cardsWrap, payload.name, payload.data);
          if (payload.name === "place_order" && payload.ok) {
            await refreshOrders(true);
            if (payload.data?.order_id) startOrderTrackingStream(payload.data.order_id);
            toast("Order placed! Live updates will appear in chat.", "success");
          }
        } else if (ev === "cart_updated" && payload.cart) {
          state.cart = payload.cart;
          renderAllCarts();
          renderMenuBody();
        } else if (ev === "error") {
          statusLine.classList.add("hidden");
          showChatErrorCard(content, payload.message || "Please try again.", text, payload.retryable !== false);
        }
        $("messages").scrollTop = $("messages").scrollHeight;
      }
    }

    statusLine.classList.add("hidden");
    if (accumulatedText) {
      saveChatHistory();
      speakReply(accumulatedText);
    }
  } catch (err) {
    statusLine.classList.add("hidden");
    showChatErrorCard(content, err.message || "Connection interrupted. Please try again.", text);
  } finally {
    state.chatBusy = false;
    $("send-btn").disabled = false;
  }
}

function showChatErrorCard(container, message, retryText, retryable = true) {
  const errCard = document.createElement("div");
  errCard.className = "chat-error-card";
  errCard.setAttribute("role", "alert");
  errCard.innerHTML = `
    <div>${esc(message)}</div>
    <div class="chat-error-actions">
      ${retryable ? '<button type="button" class="btn-primary small" data-retry="1">Retry message</button>' : ""}
      <button type="button" class="${retryable ? "btn-ghost" : "btn-primary"} small" data-explore="1">Browse Explore</button>
    </div>`;
  const retryBtn = errCard.querySelector("[data-retry]");
  if (retryBtn) {
    retryBtn.onclick = () => {
      errCard.remove();
      sendChat(retryText, { isRetry: true });
    };
  }
  errCard.querySelector("[data-explore]").onclick = () => showTab("explore");
  container.appendChild(errCard);
}

/* ==================== PROFILE & MCP TOKENS ==================== */

async function loadProfile() {
  try {
    const p = await api("/api/me/profile");
    $("prof-name").value = p.name;
    $("prof-address").value = p.address;
    $("prof-city").value = p.city;
    $("prof-diet").value = p.diet;
    $("prof-budget").value = p.default_budget;
    document.querySelectorAll('input[name="allergen"]').forEach((cb) => {
      cb.checked = p.allergens.includes(cb.value);
    });
  } catch (err) {
    toast(err.message, "error");
  }
}

async function loadTokens() {
  const el = $("tokens-list");
  try {
    const list = await api("/api/me/mcp-tokens");
    if (!list.length) {
      el.innerHTML = `<p class="muted">No personal MCP tokens created yet.</p>`;
      return;
    }
    el.innerHTML = list.map((t) => `
      <div class="token-row">
        <div>
          <strong>${esc(t.name || "MCP Token")}</strong>
          <div class="muted small-text">${t.revoked_at ? "Revoked" : "Active"}</div>
        </div>
        ${t.revoked_at ? "" : `<button type="button" class="btn-ghost danger small" data-revoke-id="${esc(t.id)}">Revoke</button>`}
      </div>`).join("");
    el.querySelectorAll("[data-revoke-id]").forEach((btn) => {
      btn.onclick = async () => {
        try {
          await api(`/api/me/mcp-tokens/${encodeURIComponent(btn.dataset.revokeId)}`, { method: "DELETE" });
          toast("Token revoked.");
          loadTokens();
        } catch (err) {
          toast(err.message, "error");
        }
      };
    });
  } catch (err) {
    el.innerHTML = `<p class="muted">${esc(err.message)}</p>`;
  }
}

function speakReply(text) {
  if (!state.ttsEnabled || !("speechSynthesis" in window)) return;
  try {
    window.speechSynthesis.cancel();
    const clean = String(text).replace(/[*_`#]/g, "");
    const utter = new SpeechSynthesisUtterance(clean);
    utter.lang = state.voiceLang;
    window.speechSynthesis.speak(utter);
  } catch { /* ignore speechSynthesis errors */ }
}

function initVoiceControls() {
  const langBtn = $("voice-lang-btn");
  const micBtn = $("mic-btn");
  const ttsBtn = $("tts-toggle-btn");
  if (!langBtn || !micBtn || !ttsBtn) return;

  langBtn.onclick = () => {
    state.voiceLang = state.voiceLang === "en-IN" ? "hi-IN" : "en-IN";
    langBtn.textContent = state.voiceLang;
    toast(`Voice language: ${state.voiceLang}`);
  };

  if (!("speechSynthesis" in window)) {
    ttsBtn.disabled = true;
    ttsBtn.title = "Voice output not supported in this browser";
  } else {
    ttsBtn.onclick = () => {
      state.ttsEnabled = !state.ttsEnabled;
      ttsBtn.classList.toggle("active", state.ttsEnabled);
      ttsBtn.setAttribute("aria-pressed", String(state.ttsEnabled));
      if (!state.ttsEnabled) window.speechSynthesis.cancel();
      toast(state.ttsEnabled ? "Voice replies ON" : "Voice replies OFF");
    };
  }

  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRec) {
    micBtn.title = "Voice input not supported in this browser — type your message instead";
    micBtn.onclick = () => toast("Voice input is not supported in this browser; please type.", "info");
    return;
  }

  micBtn.onclick = () => {
    if (state.isListening && state.recognition) {
      state.recognition.stop();
      return;
    }
    const rec = new SpeechRec();
    rec.lang = state.voiceLang;
    // Keep listening across pauses between words; stop after a stretch of silence.
    rec.continuous = true;
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    state.recognition = rec;
    state.isListening = true;
    micBtn.classList.add("listening");
    micBtn.setAttribute("aria-pressed", "true");
    const chatInput = $("chat-input");
    const prevPlaceholder = chatInput.placeholder;
    const prevValue = chatInput.value;
    chatInput.placeholder = state.voiceLang === "hi-IN" ? "Bol rahe hain... sun raha hoon" : "Listening... speak now";

    const SILENCE_MS = 2000; // stop once the user has been quiet this long after speaking
    const MAX_LISTEN_MS = 30000; // hard cap on one voice message
    let transcript = "";
    let silenceTimer = null;
    const maxTimer = setTimeout(() => rec.stop(), MAX_LISTEN_MS);
    const armSilenceTimer = () => {
      clearTimeout(silenceTimer);
      silenceTimer = setTimeout(() => rec.stop(), SILENCE_MS);
    };

    rec.onresult = (event) => {
      // Rebuild from all results each time so words are never duplicated.
      let finalText = "";
      let interimText = "";
      for (let i = 0; i < event.results.length; i += 1) {
        const piece = event.results[i]?.[0]?.transcript || "";
        if (event.results[i].isFinal) finalText += piece;
        else interimText += piece;
      }
      transcript = `${finalText} ${interimText}`.replace(/\s+/g, " ").trim();
      chatInput.value = transcript;
      armSilenceTimer();
    };
    rec.onerror = (event) => {
      const code = event?.error || "";
      if (code === "not-allowed" || code === "service-not-allowed") {
        toast("Microphone is blocked for this site. Click the lock icon in the address bar, set Microphone to Allow, then reload.", "error");
      } else if (code === "no-speech") {
        if (!transcript) toast("No speech detected — tap the mic and speak clearly.", "info");
      } else if (code === "aborted") {
        /* stopped on purpose */
      } else if (code === "audio-capture") {
        toast("No microphone found — check your audio input device.", "error");
      } else if (code === "network") {
        toast("Browser speech service unreachable (common in Brave/offline) — use Chrome/Edge or type.", "error");
      } else {
        toast(`Could not capture voice (${code || "unknown"}) — please try again or type.`, "error");
      }
    };
    rec.onend = () => {
      clearTimeout(silenceTimer);
      clearTimeout(maxTimer);
      state.isListening = false;
      state.recognition = null;
      micBtn.classList.remove("listening");
      micBtn.setAttribute("aria-pressed", "false");
      chatInput.placeholder = prevPlaceholder;
      const message = transcript.trim();
      if (message) {
        chatInput.value = "";
        sendChat(message);
      } else {
        chatInput.value = prevValue;
      }
    };
    try {
      rec.start();
    } catch {
      rec.onend();
      toast("Voice input is already starting — tap the mic again in a moment.", "info");
    }
  };
}

/* ==================== INIT ==================== */

document.addEventListener("DOMContentLoaded", async () => {
  localStorage.setItem("twiggy_session", state.sessionId);

  window.addEventListener("offline", () => $("offline-banner").classList.remove("hidden"));
  window.addEventListener("online", () => $("offline-banner").classList.add("hidden"));
  if (!navigator.onLine) $("offline-banner").classList.remove("hidden");

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      $("menu-modal").classList.add("hidden");
      $("cart-drawer").classList.add("hidden");
      $("checkout-modal").classList.add("hidden");
    }
  });

  $("brand-home").onclick = () => { if (state.token) showTab("chat"); };
  $("location-pill").onclick = () => showTab("profile");
  $("see-all-explore-btn").onclick = () => showTab("explore");
  $("cart-trigger-btn").onclick = () => { $("cart-drawer").classList.remove("hidden"); refreshCart(); };
  $("mobile-cart-bar").onclick = () => { $("cart-drawer").classList.remove("hidden"); refreshCart(); };
  $("close-menu-btn").onclick = () => $("menu-modal").classList.add("hidden");
  $("close-cart-btn").onclick = () => $("cart-drawer").classList.add("hidden");
  $("close-checkout-btn").onclick = () => $("checkout-modal").classList.add("hidden");

  $("menu-modal").onclick = (e) => { if (e.target === $("menu-modal")) $("menu-modal").classList.add("hidden"); };
  $("cart-drawer").onclick = (e) => { if (e.target === $("cart-drawer")) $("cart-drawer").classList.add("hidden"); };
  $("checkout-modal").onclick = (e) => { if (e.target === $("checkout-modal")) $("checkout-modal").classList.add("hidden"); };

  $("show-login").onclick = () => {
    $("show-login").classList.add("active"); $("show-signup").classList.remove("active");
    $("login-form").classList.remove("hidden"); $("signup-form").classList.add("hidden");
  };
  $("show-signup").onclick = () => {
    $("show-signup").classList.add("active"); $("show-login").classList.remove("active");
    $("signup-form").classList.remove("hidden"); $("login-form").classList.add("hidden");
  };

  document.querySelectorAll(".demo-btn").forEach((btn) => {
    btn.onclick = () => {
      $("login-email").value = btn.dataset.email;
      $("login-password").value = "twiggy-demo-123";
    };
  });

  $("login-form").onsubmit = async (e) => {
    e.preventDefault();
    $("auth-error").classList.add("hidden");
    const btn = $("login-submit-btn");
    btn.disabled = true;
    try {
      const res = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email: $("login-email").value, password: $("login-password").value }),
      });
      state.token = res.token;
      localStorage.setItem("twiggy_token", res.token);
      resetChatSession();
      setSignedIn(res.profile);
    } catch (err) {
      $("auth-error").textContent = err.message;
      $("auth-error").classList.remove("hidden");
    } finally {
      btn.disabled = false;
    }
  };

  $("signup-form").onsubmit = async (e) => {
    e.preventDefault();
    $("auth-error").classList.add("hidden");
    const btn = $("signup-submit-btn");
    btn.disabled = true;
    try {
      const res = await api("/api/auth/signup", {
        method: "POST",
        body: JSON.stringify({
          name: $("signup-name").value,
          email: $("signup-email").value,
          password: $("signup-password").value,
          city: $("signup-city").value,
          diet: $("signup-diet").value,
          default_budget: Number($("signup-budget").value),
        }),
      });
      state.token = res.token;
      localStorage.setItem("twiggy_token", res.token);
      resetChatSession();
      setSignedIn(res.profile);
    } catch (err) {
      $("auth-error").textContent = err.message;
      $("auth-error").classList.remove("hidden");
    } finally {
      btn.disabled = false;
    }
  };

  document.querySelectorAll("#nav-tabs .nav-btn, #mobile-nav .mnav-btn").forEach((btn) => {
    btn.onclick = () => showTab(btn.dataset.tab);
  });

  $("logout-btn").onclick = async () => {
    try { await api("/api/auth/logout", { method: "POST" }); } catch { /* ignore */ }
    setSignedOut();
  };

  $("new-chat-btn").onclick = () => {
    resetChatSession();
    localStorage.removeItem(chatHistoryKey());
    restoreChatHistory();
    toast("Started a fresh conversation.");
  };

  document.querySelectorAll(".chip-prompt").forEach((chip) => {
    chip.onclick = () => sendChat(chip.dataset.prompt);
  });

  $("chat-form").onsubmit = (e) => {
    e.preventDefault();
    const val = $("chat-input").value.trim();
    if (!val) return;
    $("chat-input").value = "";
    sendChat(val);
  };

  initVoiceControls();

  $("sidebar-clear-cart-btn").onclick = clearCartAction;
  $("sidebar-refresh-order-btn").onclick = () => refreshOrders();
  $("orders-refresh-btn").onclick = () => refreshOrders();

  $("explore-search").oninput = () => {
    clearTimeout(state.exploreTimer);
    state.exploreTimer = setTimeout(loadExploreRestaurants, 280);
  };
  $("explore-sort").onchange = loadExploreRestaurants;
  $("explore-veg-only").onchange = loadExploreRestaurants;
  $("menu-search").oninput = renderMenuBody;

  $("profile-form").onsubmit = async (e) => {
    e.preventDefault();
    const allergens = Array.from(document.querySelectorAll('input[name="allergen"]:checked')).map((c) => c.value);
    const btn = $("save-profile-btn");
    btn.disabled = true;
    try {
      const updated = await api("/api/me/profile", {
        method: "PUT",
        body: JSON.stringify({
          name: $("prof-name").value,
          address: $("prof-address").value,
          city: $("prof-city").value,
          diet: $("prof-diet").value,
          allergens,
          default_budget: Number($("prof-budget").value),
        }),
      });
      $("profile-msg").textContent = "Saved!";
      toast("Safety preferences updated.", "success");
      setSignedIn(updated);
      showTab("profile");
    } catch (err) {
      toast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  };

  $("token-form").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const res = await api("/api/me/mcp-tokens", {
        method: "POST",
        body: JSON.stringify({ name: $("token-name").value }),
      });
      $("new-token-box").textContent = `Copy now (shown once): ${res.token}`;
      $("new-token-box").classList.remove("hidden");
      toast("MCP token created!", "success");
      loadTokens();
    } catch (err) {
      toast(err.message, "error");
    }
  };

  if (state.token) {
    try {
      const prof = await api("/api/me/profile");
      setSignedIn(prof);
    } catch {
      setSignedOut();
    }
  }
});
