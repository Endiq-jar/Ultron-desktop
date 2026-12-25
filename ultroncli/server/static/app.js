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
  if (!isSmall()) $("#input").focus();
  closeDrawer();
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
    closeDrawer();
  } catch (e) { console.error(e); }
}

/* ========================== MARKDOWN ============================ */
function escapeHtml(s) {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function makeCodeBlock(f) {
  const pre = document.createElement("pre");
  const code = document.createElement("code");
  code.textContent = String(f.code ?? "").replace(/\n$/, "");
  pre.appendChild(code);
  const btn = el("button", "copy", "copy");
  btn.onclick = () => {
    navigator.clipboard.writeText(String(f.code ?? "")).then(() => {
      btn.textContent = "copied!";
      setTimeout(() => (btn.textContent = "copy"), 1200);
    });
  };
  pre.appendChild(btn);
  return pre;
}

// =============== interactive questions (MCQ / fill / true-false / QA) ===============
// A run of numbered items where EVERY item looks like a question becomes a
// ChatGPT-style answer widget; anything else stays plain markdown.
function isQuestionItem(item) {
  const t = (item.text || "").trim();
  if (!t || t.length > 300) return false;
  const sub = (item.sub || []);
  const full = t + " " + sub.join(" ");
  if (/\?(\s|$)/.test(t)) return true;
  if (/_{3,}|\b____|\[blank\]/i.test(full)) return true;
  if (/true\s*or\s*false/i.test(full)) return true;
  const optLines = sub.filter(l => /^\s*(?:[-*•]|\(?[a-dA-D][).])\s+/.test(l));
  if (optLines.length >= 2 && optLines.length <= 8) return true;
  const bold = t.match(/\*\*[^*]+\*\*/g);
  if (bold) {
    // form field: "Your **email address** (optional, ...)" - text after the
    // final bold segment may only be punctuation
    const tail = t.replace(/\([^)]*\)/g, "")
                  .split(/\*\*[^*]+\*\*/).pop().trim()
                  .replace(/^[:：,\-–—]+/, "").trim();
    if (tail.length <= 3) return true;
  }
  return false;
}

function extractQuizSegments(text) {
  const lines = String(text || "").split("\n").map(l => l.replace(/\r$/, ""));
  const segs = [];
  let buf = [];
  const flushMd = () => {
    const t = buf.join("\n");
    if (t.trim()) segs.push({ type: "md", text: t });
    buf = [];
  };
  let i = 0;
  while (i < lines.length) {
    if (/^\s*\d+[.)]\s+\S/.test(lines[i])) {
      const run = [];
      let j = i;
      while (j < lines.length) {
        const im = lines[j].match(/^\s*(\d+)[.)]\s+(.*)$/);
        if (im) {
          const item = { num: im[1], text: im[2], sub: [] };
          j++;
          while (j < lines.length && lines[j].trim() !== "" &&
                 !/^\s*\d+[.)]\s+/.test(lines[j]) &&
                 (/^\s{2,}\S/.test(lines[j]) ||
                  /^\s*[-*•]\s+/.test(lines[j]) ||
                  /^\s*\(?[a-dA-D][).]\s+/.test(lines[j]))) {
            item.sub.push(lines[j]);
            j++;
          }
          run.push(item);
        } else if (lines[j].trim() === "") {
          let k = j;
          while (k < lines.length && lines[k].trim() === "") k++;
          if (k < lines.length && /^\s*\d+[.)]\s+/.test(lines[k])) { j = k; continue; }
          break;
        } else break;
      }
      if (run.length && run.every(isQuestionItem)) {
        flushMd();
        segs.push({ type: "quiz", items: run });
        i = j;
        continue;
      }
      for (let k = i; k < j; k++) buf.push(lines[k]);
      i = j;
      continue;
    }
    buf.push(lines[i]);
    i++;
  }
  flushMd();
  return segs;
}

function parseOptions(item) {
  const out = [];
  for (const line of item.sub || []) {
    const m = line.match(/^\s*(?:[-*•]|\(?[a-dA-D][).])\s+(.+)$/);
    if (m && m[1].trim()) out.push(m[1].trim());
  }
  return [...new Set(out)].slice(0, 8);
}

function buildQuizWidget(seg) {
  const wrap = el("div", "quiz");
  wrap.appendChild(el("div", "quiz-head", "📋 Answer the questions — then hit Submit"));
  const uid = "quiz_" + Date.now().toString(36) + Math.floor(Math.random() * 1e4).toString(36);
  seg.items.forEach((item, idx) => {
    const q = el("div", "q");
    const qt = el("div", "q-text");
    qt.appendChild(mdToHtml((idx + 1) + ". " + item.text));
    q.appendChild(qt);
    const opts = parseOptions(item);
    if (opts.length >= 2) {
      const box = el("div", "q-opts");
      opts.forEach((label) => {
        const lab = el("label", "q-opt");
        const r = document.createElement("input");
        r.type = "radio";
        r.name = uid + "_" + idx;
        r.value = label;
        lab.appendChild(r);
        lab.appendChild(document.createTextNode(" " + label));
        box.appendChild(lab);
      });
      q.appendChild(box);
    } else {
      const inp = document.createElement("input");
      inp.type = "text";
      inp.className = "q-input";
      inp.placeholder = "Your answer…";
      inp.dataset.qidx = String(idx);
      q.appendChild(inp);
    }
    wrap.appendChild(q);
  });
  const row = el("div", "quiz-actions");
  const btn = el("button", "primary quiz-submit", "Submit answers");
  const msg = el("span", "quiz-msg muted", "");
  row.appendChild(btn);
  row.appendChild(msg);
  wrap.appendChild(row);
  btn.onclick = () => {
    const answers = [];
    let any = false;
    wrap.querySelectorAll(".q").forEach((qEl, idx) => {
      const r = qEl.querySelector("input[type=radio]:checked");
      const inp = qEl.querySelector("input.q-input");
      const v = r ? r.value : (inp ? inp.value.trim() : "");
      if (v) any = true;
      answers.push((idx + 1) + ". " + (v || "—"));
    });
    if (!any) { msg.textContent = "Answer at least one question first"; return; }
    btn.disabled = true;
    msg.textContent = "✓ sent";
    $("#input").value = answers.join("\n");
    sendMessage();
  };
  return wrap;
}

// Render assistant text: markdown segments + any embedded question widgets.
function renderAssistantRich(container, text) {
  container.innerHTML = "";
  for (const seg of extractQuizSegments(String(text || ""))) {
    if (seg.type === "quiz") container.appendChild(buildQuizWidget(seg));
    else container.appendChild(mdToHtml(seg.text));
  }
}

function mdToHtml(src) {
  // extract fenced code blocks first; placeholders are swapped for
  // real <pre> nodes AFTER the HTML is built (pushing DOM nodes into
  // the line array used to stringify them as "[object Object]")
  const fences = [];
  src = String(src ?? "").replace(/```(\w*)\n([\s\S]*?)```/g, (m, lang, code) => {
    fences.push({ lang, code });
    return `\n\x00CODE${fences.length - 1}\x00\n`;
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
  h = h.replace(/~~([^~\n]+)~~/g, "<del>$1</del>");
  h = h.replace(/!\[([^\]\n]*)\]\((https?:\/\/[^)\s]+)\)/g,
    '<img src="$2" alt="$1" style="max-width:100%">');
  h = h.replace(/\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g,
    '<a href="$2" target="_blank" rel="noopener">$1</a>');
  h = h.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g,
    '$1<a href="$2" target="_blank" rel="noopener">$2</a>');

  // block elements line by line
  const lines = h.split("\n");
  const out = [];
  let list = null;
  const closeList = () => { if (list) { out.push(`</${list}>`); list = null; } };
  for (const line of lines) {
    const t = line.trim();
    if (t.includes("\x00CODE")) { closeList(); out.push(line); continue; }
    const hm = t.match(/^(#{1,6})\s+(.*)$/);
    if (hm) {
      closeList();
      const lvl = hm[1].length;
      out.push(`<h${lvl}>${hm[2]}</h${lvl}>`);
    }
    else if (/^(-{3,}|\*{3,})$/.test(t)) { closeList(); out.push("<hr>"); }
    else if (/^>\s?/.test(t)) { closeList(); out.push(`<blockquote>${t.replace(/^>\s?/, "")}</blockquote>`); }
    else if (/^[-*]\s+\[([ xX])\]\s+(.*)$/.test(t)) {
      const m = t.match(/^[-*]\s+\[([ xX])\]\s+(.*)$/);
      if (list !== "ul") { closeList(); out.push("<ul>"); list = "ul"; }
      out.push(`<li class="task">${m[1].toLowerCase() === "x" ? "☑" : "☐"} ${m[2]}</li>`);
    }
    else if (/^[-*]\s+/.test(t)) {
      if (list !== "ul") { closeList(); out.push("<ul>"); list = "ul"; }
      out.push(`<li>${t.slice(2)}</li>`);
    } else if (/^\d+[.)]\s+/.test(t)) {
      if (list !== "ol") { closeList(); out.push("<ol>"); list = "ol"; }
      out.push(`<li>${t.replace(/^\d+[.)]\s+/, "")}</li>`);
    } else if (t === "") { closeList(); }
    else {
      closeList();
      if (/^<table>|^<h[1-6]>|^<hr>|^<blockquote>/.test(t)) out.push(t);
      else out.push(`<p>${t}</p>`);
    }
  }
  closeList();

  const wrap = document.createElement("div");
  wrap.innerHTML = out.join("\n");
  // swap \x00CODEn\x00 placeholders for real code-block nodes
  const walker = document.createTreeWalker(wrap, NodeFilter.SHOW_TEXT);
  const pending = [];
  while (walker.nextNode()) {
    const n = walker.currentNode;
    if (n.nodeValue.includes("\x00CODE")) pending.push(n);
  }
  for (const n of pending) {
    const parts = n.nodeValue.split(/\x00CODE(\d+)\x00/);
    if (parts.length < 3) continue;
    const frag = document.createDocumentFragment();
    parts.forEach((part, i) => {
      if (i % 2 === 0) {
        if (part) frag.appendChild(document.createTextNode(part));
      } else {
        frag.appendChild(makeCodeBlock(fences[+part] || { lang: "", code: "" }));
      }
    });
    if (n.parentNode) n.parentNode.replaceChild(frag, n);
  }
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
  appendMarkdown(b, text);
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
  return { bubble, toolsBox, root: m, wrap };
}

function appendStoredMessage(msg) {
  if (msg.role === "user") addUserMessage(typeof msg.content === "string" ? msg.content : "");
  else if (msg.role === "assistant") {
    const shell = addAssistantShell();
    if (msg.content) renderAssistantRich(shell.bubble, msg.content);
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
  let thinkAcc = "";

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
      case "reasoning": {
        // always-on deep thinking: stream the model's thought process
        // into a collapsible block above the answer
        if (!shell.thinkBox) {
          shell.thinkBox = el("details", "think-box");
          shell.thinkBox.open = true;
          shell.thinkBox.appendChild(
            el("summary", null, "🧠 deep thinking"));
          shell.thinkText = el("div", "think-text");
          shell.thinkBox.appendChild(shell.thinkText);
          shell.wrap.insertBefore(shell.thinkBox, shell.bubble);
        }
        thinkAcc += ev.text || "";
        if (thinkAcc.length > 8000) thinkAcc = thinkAcc.slice(-8000);
        shell.thinkText.textContent = thinkAcc;
        scrollToBottom();
        break;
      }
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
      case "route":
        addToolLine(shell.toolsBox, "ai_route", {}, true,
          `${ev.provider}/${ev.model} — ${ev.reason}`);
        break;
      case "route_done":
        if (ev.attempts && ev.attempts.length > 1) {
          addToolLine(shell.toolsBox, "ai_route_done", {}, true,
            `served by ${ev.provider} after ${ev.attempts.length} attempts`);
        }
        break;
      case "failover":
        addToolLine(shell.toolsBox, "ai_failover", {}, false,
          `${ev.from} → ${ev.to}: ${ev.reason}`);
        break;
      case "model_failover":
        addToolLine(shell.toolsBox, "ai_model_failover", {}, false,
          `${ev.provider}: model ${ev.from_model ?? "default"} → ` +
          `${ev.to_model ?? "default"}: ${ev.reason}`);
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
        if (!acc && ev.text) acc = ev.text;
        if (acc) {
          // final render: markdown + any interactive question widgets
          shell.bubble.innerHTML = "";
          renderAssistantRich(shell.bubble, acc);
        }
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
    // pull every known model for the selected provider so the full list
    // is visible WITHOUT clearing the field first
    try { provState = provState || await api("/api/providers"); } catch (e) {}
    renderSettingModelList(state.provider, cfg);
  } catch (e) { alert("Could not load settings: " + e.message); }
}

function renderSettingModelList(name, cfg) {
  const box = $("#set-models-all");
  if (!box) return;
  cfg = cfg || state.config || {};
  let models = ((cfg.providers || {})[name] || {}).models || [];
  if (!models.length) {
    models = (((provState || {}).providers || []).find(p => p.name === name) || {}).models || [];
  }
  const dl = $("#set-model-list");
  if (dl) dl.innerHTML = models.map(m => `<option value="${escapeHtml(m)}">`).join("");
  if (!models.length) { box.innerHTML = ""; return; }
  box.innerHTML =
    `<div class="muted" style="margin-top:6px">All ${models.length} ${escapeHtml(name)} models — click one to use it:</div>` +
    `<div style="max-height:132px;overflow:auto;border:1px solid var(--line);border-radius:10px;padding:6px;background:var(--bg2)">` +
    models.map(m => `<span class="badge-pill set-model-chip" data-m="${escapeHtml(m)}" style="margin:2px;cursor:pointer">${escapeHtml(m)}</span>`).join("") +
    `</div>`;
  box.querySelectorAll(".set-model-chip").forEach(ch => {
    ch.onclick = () => {
      $("#set-model").value = ch.dataset.m;
      box.querySelectorAll(".set-model-chip").forEach(c => c.classList.remove("sel"));
      ch.classList.add("sel");
    };
  });
}

// provider brand logos (icons/ folder - see icons/CREDITS.md)
const PROVIDER_LOGOS = {
  gemini: "icons/gemini.png",
  groq: "icons/groq.svg",
  openrouter: "icons/openrouter.svg",
  nvidia: "icons/nvidia.png",
  mock: "icons/bot.png",
};
function providerLogo(name) {
  const src = PROVIDER_LOGOS[name];
  return src ? `<img class="plogo" src="${src}" alt="">` : "";
}

function renderProviderCards(cfg) {
  const box = $("#provider-cards");
  box.innerHTML = "";
  for (const [name, p] of Object.entries(cfg.providers || {})) {
    const card = el("div", "pcard" + (name === state.provider ? " active" : ""));
    const nModels = (p.models || []).length;
    card.innerHTML = `
      <div class="pname">${providerLogo(name)}${escapeHtml(p.label || name)}</div>
      <div class="pmodel">${p.model || ""}</div>
      <span class="badge ${p.api_key_set ? "" : "off"}">${p.api_key_set ? "key set" : "no key"}</span>
      ${nModels ? `<span class="badge-pill">${nModels} models</span>` : ""}`;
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
  renderSettingModelList(name, cfg);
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

/* ========================= PROVIDERS PAGE ======================= */
let provState = null;   // full /api/providers payload
let provSelected = null;

async function openProviders() {
  try {
    provState = await api("/api/providers");
    renderProviders();
    $("#modal-providers").classList.remove("hidden");
  } catch (e) { alert("Could not load providers: " + e.message); }
}

function renderProviders() {
  const s = provState;
  if (!s) return;
  const grid = $("#prov-cards");
  grid.innerHTML = "";
  for (const p of s.providers) {
    const h = p.health || {};
    const card = el("div", "pcard" + (p.name === (s.active || provSelected) ? " active" : ""));
    card.innerHTML = `
      <div class="pname">${providerLogo(p.name)}${escapeHtml(p.label)}</div>
      <div class="pmodel">${escapeHtml(p.model || "")}</div>
      <span class="plabel ${p.configured ? "" : "off"}">${p.configured ? "● key set" : "○ no key"}</span>
      ${(p.models || []).length ? `<span class="badge-pill">${p.models.length} models</span>` : ""}
      ${p.default ? '<span class="badge-pill">default</span>' : ""}
      <div class="pdetail">${p.configured
        ? `avg ${h.avg_latency_ms ?? "–"} ms · ${h.total_ok || 0} ok / ${h.total_errors || 0} err
           · tokens ${h.tokens_total || 0}${h.quota_remaining != null ? " · quota " + h.quota_remaining : ""}`
        : escapeHtml(p.base_url)}</div>`;
    card.onclick = () => selectProvider(p.name);
    grid.appendChild(card);
  }
  if (!provSelected && s.providers.length) provSelected = (s.active || s.providers[0].name);
  selectProvider(provSelected, true);

  // routing form
  const r = s.routing || {};
  $("#rt-enabled").checked = !!r.enabled;
  $("#rt-failover").checked = !!r.auto_failover;
  $("#rt-free").checked = !!r.prefer_free_models;
  $("#rt-parallel").checked = !!r.parallel_enabled;
  $("#rt-attempts").value = r.max_failover_attempts ?? 5;
  $("#rt-models").value = r.max_models_per_provider ?? 0;
  $("#rt-budget").value = r.daily_token_budget ?? 0;
  $("#rt-chain").textContent = (r.fallback_order || []).length
    ? `Cascade: ${r.fallback_order.join(" → ")} — every model of a provider ` +
      `is tried before switching` +
      (r.max_models_per_provider
        ? ` (up to ${r.max_models_per_provider} models each)`
        : " (all models)")
    : "";

  // health table
  const rows = s.providers.map(p => {
    const h = p.health || {};
    return `<tr><td>${escapeHtml(p.label)}</td>
      <td class="${h.healthy ? "hok" : (p.configured ? "hbad" : "")}">${p.configured ? (h.healthy ? "healthy" : "unhealthy") : "not configured"}</td>
      <td>${h.avg_latency_ms ?? "–"} ms</td><td>${h.last_latency_ms ?? "–"} ms</td>
      <td>${h.total_ok || 0}/${h.total_calls || 0}</td>
      <td>${h.tokens_total || 0}</td>
      <td>${h.quota_remaining ?? "–"}</td></tr>`;
  }).join("");
  $("#prov-health").innerHTML =
    `<table><tr><th>Provider</th><th>Health</th><th>Avg latency</th><th>Last</th>
     <th>OK/calls</th><th>Tokens</th><th>Quota</th></tr>${rows}</table>
     <div class="muted" style="margin-top:6px">Daily usage:
      ${s.quota?.tokens_today ?? 0} / ${s.quota?.budget ?? "∞"} tokens
      (${s.quota?.day || ""})</div>`;

  const errs = (s.recent_errors || []).filter(e => e.error);
  $("#prov-errors").innerHTML = errs.length
    ? `<table><tr><th>Provider</th><th>Error</th><th>When</th></tr>` +
      errs.slice(0, 8).map(e => `<tr><td>${e.provider}</td>
        <td class="hbad">${escapeHtml(e.error)}</td>
        <td>${e.ts ? new Date(e.ts * 1000).toLocaleTimeString() : ""}</td></tr>`).join("") +
      `</table>`
    : "none";
}

function selectProvider(name, keepMsg) {
  provSelected = name;
  const p = (provState?.providers || []).find(x => x.name === name);
  if (!p) return;
  document.querySelectorAll("#prov-cards .pcard").forEach(c =>
    c.classList.remove("active"));
  const cards = [...document.querySelectorAll("#prov-cards .pcard")];
  const idx = (provState.providers || []).findIndex(x => x.name === name);
  if (cards[idx]) cards[idx].classList.add("active");
  $("#prov-edit-title").textContent = p.label + "  (" + p.name + ")";
  $("#prov-key").value = "";
  $("#prov-key").placeholder = p.key_hint
    ? `key set (${p.key_hint}) — paste to replace`
    : "paste API key…";
  $("#prov-model").value = p.model || "";
  $("#prov-base").value = p.base_url || "";
  const models = p.models || [];
  const dl = $("#prov-model-list");
  dl.innerHTML = models.map(m =>
    `<option value="${escapeHtml(m)}">`).join("");
  $("#prov-models-count").textContent =
    models.length ? `${models.length} model(s) known` : "";
  $("#prov-models-all").innerHTML = models.length
    ? `<div class="muted" style="margin-top:4px">All models ` +
      `(used by the cascade in this order after your configured one):</div>` +
      `<div style="max-height:130px;overflow:auto;line-height:2">` +
      models.map(m => `<span class="badge-pill" style="margin:2px">` +
        `${escapeHtml(m)}</span>`).join("") + `</div>`
    : `<div class="muted" style="margin-top:4px">No model list yet — ` +
      `click &#8635; Refresh model list.</div>`;
  if (!keepMsg) $("#prov-msg").textContent = "";
}

async function refreshModelList() {
  const name = provSelected || provState?.active;
  if (!name) return;
  $("#prov-models-count").textContent = "refreshing…";
  try {
    const d = await api("/api/providers/models/refresh",
      { method: "POST", body: { name } });
    if (!d.ok) throw new Error(d.error || "refresh failed");
    provState = await api("/api/providers");
    selectProvider(name, true);
    $("#prov-models-count").textContent =
      `${d.count} model(s) loaded — showing all`;
  } catch (e) {
    $("#prov-models-count").textContent = "✗ " + e.message;
  }
}

async function saveProviderCfg() {
  const body = { name: provSelected };
  if ($("#prov-key").value.trim()) body.api_key = $("#prov-key").value.trim();
  if ($("#prov-model").value.trim()) body.model = $("#prov-model").value.trim();
  if ($("#prov-base").value.trim()) body.base_url = $("#prov-base").value.trim();
  try {
    const d = await api("/api/providers/config", { method: "POST", body });
    $("#prov-msg").textContent = d.ok ? "✓ " + d.message : "✗ " + d.error;
    provState = await api("/api/providers");
    renderProviders();
    renderStatus(await api("/api/status"));
  } catch (e) { $("#prov-msg").textContent = "✗ " + e.message; }
}

async function testProviderCfg() {
  $("#prov-msg").textContent = "testing…";
  try {
    if ($("#prov-key").value.trim()) await saveProviderCfg();
    const d = await api("/api/providers/test", {
      method: "POST", body: { name: provSelected } });
    $("#prov-msg").textContent = (d.ok ? "✓ " : "✗ ") + d.message;
    provState = await api("/api/providers");
    renderProviders();
  } catch (e) { $("#prov-msg").textContent = "✗ " + e.message; }
}

async function setDefaultProvider() {
  const d = await api("/api/providers/config", {
    method: "POST", body: { name: provSelected, default: true } });
  $("#prov-msg").textContent = d.ok ? "✓ default → " + provSelected : d.error;
  provState = await api("/api/providers");
  renderProviders();
}

async function testModels() {
  const name = provSelected || provState?.active;
  if (!name) return;
  const msg = $("#prov-models-msg");
  const box = $("#prov-model-results");
  msg.textContent = "testing every model with a tiny real request…";
  box.innerHTML = "";
  try {
    const d = await api("/api/providers/models/test",
      { method: "POST", body: { name } });
    msg.textContent = d.message || (d.ok ? "✓ done" : "✗ failed");
    const byModel = {};
    for (const r of d.results || []) byModel[r.model] = r;
    const sorted = (d.ranked || []).map(m => byModel[m]).filter(Boolean);
    box.innerHTML = sorted.length
      ? `<table><tr><th>#</th><th>Model</th><th>Result</th><th>Latency</th>` +
        `<th>Detail</th></tr>` +
        sorted.map((r, i) => `<tr><td>${i + 1}</td>` +
          `<td>${escapeHtml(r.model)}</td>` +
          `<td class="${r.ok ? "hok" : "hbad"}">${r.ok ? "✓ ok" : "✗ fail"}</td>` +
          `<td>${r.latency_ms ?? "–"} ms</td>` +
          `<td>${escapeHtml(r.ok ? (r.reply || "") : (r.error || ""))}</td></tr>`).join("") +
        `</table>` +
        (d.truncated
          ? `<div class="muted">tested ${d.tested} of ${d.total} known ` +
            `models — best performers are tried first from now on</div>`
          : `<div class="muted">best performers are tried first from now on</div>`)
      : "";
    // refresh model datalists from the refreshed registry
    provState = await api("/api/providers");
    selectProvider(name, true);
  } catch (e) {
    msg.textContent = "✗ " + e.message;
  }
}

async function saveRouting() {
  const body = {
    enabled: $("#rt-enabled").checked,
    auto_failover: $("#rt-failover").checked,
    prefer_free_models: $("#rt-free").checked,
    parallel_enabled: $("#rt-parallel").checked,
    max_failover_attempts: parseInt($("#rt-attempts").value) || 5,
    max_models_per_provider: parseInt($("#rt-models").value) || 0,
    daily_token_budget: parseInt($("#rt-budget").value) || 0,
  };
  try {
    await api("/api/routing/config", { method: "POST", body });
    $("#rt-msg").textContent = "✓ routing saved";
    provState = await api("/api/providers");
    renderProviders();
  } catch (e) { $("#rt-msg").textContent = "✗ " + e.message; }
}

/* ========================== PC CONTROL PAGE ===================== */
async function openPc() {
  try {
    const st = await api("/api/pc/status");
    renderPc(st);
    $("#modal-pc").classList.remove("hidden");
    // refresh history periodically while open
    if (openPc._timer) clearInterval(openPc._timer);
    openPc._timer = setInterval(async () => {
      if ($("#modal-pc").classList.contains("hidden")) {
        clearInterval(openPc._timer); return;
      }
      try { renderPc(await api("/api/pc/status")); } catch (e) {}
    }, 4000);
  } catch (e) { alert("Could not load PC status: " + e.message); }
}

function renderPc(st) {
  const p = st.permissions || {};
  $("#pc-enabled").checked = !!st.enabled;
  $("#pc-approval").value = String(p.approval_level ?? 2);
  $("#pc-msg").textContent = st.emergency_stop
    ? "■ EMERGENCY STOP ACTIVE" : "";
  $("#pc-msg").style.color = st.emergency_stop ? "#f85149" : "";

  $("#pc-status-box").innerHTML = `
    <table>
      <tr><th>Platform</th><td>${escapeHtml(st.platform || "")}</td></tr>
      <tr><th>PC control</th><td class="${st.enabled ? "hok" : ""}">${st.enabled ? "enabled" : "disabled"}</td></tr>
      <tr><th>Emergency stop</th><td class="${st.emergency_stop ? "hbad" : "hok"}">${st.emergency_stop ? "ACTIVE" : "clear"}</td></tr>
      <tr><th>Approval level</th><td>Level ${p.approval_level ?? 2} (risky actions need confirmation)</td></tr>
      <tr><th>Actions recorded</th><td>${st.history_stats?.total ?? 0}
        (${st.history_stats?.failures ?? 0} failed)</td></tr>
    </table>`;

  const caps = st.capabilities || {};
  const capRows = [
    ["Mouse / keyboard", caps.mouse_keyboard],
    ["Screen capture", caps.screen_capture],
    ["OCR", caps.ocr],
    ["PowerShell", caps.powershell],
    ["Window mgmt", caps.window_management],
    ["Browser", caps.browser],
    ["Applications", caps.apps],
  ].map(([label, c]) => {
    const ok = c && (c.available ?? c.is_windows ?? c.powershell ?? false);
    const note = c ? (c.note || c.engine || c.backend ||
      (c.is_windows ? "windows" : "") || "") : "";
    return `<tr><th>${label}</th>
      <td class="${ok ? "hok" : ""}">${ok ? "✓ ready" : (c ? "✗ unavailable" : "?")}</td>
      <td class="muted">${escapeHtml(String(note).slice(0, 140))}</td></tr>`;
  }).join("");
  $("#pc-caps").innerHTML = `<table><tr><th>Capability</th><th>Status</th><th>Detail</th></table>`
    .replace("</table>", capRows + "</table>");

  const appr = st.approvals || [];
  $("#pc-appr-count").textContent = appr.length ? `(${appr.length})` : "";
  $("#pc-approvals").innerHTML = appr.length
    ? appr.map(a => `<div class="skill-card">
        <h4>${escapeHtml(a.action)} <span class="muted">step ${escapeHtml(a.step_id)}</span></h4>
        <div class="meta">${escapeHtml(a.detail)} · task ${escapeHtml(a.task_id)}</div>
        <div class="row">
          <button class="ghost" onclick="decideApproval('${a.id}', true)">Approve</button>
          <button class="ghost" onclick="decideApproval('${a.id}', false)">Deny</button>
        </div></div>`).join("")
    : "none";

  const hist = st.recent_actions || [];
  $("#pc-history").innerHTML = hist.length
    ? `<table><tr><th>When</th><th>Action</th><th>Verdict</th><th>OK</th><th>Result</th></tr>` +
      hist.map(h => `<tr><td>${escapeHtml(String(h.ts).slice(11, 19))}</td>
        <td>${escapeHtml(h.action)}</td>
        <td>${escapeHtml(h.verdict)}</td>
        <td class="${h.ok ? "hok" : "hbad"}">${h.ok ? "✓" : "✗"}</td>
        <td class="muted">${escapeHtml(String(h.result || "").slice(0, 80))}</td></tr>`).join("") +
      `</table>`
    : "no actions yet";
}

async function decideApproval(id, approve) {
  try {
    await api("/api/pc/approve", { method: "POST",
      body: { id, approve } });
    renderPc(await api("/api/pc/status"));
  } catch (e) { alert(e.message); }
}

async function savePcCfg() {
  try {
    await api("/api/pc/config", { method: "POST", body: {
      enabled: $("#pc-enabled").checked,
      require_approval_level: parseInt($("#pc-approval").value) || 2,
    }});
    $("#pc-msg").textContent = "✓ saved";
    renderPc(await api("/api/pc/status"));
  } catch (e) { $("#pc-msg").textContent = "✗ " + e.message; }
}

async function setEmergency(on) {
  try {
    await api("/api/pc/stop", { method: "POST",
      body: { action: on ? "set" : "clear" } });
    renderPc(await api("/api/pc/status"));
  } catch (e) { alert(e.message); }
}

/* ======================= PHONE / MOBILE ======================== */
function isSmall() {
  return window.matchMedia("(max-width: 760px)").matches;
}

// The sidebar is a drawer on phones: "collapsed" means closed there and
// "hidden" means collapsed on a desktop.
function setDrawer(open) {
  const side = $("#sidebar");
  const back = $("#side-back");
  if (!side) return;
  if (open) {
    side.classList.remove("collapsed");
    if (back) back.classList.remove("hidden");
  } else {
    side.classList.add("collapsed");
    if (back) back.classList.add("hidden");
  }
}

function closeDrawer() {
  if (isSmall()) setDrawer(false);
}

function fallbackCopy(text) {
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  try { document.execCommand("copy"); } catch (e) { /* ignore */ }
  document.body.removeChild(ta);
  return Promise.resolve();
}

function copyText(text) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    return navigator.clipboard.writeText(text).catch(() => fallbackCopy(text));
  }
  return fallbackCopy(text);
}

let installPrompt = null;
window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  installPrompt = e;
  const btn = $("#mobile-install");
  if (btn) btn.classList.remove("hidden");
});
window.addEventListener("appinstalled", () => {
  installPrompt = null;
  const btn = $("#mobile-install");
  if (btn) btn.classList.add("hidden");
});

async function refreshMobileDot() {
  try {
    const info = await api("/api/mobile");
    state.mobile = info;
    const dot = $("#mobile-dot");
    if (dot) dot.classList.toggle("off", !info.ready);
  } catch (e) { /* the dot just stays dim */ }
}

function registerServiceWorker() {
  if (!("serviceWorker" in navigator) || !window.isSecureContext) return;
  navigator.serviceWorker.register("/sw.js", { scope: "/" })
    .catch(() => { /* plain http on the LAN: no worker, UI still works */ });
}

async function openMobile() {
  $("#modal-mobile").classList.remove("hidden");
  const body = $("#mobile-body");
  body.textContent = "reading network…";
  try {
    renderMobile(await api("/api/mobile"));
  } catch (e) {
    body.innerHTML = `<p class="err-text">could not read the network: ` +
      `${escapeHtml(e.message)}</p>`;
  }
}

function renderMobile(info) {
  state.mobile = info;
  const body = $("#mobile-body");
  const urls = info.urls || [];
  const rows = urls.map((u) => `<div class="url-row"><code>${escapeHtml(u)}</code>` +
    `<button class="ghost" data-copy="${escapeHtml(u)}">Copy</button></div>`).join("");
  let head = "";
  if (info.ready) {
    head = `<div class="qr-box">
        <img src="${escapeHtml(String(info.qr))}?n=${Date.now()}"
             alt="QR code for ${escapeHtml(String(info.qr_target))}">
        <div class="qr-hint">Scan with your phone camera — it must be on the
          same Wi-Fi as this PC</div>
      </div>${rows}`;
  } else if (info.loopback_only) {
    head = `<p class="err-text">This server listens on localhost only, so a
      phone cannot reach it.</p>
      <p class="mobile-note">Stop UltronCLI and start it with
      <code>ultroncli chat --host 0.0.0.0</code>, then reload this panel.</p>`;
  } else {
    head = `<p class="mobile-note">No LAN address found — connect this PC to
      Wi-Fi or Ethernet, then reopen this panel.</p>`;
  }
  const installed = window.matchMedia("(display-mode: standalone)").matches;
  body.innerHTML = `
    <p class="mobile-note">UltronCLI runs <b>on this PC</b>; the phone is just
    the screen. Same chats, same skills, same PC control — and your API keys
    stay on this machine.</p>
    ${head}
    ${info.ready ? `<div class="install-tip">
      <b>Keep it one tap away</b>
      <ol>
        <li>Open the address above, or scan the code.</li>
        <li>Chrome / Edge: menu &rarr; <b>Install app</b> (or <b>Add to Home screen</b>).</li>
        <li>iPhone Safari: Share &rarr; <b>Add to Home Screen</b>.</li>
      </ol>
      <div class="row">
        <button id="mobile-install" class="${installPrompt && !installed ? "primary" : "hidden"}">Install app</button>
        <span class="muted">${installed ? "already installed on this device" : ""}</span>
      </div>
    </div>` : ""}
    <p class="mobile-note muted">Keep UltronCLI running on the PC while you use
    the phone. ${escapeHtml(String(info.hostname || ""))} · port
    ${escapeHtml(String(info.port || ""))}</p>`;

  const installBtn = $("#mobile-install");
  if (installBtn) {
    installBtn.onclick = async () => {
      if (!installPrompt) return;
      installPrompt.prompt();
      await installPrompt.userChoice.catch(() => null);
      installPrompt = null;
      installBtn.classList.add("hidden");
    };
  }
  body.querySelectorAll("[data-copy]").forEach((btn) => {
    btn.onclick = () => copyText(btn.dataset.copy).then(() => {
      btn.textContent = "copied!";
      setTimeout(() => (btn.textContent = "Copy"), 1200);
    });
  });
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
  // Providers page
  $("#btn-providers").onclick = openProviders;
  $("#prov-save").onclick = saveProviderCfg;
  $("#prov-test").onclick = testProviderCfg;
  $("#prov-test-models").onclick = testModels;
  $("#prov-refresh-models").onclick = refreshModelList;
  $("#prov-default").onclick = setDefaultProvider;
  $("#rt-save").onclick = saveRouting;
  // PC Control page
  $("#btn-pc").onclick = openPc;
  $("#pc-save").onclick = savePcCfg;
  $("#pc-emergency").onclick = () => setEmergency(true);
  $("#pc-clear").onclick = () => setEmergency(false);
  $("#btn-attach").onclick = () => $("#file-input").click();
  $("#file-input").onchange = (e) => { uploadFiles(e.target.files); e.target.value = ""; };
  $("#btn-collapse").onclick = () => setDrawer(false);
  $("#btn-open-side").onclick = () =>
    setDrawer($("#sidebar").classList.contains("collapsed"));
  $("#side-back").onclick = () => setDrawer(false);
  $("#btn-mobile").onclick = openMobile;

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

  // Esc closes whatever is on top - important on phones (no close button
  // reachable when a sheet covers the screen)
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    const open = [...document.querySelectorAll(".modal:not(.hidden)")].pop();
    if (open) { open.classList.add("hidden"); return; }
    if (isSmall()) setDrawer(false);
  });

  // a rotated / resized window must never leave the phone with a phantom
  // backdrop over the chat
  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (!isSmall()) {
        $("#side-back").classList.add("hidden");
      } else if ($("#sidebar").classList.contains("collapsed")) {
        $("#side-back").classList.add("hidden");
      }
    }, 120);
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
  if (isSmall()) setDrawer(false);
  registerServiceWorker();
  try { renderStatus(await api("/api/status")); } catch (e) {}
  refreshMobileDot();
  await loadChats();
  if (location.search.includes("new=1") || !state.chats.length) newChat();
  else openChat(state.chats[0].id);
  // deep link: /#phone opens the pairing panel (used by the docs / QR page)
  if (location.hash === "#phone") openMobile();
}

init();
