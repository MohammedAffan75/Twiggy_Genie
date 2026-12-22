const state = {
  token: localStorage.getItem("twiggy_token") || "",
  sessionId: `sess_${Math.random().toString(36).slice(2, 10)}`,
  profile: null,
};

const $ = (id) => document.getElementById(id);

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (state.token) headers["Authorization"] = `Bearer ${state.token}`;
  if (opts.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
  const resp = await fetch(path, { ...opts, headers });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.message || `Request failed (${resp.status})`);
  return data;
}

function showTab(name) {
  for (const v of ["chat-view", "profile-view", "tokens-view"]) {
    $(v).classList.toggle("hidden", v !== `${name}-view`);
  }
  document.querySelectorAll("#nav-tabs .tab").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === name);
  });
  if (name === "profile") loadProfile();
  if (name === "tokens") loadTokens();
}

function setSignedIn(profile) {
  state.profile = profile;
  $("auth-view").classList.add("hidden");
  $("nav-tabs").classList.remove("hidden");
  $("user-badge").textContent = `${profile.city} · ${profile.diet}` +
    (profile.allergens.length ? ` · no ${profile.allergens.join(", ")}` : "");
  showTab("chat");
  refreshCart();
  refreshOrder();
}

function setSignedOut() {
  state.token = "";
  localStorage.removeItem("twiggy_token");
  $("auth-view").classList.remove("hidden");
  $("nav-tabs").classList.add("hidden");
  for (const v of ["chat-view", "profile-view", "tokens-view"]) $(v).classList.add("hidden");
  $("user-badge").textContent = "Not signed in";
}

async function refreshCart() {
  try {
    const cart = await api("/api/cart");
    renderCart(cart);
  } catch { /* ignore */ }
}

function renderCart(cart) {
  const el = $("cart-body");
  if (!cart || !cart.items || cart.items.length === 0) {
    el.innerHTML = '<span class="muted">Cart is empty.</span>';
    return;
  }
  const rows = cart.items.map(
    (it) => `<div class="cart-row"><span>${it.qty}x ${it.name}</span><span>Rs ${it.line_total}</span></div>`
  ).join("");
  const eta = cart.eta ? `<div class="muted">ETA: ${cart.eta.total_min} min</div>` : "";
  el.innerHTML = `<div><strong>${cart.restaurant?.name || ""}</strong></div>${rows}` +
    `<div class="cart-total"><span>Total</span><span>Rs ${cart.total}</span></div>${eta}`;
}

async function refreshOrder() {
  const el = $("order-body");
  try {
    const ord = await api("/api/orders/track");
    const events = (ord.events || []).map((e) => `${e.to_status}`).join(" -> ");
    el.innerHTML = `<div><strong>${ord.status}</strong> · Rs ${ord.total}</div>` +
      `<div class="muted">${ord.restaurant_name} · ETA rem: ${ord.eta_remaining_min} min</div>` +
      `<div class="muted" style="margin-top:4px">${events}</div>`;
  } catch {
    el.innerHTML = '<span class="muted">No active order yet.</span>';
  }
}

async function loadProfile() {
  const p = await api("/api/me/profile");
  $("prof-name").value = p.name;
  $("prof-address").value = p.address;
  $("prof-city").value = p.city;
  $("prof-diet").value = p.diet;
  $("prof-budget").value = p.default_budget;
  document.querySelectorAll('input[name="allergen"]').forEach((cb) => {
    cb.checked = p.allergens.includes(cb.value);
  });
}

async function loadTokens() {
  const list = await api("/api/me/mcp-tokens");
  const el = $("tokens-list");
  if (!list.length) {
    el.innerHTML = '<p class="muted">No MCP tokens yet.</p>';
    return;
  }
  el.innerHTML = list.map((t) => `
    <div class="token-row">
      <div><strong>${t.name || "MCP Token"}</strong><div class="muted">${t.revoked_at ? "Revoked" : "Active"}</div></div>
      ${t.revoked_at ? "" : `<button class="btn-ghost small" onclick="revokeToken('${t.id}')">Revoke</button>`}
    </div>
  `).join("");
}

window.revokeToken = async (id) => {
  await api(`/api/me/mcp-tokens/${id}`, { method: "DELETE" });
  loadTokens();
};

function appendMessage(role, text = "") {
  const wrap = document.createElement("div");
  wrap.className = `msg ${role}`;
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = text;
  wrap.appendChild(bubble);
  $("messages").appendChild(wrap);
  $("messages").scrollTop = $("messages").scrollHeight;
  return { wrap, bubble };
}

async function sendChat(text) {
  appendMessage("user", text);
  const { wrap, bubble } = appendMessage("assistant", "");
  const details = document.createElement("details");
  details.className = "trace-details hidden";
  const summary = document.createElement("summary");
  summary.textContent = "Tool calls (0)";
  details.appendChild(summary);
  wrap.appendChild(details);

  let traceCount = 0;
  $("send-btn").disabled = true;

  try {
    const resp = await fetch("/api/genie/chat", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Authorization": `Bearer ${state.token}`,
      },
      body: JSON.stringify({ message: text, session_id: state.sessionId }),
    });
    if (!resp.ok || !resp.body) throw new Error(`Chat failed (${resp.status})`);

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

        if (ev === "token") {
          bubble.textContent += payload.delta || "";
        } else if (ev === "tool_call") {
          traceCount += 1;
          details.classList.remove("hidden");
          summary.textContent = `Tool calls (${traceCount})`;
          const item = document.createElement("div");
          item.className = "trace-item";
          item.textContent = `-> ${payload.name}(${JSON.stringify(payload.args)})`;
          details.appendChild(item);
        } else if (ev === "tool_result") {
          const item = document.createElement("div");
          item.className = "trace-item";
          item.textContent = `<- ${payload.name} [${payload.code}]: ${payload.summary}`;
          details.appendChild(item);
          if (payload.name === "place_order" && payload.ok) refreshOrder();
        } else if (ev === "cart_updated") {
          renderCart(payload.cart);
        } else if (ev === "error") {
          bubble.textContent += `\n[Error: ${payload.message}]`;
        }
        $("messages").scrollTop = $("messages").scrollHeight;
      }
    }
  } catch (err) {
    bubble.textContent = err.message;
  } finally {
    $("send-btn").disabled = false;
  }
}

document.addEventListener("DOMContentLoaded", async () => {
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
    try {
      const res = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email: $("login-email").value, password: $("login-password").value }),
      });
      state.token = res.token;
      localStorage.setItem("twiggy_token", res.token);
      setSignedIn(res.profile);
    } catch (err) {
      $("auth-error").textContent = err.message;
      $("auth-error").classList.remove("hidden");
    }
  };

  $("signup-form").onsubmit = async (e) => {
    e.preventDefault();
    $("auth-error").classList.add("hidden");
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
      setSignedIn(res.profile);
    } catch (err) {
      $("auth-error").textContent = err.message;
      $("auth-error").classList.remove("hidden");
    }
  };

  document.querySelectorAll("#nav-tabs .tab").forEach((btn) => {
    btn.onclick = () => showTab(btn.dataset.tab);
  });

  $("logout-btn").onclick = async () => {
    try { await api("/api/auth/logout", { method: "POST" }); } catch { /* ignore */ }
    setSignedOut();
  };

  $("chat-form").onsubmit = (e) => {
    e.preventDefault();
    const val = $("chat-input").value.trim();
    if (!val) return;
    $("chat-input").value = "";
    sendChat(val);
  };

  $("clear-cart-btn").onclick = async () => renderCart(await api("/api/cart", { method: "DELETE" }));
  $("refresh-order-btn").onclick = refreshOrder;

  $("profile-form").onsubmit = async (e) => {
    e.preventDefault();
    const allergens = Array.from(document.querySelectorAll('input[name="allergen"]:checked')).map((c) => c.value);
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
    $("profile-msg").textContent = "Profile saved!";
    setSignedIn(updated);
    showTab("profile");
  };

  $("token-form").onsubmit = async (e) => {
    e.preventDefault();
    const res = await api("/api/me/mcp-tokens", {
      method: "POST",
      body: JSON.stringify({ name: $("token-name").value }),
    });
    $("new-token-box").textContent = `Copy now (shown once): ${res.token}`;
    $("new-token-box").classList.remove("hidden");
    loadTokens();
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
