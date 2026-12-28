(() => {
  "use strict";
  const $ = (selector) => document.querySelector(selector);
  let ownerEmail = "";
  let conversations = [];
  let selectedTaskId = "";
  let activeModelDriver = "puter";
  let puterModel = "claude-opus-5-5";
  let puterConsentGranted = false;
  let clientHistory = [];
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
    clientHistory = [];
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
        const row = document.createElement("div");
        row.className = "conversation-row";
        const button = document.createElement("button");
        button.type = "button";
        button.className = "conversation-entry" + (task.conversation_id === selectedTaskId ? " selected" : "");
        button.textContent = task.title || "New chat";
        button.title = "Hold for 5 seconds to reveal delete";
        let holdTimer = 0;
        let longPressTriggered = false;
        const cancelHold = () => {
          if (holdTimer) window.clearTimeout(holdTimer);
          holdTimer = 0;
        };
        button.addEventListener("pointerdown", event => {
          if (event.pointerType === "mouse" && event.button !== 0) return;
          longPressTriggered = false;
          cancelHold();
          holdTimer = window.setTimeout(() => {
            holdTimer = 0;
            longPressTriggered = true;
            remove.hidden = false;
            row.classList.add("delete-revealed");
            remove.focus({ preventScroll: true });
          }, 5000);
        });
        button.addEventListener("pointerup", cancelHold);
        button.addEventListener("pointercancel", cancelHold);
        button.addEventListener("pointerleave", cancelHold);
        button.addEventListener("contextmenu", event => event.preventDefault());
        button.addEventListener("click", () => {
          if (longPressTriggered) {
            longPressTriggered = false;
            return;
          }
          openConversation(task.conversation_id);
        });
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "conversation-delete";
        remove.textContent = "×";
        remove.title = "Delete chat";
        remove.hidden = true;
        remove.setAttribute("aria-label", "Delete chat: " + (task.title || "New chat"));
        remove.addEventListener("click", event => {
          event.preventDefault();
          event.stopPropagation();
          deleteConversation(task.conversation_id, task.title || "New chat");
        });
        row.append(button, remove);
        list.append(row);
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

  async function deleteConversation(conversationId, title) {
    const confirmed = window.confirm(
      "Delete ‘" + title + "’? Its messages and chat-specific summary will be permanently deleted. Your saved cross-chat memory will remain."
    );
    if (!confirmed) return;
    try {
      await api("/v1/conversations/" + encodeURIComponent(conversationId), { method: "DELETE" });
      if (selectedTaskId === conversationId) {
        selectedTaskId = "";
        $("#chat-messages").replaceChildren(emptyState());
        $("#suggestion-chips").hidden = false;
      }
      await refreshHistory();
      toast("Chat deleted.");
    } catch {
      toast("This chat couldn’t be deleted. Please try again.");
    }
  }

  async function openConversation(conversationId) {
    selectedTaskId = conversationId;
    closeDrawer();
    $("#suggestion-chips").hidden = true;
    $("#chat-messages").replaceChildren();
    const pending = addMessage("assistant", "Opening your chat…", true);
    try {
      const data = await api("/v1/conversations/" + encodeURIComponent(conversationId));
      $("#chat-messages").replaceChildren();
      clientHistory = (data.messages || []).filter(item => item.role === "user" || item.role === "assistant").map(item => ({ role: item.role, content: item.content }));
      (data.messages || []).forEach(item => addMessage(item.role, item.content));
      renderHistory(conversations);
    } catch {
      pending.body.textContent = "I couldn’t open this chat. Please try again.";
      pending.article.classList.remove("message-pending");
    }
  }

  function extractPuterText(response) {
    const content = response && response.message ? response.message.content : null;
    if (typeof content === "string") return content;
    if (Array.isArray(content)) return content.map(part => part && typeof part.text === "string" ? part.text : "").filter(Boolean).join("\n");
    return "";
  }

  async function sendMessage(message) {
    const send = $("#chat-send");
    send.disabled = true;
    addMessage("user", message);
    const pending = addMessage("assistant", "Thinking…", true);
    $("#suggestion-chips").hidden = true;
    try {
      let answer = "";
      if (activeModelDriver === "puter") {
        if (!puterConsentGranted) {
          const accepted = window.confirm("AETHER uses Claude Opus 5.5 through Puter by default. Your message and recent Claude-session context will be sent to Puter. Your Puter account allowance is used; paid overage may be offered if you exceed it. Claude-session turns are kept only in this browser session and are not saved in AETHER encrypted chat history. Continue?");
          if (!accepted) {
            const denied = new Error("Puter sharing consent was declined");
            denied.consentDenied = true;
            throw denied;
          }
          puterConsentGranted = true;
        }
        clientHistory.push({ role: "user", content: message });
        try {
          if (!window.puter || !window.puter.ai || typeof window.puter.ai.chat !== "function") throw new Error("Puter.js did not load");
          const response = await window.puter.ai.chat([{ role: "system", content: "You are AETHER, a helpful personal assistant. Use the supplied conversation for continuity. Do not claim actions you did not perform." }, ...clientHistory.slice(-32)], { model: puterModel });
          answer = extractPuterText(response).trim();
          if (!answer) throw new Error("Puter returned an empty response");
          clientHistory.push({ role: "assistant", content: answer });
        } catch (puterError) {
          if (puterError.consentDenied) throw puterError;
          const fallback = await api("/v1/chat", { method: "POST", body: JSON.stringify({ message, conversation_id: selectedTaskId || null }) });
          selectedTaskId = fallback.conversation_id || selectedTaskId;
          answer = fallback.answer;
          clientHistory.push({ role: "assistant", content: answer });
          await refreshHistory();
          renderHistory(conversations);
          toast("Claude is unavailable for this turn. Cloudflare Workers AI answered using the server-side fallback.");
        }
      } else {
        const result = await api("/v1/chat", { method: "POST", body: JSON.stringify({ message, conversation_id: selectedTaskId || null }) });
        selectedTaskId = result.conversation_id || selectedTaskId;
        answer = result.answer;
        clientHistory.push({ role: "user", content: message }, { role: "assistant", content: answer });
        await refreshHistory();
        renderHistory(conversations);
      }
      pending.body.textContent = answer;
      pending.article.classList.remove("message-pending");
    } catch (error) {
      if (activeModelDriver === "puter" && clientHistory.length && clientHistory[clientHistory.length - 1].role === "user") clientHistory.pop();
      if (error.consentDenied) { pending.body.textContent = "No message was sent to Puter. Claude remains the default; select Cloudflare Workers AI if you prefer not to share chat content with Puter."; pending.article.classList.remove("message-pending"); send.disabled = false; return; }
      pending.body.textContent = error.status === 429 ? "We’ve reached today’s message limit. Please try again tomorrow." : activeModelDriver === "puter" ? "Puter could not answer. Check your Puter sign-in, account allowance and connection, then retry." : "AETHER couldn’t answer just now. Please try again shortly.";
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

  async function openMemorySettings() {
    const dialog = $("#memory-dialog");
    const content = $("#memory-content");
    content.textContent = "Loading your saved memory…";
    $("#memory-delete").disabled = true;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else { toast("Memory settings aren’t supported in this browser."); return; }
    try {
      const data = await api("/v1/memory");
      content.textContent = data.memory || "AETHER hasn’t saved any cross-chat details yet. As you use it, it can remember durable projects, preferences and goals.";
      $("#memory-delete").disabled = !data.memory;
    } catch {
      content.textContent = "Your saved memory couldn’t be loaded. Please try again.";
    }
  }

  async function clearPersonalMemory() {
    if (!window.confirm("Clear AETHER’s saved memory across chats? Your chat history will not be deleted.")) return;
    const button = $("#memory-delete");
    button.disabled = true;
    try {
      await api("/v1/memory", { method: "DELETE" });
      $("#memory-content").textContent = "Your cross-chat memory has been cleared. Your chat history is unchanged.";
      toast("Saved memory cleared.");
    } catch {
      toast("Memory couldn’t be cleared. Please try again.");
      button.disabled = false;
    }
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
  $("#memory-settings").addEventListener("click", openMemorySettings);
  $("#memory-close").addEventListener("click", () => $("#memory-dialog").close());
  $("#memory-done").addEventListener("click", () => $("#memory-dialog").close());
  $("#memory-delete").addEventListener("click", clearPersonalMemory);
  $("#memory-dialog").addEventListener("click", event => {
    if (event.target === $("#memory-dialog")) $("#memory-dialog").close();
  });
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
  $("#model-selector").addEventListener("change", event => {
    const choice = event.target.value;
    const previousDriver = activeModelDriver;
    if (choice === "cloudflare") {
      activeModelDriver = "cloudflare";
      if (previousDriver === "puter") { selectedTaskId = ""; clientHistory = []; }
      toast("Cloudflare Workers AI selected as the fallback engine. Chat history is saved in AETHER encrypted storage.");
      return;
    }
    activeModelDriver = "puter";
    puterModel = choice === "sonnet" ? "claude-sonnet-5-5" : "claude-opus-5-5";
    if (previousDriver !== "puter") { selectedTaskId = ""; clientHistory = []; }
    toast(choice === "sonnet" ? "Claude Sonnet 5.5 selected for faster interactive responses." : "Claude Opus 5.5 selected as the primary interactive engine.");
  });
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