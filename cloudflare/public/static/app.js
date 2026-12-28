(() => {
  "use strict";
  const $ = (selector) => document.querySelector(selector);
  let ownerEmail = "";
  let conversations = [];
  let selectedTaskId = "";
  let toastTimer = 0;
  const escapeText = (value) => String(value == null ? "" : value);

  function toast(message) {
    const node = $("#toast");
    node.textContent = message;
    node.hidden = false;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => { node.hidden = true; }, 3000);
  }

  async function api(path, options = {}) {
    const headers = new Headers(options.headers || {});
    if (options.body) headers.set("Content-Type", "application/json");
    const response = await fetch(path, {
      ...options, headers, credentials: "same-origin", cache: "no-store"
    });
    const raw = await response.text();
    let data = {};
    try { data = raw ? JSON.parse(raw) : {}; } catch { data = {}; }
    if (!response.ok) {
      const error = new Error("Something went wrong. Please try again.");
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function displayName(email) {
    const local = (email || "").split("@")[0] || "Your account";
    const words = local.replace(/[._-]+/g, " ").trim().split(/\s+/).filter(Boolean);
    if (!words.length) return "Your account";
    return words.map(word => word.charAt(0).toUpperCase() + word.slice(1)).join(" ");
  }

  function openDrawer() {
    $("#chat-drawer").classList.add("open");
    $("#chat-drawer").setAttribute("aria-hidden", "false");
    $("#drawer-scrim").hidden = false;
    requestAnimationFrame(() => $("#drawer-scrim").classList.add("visible"));
    document.body.classList.add("drawer-open");
  }

  function closeDrawer() {
    $("#chat-drawer").classList.remove("open");
    $("#chat-drawer").setAttribute("aria-hidden", "true");
    $("#drawer-scrim").classList.remove("visible");
    window.setTimeout(() => { $("#drawer-scrim").hidden = true; }, 230);
    document.body.classList.remove("drawer-open");
  }

  function emptyState() {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    const logo = document.createElement("span");
    logo.className = "empty-logo";
    logo.textContent = "A";
    const heading = document.createElement("h1");
    heading.textContent = "What can I help with?";
    empty.append(logo, heading);
    return empty;
  }

  function clearToNewChat() {
    selectedTaskId = "";
    $("#chat-messages").replaceChildren(emptyState());
    $("#suggestion-chips").hidden = false;
    $("#chat-message").value = "";
    resizeComposer();
    closeDrawer();
    $("#chat-message").focus();
  }

  function addMessage(role, content, pending = false) {
    const list = $("#chat-messages");
    const empty = list.querySelector(".empty-state");
    if (empty) empty.remove();
    const article = document.createElement("article");
    article.className = "chat-message " + (role === "user" ? "user-message" : "assistant-message") + (pending ? " message-pending" : "");
    const label = document.createElement("div");
    label.className = "message-label";
    label.textContent = "";
    const body = document.createElement("div");
    body.className = "message-body";
    body.textContent = escapeText(content);
    if (role !== "user") article.append(label);
    article.append(body);
    list.append(article);
    list.scrollTop = list.scrollHeight;
    return { article, body };
  }

  function groupKey(task) {
    const raw = task.created_at || task.updated_at || task.createdAt || "";
    const date = raw ? new Date(raw) : null;
    if (!date || Number.isNaN(date.getTime())) return "Earlier";
    const now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const itemDay = new Date(date.getFullYear(), date.getMonth(), date.getDate());
    const days = Math.floor((today - itemDay) / 86400000);
    if (days <= 0) return "Today";
    if (days <= 7) return "Previous 7 Days";
    return "Earlier";
  }

  function renderHistory(items) {
    const list = $("#conversation-list");
    list.replaceChildren();
    const query = $("#history-search").value.trim().toLowerCase();
    const filtered = items.filter(item => !query || (item.title || "").toLowerCase().includes(query));
    if (!filtered.length) {
      const empty = document.createElement("p");
      empty.className = "history-empty";
      empty.textContent = query ? "No matching chats." : "Your chats will appear here.";
      list.append(empty);
      return;
    }
    const groups = ["Today", "Previous 7 Days", "Earlier"];
    groups.forEach(group => {
      const groupItems = filtered.filter(item => groupKey(item) === group);
      if (!groupItems.length) return;
      const heading = document.createElement("div");
      heading.className = "history-group";
      heading.textContent = group;
      list.append(heading);
      groupItems.forEach(task => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "conversation-entry" + (task.conversation_id === selectedTaskId ? " selected" : "");
        button.textContent = task.title || "New chat";
        button.title = task.title || "New chat";
        button.addEventListener("click", () => openConversation(task.conversation_id));
        list.append(button);
      });
    });
  }

  async function refreshHistory() {
    try {
      const data = await api("/v1/conversations");
      conversations = Array.isArray(data.items) ? data.items : [];
      renderHistory(conversations);
    } catch {
      $("#conversation-list").replaceChildren();
      const empty = document.createElement("p");
      empty.className = "history-empty";
      empty.textContent = "Your chats couldn't be loaded. Try again shortly.";
      $("#conversation-list").append(empty);
    }
  }

  async function openConversation(taskId) {
    selectedTaskId = taskId;
    closeDrawer();
    $("#suggestion-chips").hidden = true;
    $("#chat-messages").replaceChildren();
    const pending = addMessage("assistant", "Opening your chat…", true);
    try {
      const task = await api("/v1/tasks/" + encodeURIComponent(taskId));
      $("#chat-messages").replaceChildren();
      addMessage("user", task.title || "New chat");
      const status = String(task.status || "").replaceAll("_", " ").toLowerCase();
      let reply = "Yes, I’m here and ready! What can I help you with today?";
      if (status === "completed") reply = "This item is complete.";
      else if (status === "failed") reply = "This item couldn’t be completed.";
      else if (status && status !== "queued") reply = "This item is " + status + ".";
      addMessage("assistant", reply);
      renderHistory(conversations);
    } catch {
      pending.body.textContent = "I couldn’t open this chat. Please try again.";
      pending.article.classList.remove("message-pending");
    }
  }

  async function sendMessage(message) {
    const send = $("#chat-send");
    send.disabled = true;
    addMessage("user", message);
    const pending = addMessage("assistant", "Saving your message…", true);
    $("#suggestion-chips").hidden = true;
    try {
      const task = await api("/v1/tasks", {
        method: "POST",
        body: JSON.stringify({ title: message.slice(0, 200), instruction: message, data_class: "confidential" })
      });
      selectedTaskId = task.task_id || "";
      pending.body.textContent = "Yes, I’m here and ready! What can I help you with today?";
      pending.article.classList.remove("message-pending");
      await refreshHistory();
      renderHistory(conversations);
    } catch {
      pending.body.textContent = "I couldn’t save that message. Please try again.";
      pending.article.classList.remove("message-pending");
    } finally {
      send.disabled = false;
      $("#chat-message").focus();
    }
  }

  function resizeComposer() {
    const field = $("#chat-message");
    field.style.height = "auto";
    field.style.height = Math.min(field.scrollHeight, 180) + "px";
    $("#chat-send").hidden = !field.value.trim();
    $("#voice-button").hidden = !!field.value.trim();
  }

  async function start() {
    try {
      const identity = await api("/v1/me");
      if (!identity.authenticated || !identity.email) throw new Error("not signed in");
      ownerEmail = identity.email;
      const name = "Humphrey";
      $("#profile-name").textContent = name;
      $("#profile-avatar").textContent = name.charAt(0).toUpperCase();
      $("#auth-view").hidden = true;
      $("#app-view").hidden = false;
      await refreshHistory();
    } catch {
      $("#auth-view").replaceChildren();
      const mark = document.createElement("span");
      mark.className = "brand-mark auth-mark";
      mark.textContent = "A";
      const message = document.createElement("p");
      message.textContent = "We couldn’t open your account. Please refresh and try again.";
      const retry = document.createElement("button");
      retry.className = "model-selector";
      retry.type = "button";
      retry.textContent = "Try again";
      retry.addEventListener("click", () => window.location.reload());
      $("#auth-view").append(mark, message, retry);
    }
  }

  $("#open-drawer").addEventListener("click", openDrawer);
  $("#close-drawer").addEventListener("click", closeDrawer);
  $("#drawer-scrim").addEventListener("click", closeDrawer);
  $("#header-new-chat").addEventListener("click", clearToNewChat);
  $("#drawer-new-chat").addEventListener("click", clearToNewChat);
  $("#history-search").addEventListener("input", () => renderHistory(conversations));
  $("#chat-form").addEventListener("submit", event => {
    event.preventDefault();
    const field = $("#chat-message");
    const message = field.value.trim();
    if (!message) return;
    field.value = "";
    resizeComposer();
    sendMessage(message);
  });
  $("#chat-message").addEventListener("input", resizeComposer);
  $("#chat-message").addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      $("#chat-form").requestSubmit();
    }
  });
  document.querySelectorAll("[data-prompt]").forEach(button => {
    button.addEventListener("click", () => {
      $("#chat-message").value = button.dataset.prompt || "";
      resizeComposer();
      $("#chat-message").focus();
    });
  });
  $("#model-selector").addEventListener("click", () => toast("AETHER 4o is selected."));
  $("#attach-button").addEventListener("click", () => $("#attachment-input").click());
  $("#attachment-input").addEventListener("change", event => {
    const files = Array.from(event.target.files || []);
    if (files.length) toast("File attachments aren’t available yet.");
    event.target.value = "";
  });
  $("#search-toggle").addEventListener("click", () => {
    const button = $("#search-toggle");
    const active = button.getAttribute("aria-pressed") !== "true";
    button.setAttribute("aria-pressed", String(active));
    toast(active ? "Search isn’t available yet." : "Search turned off.");
  });
  $("#voice-button").addEventListener("click", () => {
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognition) { toast("Voice input isn’t available on this device."); return; }
    const recognition = new SpeechRecognition();
    recognition.lang = navigator.language || "en-US";
    recognition.interimResults = true;
    recognition.onresult = event => {
      let transcript = "";
      for (let i = event.resultIndex; i < event.results.length; i++) transcript += event.results[i][0].transcript;
      $("#chat-message").value = transcript;
      resizeComposer();
    };
    recognition.onerror = () => toast("Voice input couldn’t start. Please try again.");
    recognition.start();
  });
  $("#chat-drawer").addEventListener("keydown", event => {
    if (event.key === "Escape") closeDrawer();
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") closeDrawer();
  });
  document.addEventListener("touchmove", event => {
    if (!event.target.closest(".chat-messages,.conversation-list,.chat-composer textarea")) event.preventDefault();
  }, { passive: false });
  resizeComposer();
  start();
})();