/* UltronCLI chat client - vanilla JS, no frameworks (potato-PC friendly). */
"use strict";

const $ = (s) => document.querySelector(s);
const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
};

const state = {
  chatId: null,
  chats: [],
  config: null,
  status: null,
  streaming: false,
  provider: null,          // provider chosen in settings UI (before save)
  attached: [],            // [{path, name}]
  stopFlag: false,
};

/* ============================== API ============================== */
async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
    body: opts.body && typeof opts.body !== "string"
      ? JSON.stringify(opts.body) : opts.body,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

/* ============================ RENDER ============================= */
function renderStatus(s) {
  state.status = s;
  const ready = s.provider_ready
    ? `${s.provider} ✓` : `${s.provider} — no key`;
  $("#status-line").textContent =
    `v${s.version} · ${ready} · ${s.skills} skills`;
}

function renderChats() {
  const list = $("#chat-list");
  list.innerHTML = "";
  if (!state.chats.length) {
    list.appendChild(el("div", "empty", "No chats yet"));
    return;
  }
  for (const c of state.chats) {
    const item = el("div", "chat-item" + (c.id === state.chatId ? " active" : ""));
    item.appendChild(el("span", null, "💬 " + c.title));
    const del = el("button", "del", "×");
    del.title = "Delete";
    del.onclick = async (e) => {
      e.stopPropagation();
      if (!confirm("Delete this chat?")) return;
      await api("/api/chats/" + c.id, { method: "DELETE" });
      if (c.id === state.chatId) newChat();
      loadChats();
    };
    item.appendChild(del);
    item.onclick = () => openChat(c.id);
    list.appendChild(item);
  }
}

async function loadChats() {
  try {
    const d = await api("/api/chats");
    state.chats = d.chats || [];
    renderChats();
  } catch (e) { /* ignore */ }
}

function clearMessages() {
  $("#messages").innerHTML = "";
}

function newChat() {
  state.chatId = null;
  state.attached = [];
  renderAttachBar();
  $("#chat-title").textContent = "New chat";
  clearMessages();
  buildWelcome();
  renderChats();
  $("#input").focus();
}

function buildWelcome() {
  const w = el("div");
  w.id = "welcome";
  w.innerHTML = `
    <h1>UltronCLI</h1>
    <p>The AI that really does things. Tell me what you need in plain language:</p>
    <div class="chips"></div>`;
  const chips = w.querySelector(".chips");
  [
    "Build me a landing page for my bakery",
    "Fix and speed up my PC",
    "Install VS Code for me",
    "Make slides about climate change",
    "Scan my digital footprint and remove me from data brokers",
    "Read this contract and summarize the risks",
    "Write and debug a Python script",
    "Research the best budget laptops",
  ].forEach((t) => {
    const b = el("button", "chip", t);
    b.onclick = () => { $("#input").value = t; sendMessage(); };
    chips.appendChild(b);
  });
  $("#messages").appendChild(w);
}

async function openChat(id) {
  try {
    const chat = await api("/api/chats/" + id);
    state.chatId = id;
    $("#chat-title").textContent = chat.title || "Chat";
    clearMessages();
    for (const m of chat.messages || []) appendStoredMessage(m);
    renderChats();
    scrollToBottom();
  } catch (e) { console.error(e); }
}

/* ========================== MARKDOWN ============================ */
function escapeHtml(s) {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function mdToHtml(src) {
  // extract fenced code blocks first
  const fences = [];
  src = src.replace(/```(\w*)\n([\s\S]*?)```/g, (m, lang, code) => {
    fences.push({ lang, code });
    return `\x00CODE${fences.length - 1}\x00`;
  });
  let h = escapeHtml(src);

  // tables
  h = h.replace(/(?:^|\n)((?:\|.+\|)\n(?:\|[-: |]+\|)\n(?:\|.*\|(?:\n|$))+)/g, (m, tbl) => {
    const rows = tbl.trim().split("\n");
    const head = rows[0].split("|").slice(1, -1)
      .map((c) => `<th>${c.trim()}</th>`).join("");
    const body = rows.slice(2).map((r) =>
      `<tr>${r.split("|").slice(1, -1).map((c) => `<td>${c.trim()}</td>`).join("")}</tr>`
    ).join("");
    return `\n<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>\n`;
  });

  // inline formatting (order matters)
  h = h.replace(/`([^`\n]+)`/g, (m, c) => `<code>${c}</code>`);
  h = h.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  h = h.replace(/(^|[^*\w])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  h = h.replace(/\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g,
    '<a href="$2" target="_blank" rel="noopener">$1</a>');
  h = h.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g,
    '$1<a href="$2" target="_blank" rel="noopener">$2</a>');

  // block elements line by line
  const lines = h.split("\n");
  const out = [];
  let list = null, codeBlock = false;
  const closeList = () => { if (list) { out.push(`</${list}>`); list = null; } };
  for (const line of lines) {
    const t = line.trim();
    const codeM = t.match(/^\x00CODE(\d+)\x00$/);
    if (codeM) {
      closeList();
      const f = fences[+codeM[1]];
      const pre = document.createElement("pre");
      const code = document.createElement("code");
      code.textContent = f.code.replace(/\n$/, "");
      pre.appendChild(code);
      const btn = el("button", "copy", "copy");
      btn.onclick = () => {
        navigator.clipboard.writeText(f.code).then(() => {
          btn.textContent = "copied!"; setTimeout(() => (btn.textContent = "copy"), 1200);
        });
      };
      pre.appendChild(btn);
      out.push({ node: pre });
      continue;
    }
    if (/^###\s+/.test(t)) { closeList(); out.push(`<h3>${t.slice(4)}</h3>`); }
    else if (/^##\s+/.test(t)) { closeList(); out.push(`<h2>${t.slice(3)}</h2>`); }
    else if (/^#\s+/.test(t)) { closeList(); out.push(`<h1>${t.slice(2)}</h1>`); }
    else if (/^(-{3,}|\*{3,})$/.test(t)) { closeList(); out.push("<hr>"); }
    else if (/^>\s?/.test(t)) { closeList(); out.push(`<blockquote>${t.replace(/^>\s?/, "")}</blockquote>`); }
    else if (/^[-*]\s+/.test(t)) {
      if (list !== "ul") { closeList(); out.push("<ul>"); list = "ul"; }
      out.push(`<li>${t.slice(2)}</li>`);
    } else if (/^\d+\.\s+/.test(t)) {
      if (list !== "ol") { closeList(); out.push("<ol>"); list = "ol"; }
      out.push(`<li>${t.replace(/^\d+\.\s+/, "")}</li>`);
    } else if (t === "") { closeList(); }
    else {
      closeList();
      if (/^<table>|^<h[123]>|^<hr>|^<blockquote>/.test(t)) out.push(t);
      else out.push(`<p>${t}</p>`);
    }
  }
  closeList();

  // replace placeholders + raw table/html lines with nodes
  const wrap = document.createElement("div");
  let html = out.join("\n");
  // remove wrapping <p> around block html
  html = html.replace(/<p>(<(?:table|h[123]|hr|blockquote)[\s\S]*?)<\/p>/g, "$1");
  wrap.innerHTML = html;
  // swap code placeholders inside built DOM
  fences.forEach((f, i) => {
    wrap.querySelectorAll(`p`).forEach(() => {});
  });
  return wrap;
}

function appendMarkdown(container, text) {
  const node = mdToHtml(text);
  container.appendChild(node);
}

/* ======================= MESSAGE PLACEMENT ====================== */
function addUserMessage(text) {
  hideWelcome();
  const m = el("div", "msg user");
  m.appendChild(el("div", "avatar", "🧑"));
  const b = el("div", "bubble");
  b.textContent = text;
  m.appendChild(b);
  $("#messages").appendChild(m);
  scrollToBottom();
  return b;
}

function addAssistantShell() {
  const m = el("div", "msg assistant");
  m.appendChild(el("div", "avatar", "⚙"));
  const wrap = el("div");
  const toolsBox = el("div", "tools hidden");
  const bubble = el("div", "bubble");
  wrap.appendChild(toolsBox);
  wrap.appendChild(bubble);
  m.appendChild(wrap);
  $("#messages").appendChild(m);
  scrollToBottom();
  return { bubble, toolsBox, root: m };
}

function appendStoredMessage(msg) {
  if (msg.role === "user") addUserMessage(typeof msg.content === "string" ? msg.content : "");
  else if (msg.role === "assistant") {
    const shell = addAssistantShell();
    if (msg.content) appendMarkdown(shell.bubble, msg.content);
    if (msg.tool_calls && msg.tool_calls.length) {
      shell.toolsBox.classList.remove("hidden");
      for (const tc of msg.tool_calls) {
        let args = {};
        try { args = JSON.parse(tc.function.arguments || "{}"); } catch (e) {}
        addToolLine(shell.toolsBox, tc.function.name, args, true, "");
      }
    }
  }
}

function addToolLine(box, name, args, ok, preview) {
  box.classList.remove("hidden");
  const line = el("div", "tool-line" + (ok === false ? " err" : ""));
  const short = Object.entries(args || {}).map(([k, v]) => {
    const s = typeof v === "string" ? v : JSON.stringify(v);
    return `${k}=${s.length > 60 ? s.slice(0, 60) + "…" : s}`;
  }).join(", ");
  const b = el("b", null, "⚙ " + name);
  line.appendChild(b);
  line.appendChild(document.createTextNode(`(${short})`));
  if (preview) line.appendChild(el("span", "prev", preview));
  box.appendChild(line);
  scrollToBottom();
  return line;
}

function hideWelcome() {
  const w = document.getElementById("welcome");
  if (w) w.remove();
}

function scrollToBottom() {
  const m = $("#messages");
  m.scrollTop = m.scrollHeight;
}

/* ======================== SSE CHAT SEND ========================= */
async function sendMessage() {
  const input = $("#input");
  const text = input.value.trim();
  if (!text || state.streaming) return;

  let finalText = text;
  if (state.attached.length) {
    finalText += "\n\n" + state.attached
      .map((f) => `[attached file: ${f.path}]`).join("\n");
  }

  hideWelcome();
  addUserMessage(text + (state.attached.length
    ? "\n\n" + state.attached.map((f) => `📎 ${f.name}`).join("\n") : ""));
  input.value = "";
  autoGrow(input);
  state.attached = [];
  renderAttachBar();

  const shell = addAssistantShell();
  const cursor = el("span", "cursor");
  shell.bubble.appendChild(cursor);

  state.streaming = true;
  state.stopFlag = false;
  $("#btn-send").disabled = true;
  $("#btn-stop").classList.remove("hidden");

  let acc = "";
  let learning = null;
  let toolLine = null;

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ chat_id: state.chatId, message: finalText }),
    });
    if (!res.ok || !res.body) throw new Error("Request failed: " + res.status);

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      if (state.stopFlag) { reader.cancel(); break; }
      buf += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        if (!chunk.startsWith("data:")) continue;
        const payload = chunk.slice(5).trim();
        if (payload === "[DONE]") continue;
        let ev;
        try { ev = JSON.parse(payload); } catch (e) { continue; }
        handleEvent(ev);
      }
    }
  } catch (e) {
    appendMarkdown(shell.bubble, `**Error:** ${e.message}`);
  } finally {
    cursor.remove();
    state.streaming = false;
    $("#btn-send").disabled = false;
    $("#btn-stop").classList.add("hidden");
    loadChats();
    if (state.chatId) $("#chat-title").textContent =
      (state.chats.find((c) => c.id === state.chatId) || {}).title || $("#chat-title").textContent;
  }

  function handleEvent(ev) {
    switch (ev.type) {
      case "start":
        state.chatId = ev.chat_id;
        break;
      case "delta":
        cursor.remove();
        acc += ev.text;
        shell.bubble.textContent = "";
        appendMarkdown(shell.bubble, acc);
        shell.bubble.appendChild(cursor);
        scrollToBottom();
        break;
      case "tool":
        toolLine = addToolLine(shell.toolsBox, ev.name, ev.args, null, "");
        break;
      case "tool_result":
        if (toolLine) {
          toolLine.classList.toggle("err", ev.ok === false);
          const prev = toolLine.querySelector(".prev");
          if (ev.preview) {
            if (prev) prev.textContent = ev.preview;
            else toolLine.appendChild(el("span", "prev", ev.preview));
          }
        }
        break;
      case "nudge":
        addToolLine(shell.toolsBox, "learning_nudge", {}, true,
          "persisting knowledge to UData…");
        break;
      case "error":
        cursor.remove();
        if (!acc) appendMarkdown(shell.bubble, `**Error:** ${ev.message}`);
        else {
          const e = el("div", "err-text", ev.message);
          shell.bubble.appendChild(e);
        }
        break;
      case "done":
        cursor.remove();
        if (!acc && ev.text) { acc = ev.text; appendMarkdown(shell.bubble, acc); }
        learning = ev.learning;
        if (learning && (learning.skills || learning.facts || []).length) {
          const note = el("div", "learn-note");
          const bits = [];
          if ((learning.skills || []).length)
            bits.push("📚 learned: " + learning.skills.join(", "));
          if ((learning.facts || []).length)
            bits.push("🧠 remembered " + learning.facts.length + " fact(s)");
          note.textContent = bits.join(" · ");
          shell.root.querySelector(".bubble").appendChild(note);
        }
        break;
      case "saved":
        if (ev.chat_id) state.chatId = ev.chat_id;
        break;
    }
  }
}

function stopChat() {
  state.stopFlag = true;
  if (state.chatId) {
    api("/api/stop", { method: "POST", body: { run_key: state.chatId } })
      .catch(() => {});
  }
}

/* ========================== ATTACH ============================== */
function renderAttachBar() {
  const bar = $("#attach-bar");
  if (!state.attached.length) { bar.classList.add("hidden"); bar.innerHTML = ""; return; }
  bar.classList.remove("hidden");
  bar.innerHTML = "";
  for (const f of state.attached) {
    const pill = el("span", "attach-pill", `📎 ${f.name} `);
    const x = el("button", null, "×");
    x.style.cssText = "background:none;border:none;color:#f85149";
    x.onclick = () => {
      state.attached = state.attached.filter((a) => a.path !== f.path);
      renderAttachBar();
    };
    pill.appendChild(x);
    bar.appendChild(pill);
  }
}

async function uploadFiles(files) {
  for (const file of files) {
    try {
      const body = await file.arrayBuffer();
      const res = await fetch(`/api/upload?name=${encodeURIComponent(file.name)}`, {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body,
      });
      const data = await res.json();
      if (data.path) state.attached.push({ path: data.path, name: file.name });
    } catch (e) { console.error("upload failed", e); }
  }
  renderAttachBar();
}

/* ========================== SETTINGS ============================ */
async function openSettings() {
  try {
    const cfg = await api("/api/config");
    state.config = cfg;
    state.provider = cfg.provider;
    renderProviderCards(cfg);
    fillProviderForm(cfg);
    $("#set-learn").checked = !!cfg.learning.enabled;
    $("#set-reflect").checked = !!cfg.learning.reflect;
    $("#set-nudge").checked = !!cfg.learning.nudge;
    $("#set-auto-install").checked = !!cfg.safety.auto_confirm_installs;
    $("#test-result").textContent = "";
    $("#save-result").textContent = "";
    $("#modal-settings").classList.remove("hidden");
  } catch (e) { alert("Could not load settings: " + e.message); }
}

function renderProviderCards(cfg) {
  const box = $("#provider-cards");
  box.innerHTML = "";
  for (const [name, p] of Object.entries(cfg.providers || {})) {
    const card = el("div", "pcard" + (name === state.provider ? " active" : ""));
    card.innerHTML = `
      <div class="pname">${p.label || name}</div>
      <div class="pmodel">${p.model || ""}</div>
      <span class="badge ${p.api_key_set ? "" : "off"}">${p.api_key_set ? "key set" : "no key"}</span>`;
    card.onclick = () => {
      state.provider = name;
      box.querySelectorAll(".pcard").forEach((c) => c.classList.remove("active"));
      card.classList.add("active");
      fillProviderForm(cfg, name);
    };
    box.appendChild(card);
  }
}

function fillProviderForm(cfg, name) {
  name = name || state.provider;
  const p = (cfg.providers || {})[name] || {};
  $("#set-key").value = "";
  $("#set-key").placeholder = p.api_key_set
    ? `key set (${p.api_key_hint || "****"}) — paste to replace`
    : "paste API key…";
  $("#set-model").value = p.model || "";
  $("#set-base").value = p.base_url || "";
  $("#set-key").disabled = name === "mock";
}

async function saveSettings() {
  const name = state.provider;
  const patch = {
    provider: name,
    providers: {},
    learning: {
      enabled: $("#set-learn").checked,
      reflect: $("#set-reflect").checked,
      nudge: $("#set-nudge").checked,
    },
    safety: { auto_confirm_installs: $("#set-auto-install").checked },
  };
  patch.providers[name] = { model: $("#set-model").value.trim() };
  if ($("#set-base").value.trim()) patch.providers[name].base_url = $("#set-base").value.trim();
  const key = $("#set-key").value.trim();
  if (key) patch.providers[name].api_key = key;
  try {
    const d = await api("/api/config", { method: "POST", body: patch });
    state.config = d.config;
    $("#save-result").textContent = "✓ Saved to UData/config.json";
    renderStatus(await api("/api/status"));
    renderProviderCards(d.config);
  } catch (e) {
    $("#save-result").textContent = "✗ " + e.message;
  }
}

async function testProvider() {
  const name = state.provider;
  $("#test-result").textContent = "testing…";
  try {
    // save first so the test uses the typed key
    if ($("#set-key").value.trim()) await saveSettings();
    const d = await api("/api/config/test", { method: "POST", body: { provider: name } });
    $("#test-result").textContent = (d.ok ? "✓ " : "✗ ") + d.message;
    $("#test-result").style.color = d.ok ? "#3fb950" : "#f85149";
  } catch (e) {
    $("#test-result").textContent = "✗ " + e.message;
    $("#test-result").style.color = "#f85149";
  }
}

/* ============================ SKILLS ============================ */
async function openSkills() {
  try {
    const d = await api("/api/skills");
    const box = $("#skills-list");
    box.innerHTML = "";
    if (!d.skills.length) {
      box.appendChild(el("div", "empty",
        "No skills yet — they appear as UltronCLI learns from tasks."));
    }
    for (const s of d.skills) {
      const card = el("div", "skill-card");
      card.innerHTML = `<h4>${escapeHtml(s.name)} <span class="muted">v${s.version}</span></h4>
        <div class="meta">used ${s.uses}× · ${s.successes} ok${s.trigger ? " · triggers: " + escapeHtml(s.trigger) : ""}</div>
        <div class="meta">${escapeHtml(s.description)}</div>`;
      const pre = el("pre", null, s.body || "");
      card.appendChild(pre);
      box.appendChild(card);
    }
    $("#modal-skills").classList.remove("hidden");
  } catch (e) { alert(e.message); }
}

/* ============================ WIRE ============================== */
function autoGrow(ta) {
  ta.style.height = "auto";
  ta.style.height = Math.min(ta.scrollHeight, 160) + "px";
}

function wire() {
  $("#btn-send").onclick = sendMessage;
  $("#btn-stop").onclick = stopChat;
  $("#btn-new").onclick = newChat;
  $("#btn-settings").onclick = openSettings;
  $("#btn-skills").onclick = openSkills;
  $("#btn-save").onclick = saveSettings;
  $("#btn-test").onclick = testProvider;
  $("#btn-attach").onclick = () => $("#file-input").click();
  $("#file-input").onchange = (e) => { uploadFiles(e.target.files); e.target.value = ""; };
  $("#btn-collapse").onclick = () => $("#sidebar").classList.add("collapsed");
  $("#btn-open-side").onclick = () => $("#sidebar").classList.toggle("collapsed");

  const input = $("#input");
  input.addEventListener("input", () => autoGrow(input));
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMessage(); }
  });

  document.querySelectorAll("[data-close]").forEach((b) => {
    b.onclick = () => b.closest(".modal").classList.add("hidden");
  });
  document.querySelectorAll(".modal").forEach((m) => {
    m.addEventListener("click", (e) => {
      if (e.target === m) m.classList.add("hidden");
    });
  });
  document.querySelectorAll("#welcome .chip").forEach((b) => {
    b.onclick = () => { input.value = b.textContent; sendMessage(); };
  });

  // drag & drop files onto the chat
  document.addEventListener("dragover", (e) => e.preventDefault());
  document.addEventListener("drop", (e) => {
    e.preventDefault();
    if (e.dataTransfer && e.dataTransfer.files.length) uploadFiles(e.dataTransfer.files);
  });
}

async function init() {
  wire();
  try { renderStatus(await api("/api/status")); } catch (e) {}
  await loadChats();
  if (state.chats.length) openChat(state.chats[0].id);
  else newChat();
}

init();
