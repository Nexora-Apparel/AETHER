(() => {
  "use strict";
  const $ = (selector) => document.querySelector(selector);
  let ownerEmail = "";

  function toast(message) {
    const node = $("#toast");
    node.textContent = message;
    node.classList.remove("hidden");
    window.clearTimeout(toast.timer);
    toast.timer = window.setTimeout(() => node.classList.add("hidden"), 3200);
  }

  async function api(path, options = {}) {
    const headers = new Headers(options.headers || {});
    if (options.body && !(options.body instanceof FormData)) {
      headers.set("Content-Type", "application/json");
    }
    const response = await fetch(path, {
      ...options, headers, credentials: "same-origin", cache: "no-store",
    });
    const text = await response.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; }
    catch { data = { detail: "Invalid server response" }; }
    if (!response.ok) {
      const error = new Error(typeof data.detail === "string" ? data.detail : "Request failed (" + response.status + ")");
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function showWorkspace(email) {
    ownerEmail = email || "";
    $("#user-email").textContent = ownerEmail;
    $("#sidebar-owner").textContent = ownerEmail;
    $("#auth-view").classList.add("hidden");
    $("#app-view").classList.remove("hidden");
    $("#connection").textContent = "PRIVATE · CLOUDFLARE ACCESS";
    $("#logout").classList.add("hidden");
    $("#new-recovery").classList.add("hidden");
    document.querySelector('[data-tab="memory"]').classList.add("hidden");
    $("#memory-tab").classList.add("hidden");
    refreshTasks();
    loadChatHistory();
  }

  function showAccessError(message) {
    $("#auth-view").classList.remove("hidden");
    $("#app-view").classList.add("hidden");
    $("#auth-view").innerHTML = '<div class="intro"><p class="eyebrow">PRIVATE AETHER WORKSPACE</p><h1>Access verification required.</h1><p class="muted" role="alert"></p><button id="retry-access" class="primary" type="button">Retry connection</button></div>';
    $("#auth-view .muted").textContent = message;
    $("#retry-access").addEventListener("click", () => window.location.reload());
    $("#connection").textContent = "ACCESS CHECK";
  }

  function addText(parent, tag, className, value) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.textContent = value == null ? "" : String(value);
    parent.append(node);
    return node;
  }

  function addChatMessage(role, value, pending = false) {
    const list = $("#chat-messages");
    const empty = list.querySelector(".chat-empty");
    if (empty) empty.remove();
    const item = document.createElement("article");
    item.className = "chat-message " + (role === "user" ? "user-message" : "assistant-message") + (pending ? " message-pending" : "");
    addText(item, "div", "message-label", role === "user" ? "YOU" : "AETHER");
    const body = addText(item, "div", "message-body", value);
    list.append(item);
    list.scrollTop = list.scrollHeight;
    return { item, body };
  }

  async function refreshTasks() {
    const list = $("#task-list");
    list.replaceChildren();
    try {
      const data = await api("/v1/tasks?limit=50&offset=0");
      renderConversationList(data.items || []);
      if (!data.items.length) {
        addText(list, "p", "muted", "No tasks yet. Send a message to create the first one.");
        return;
      }
      data.items.forEach((task) => {
        const item = document.createElement("article");
        item.className = "list-item";
        const main = document.createElement("div");
        main.className = "list-main";
        addText(main, "div", "list-title", task.title);
        addText(main, "div", "list-meta", task.status + " · " + task.data_class + " · v" + task.version);
        addText(item, "span", "status", task.status.replaceAll("_", " "));
        const actions = document.createElement("div");
        actions.className = "item-actions";
        const open = document.createElement("button");
        open.type = "button";
        open.className = "secondary";
        open.textContent = "Open";
        open.addEventListener("click", () => openTask(task.task_id));
        actions.append(open);
        item.append(main, actions);
        list.append(item);
      });
      if (data.has_more) addText(list, "p", "muted small", "Showing the latest 50 tasks.");
    } catch (error) {
      addText(list, "p", "error", error.message);
    }
  }


  function renderConversationList(tasks) {
    const list = $("#conversation-list");
    if (!list) return;
    list.replaceChildren();
    if (!tasks.length) { addText(list, "p", "sidebar-empty", "Your conversations will appear here."); return; }
    tasks.slice(0,30).forEach((task) => {
      const button = document.createElement("button");
      button.type = "button"; button.className = "conversation-entry";
      button.textContent = task.title; button.title = task.title;
      button.addEventListener("click", () => {
        document.querySelectorAll(".conversation-entry").forEach((item) => item.classList.remove("selected"));
        button.classList.add("selected"); openConversation(task.task_id);
      });
      list.append(button);
    });
  }


  async function openConversation(taskId) {
    const list = $("#chat-messages");
    list.replaceChildren();
    addChatMessage("assistant", "Loading conversation…", true);
    try {
      const task = await api("/v1/tasks/" + encodeURIComponent(taskId));
      list.replaceChildren();
      addChatMessage("user", task.title);
      addChatMessage("assistant", "Task status: " + task.status.replaceAll("_", " ") + ".\n\nThis record is securely stored in your private workspace. The execution engine and AI inference are not enabled yet.");
      if (task.events && task.events.length) {
        const timeline = task.events.map((event) => event.to_status.replaceAll("_", " ") + " · " + new Date(event.occurred_at).toLocaleString()).join("\\n");
        addChatMessage("assistant", "Activity history\\n" + timeline);
      }
      $("#chat-tab").classList.remove("hidden");
      $("#tasks-tab").classList.add("hidden");
      $("#open-controls").textContent = "⚙ Control center";
    } catch (error) {
      list.replaceChildren(); addChatMessage("assistant", "Could not open conversation: " + error.message);
    }
  }

  async function loadChatHistory() {
    const list = $("#chat-messages");
    list.replaceChildren();
    try {
      const data = await api("/v1/tasks?limit=20&offset=0");
      renderConversationList(data.items || []);
      const tasks = (data.items || []).slice().reverse();
      if (!tasks.length) {
        const empty = document.createElement("div");
        empty.className = "chat-empty";
        addText(empty, "span", "chat-orb", "A");
        addText(empty, "h3", "", "Your private workspace is ready.");
        addText(empty, "p", "", "Send an instruction to save it as an encrypted task. Execution is not enabled yet.");
        list.append(empty);
        return;
      }
      tasks.forEach((task) => {
        addChatMessage("user", task.title);
        addChatMessage("assistant", "Task status: " + task.status.replaceAll("_", " ") + ". Task history is stored in your private D1 database.");
      });
    } catch (error) {
      addChatMessage("assistant", "Chat history could not be loaded: " + error.message);
    }
  }

  async function submitTask(title, instruction, dataClass, responseNode) {
    const task = await api("/v1/tasks", {
      method: "POST",
      body: JSON.stringify({
        title: title.slice(0, 200),
        instruction: instruction || null,
        data_class: dataClass || "confidential",
      }),
    });
    if (responseNode) {
      responseNode.textContent = instruction
        ? "Instruction encrypted and saved. Execution is not enabled yet; this task is safely queued."
        : "Task saved. Execution is not enabled yet.";
      responseNode.parentElement.classList.remove("message-pending");
    }
    await refreshTasks();
    return task;
  }

  $("#chat-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const message = String(form.get("message") || "").trim();
    if (!message) return;
    const button = $("#chat-send");
    button.disabled = true;
    addChatMessage("user", message);
    const pending = addChatMessage("assistant", "Saving encrypted task…", true);
    $("#chat-message").value = "";
    try {
      await submitTask(message, message, String(form.get("data_class")), pending.body);
    } catch (error) {
      pending.body.textContent = error.message;
      pending.item.classList.remove("message-pending");
    } finally {
      button.disabled = false;
      $("#chat-message").focus();
    }
  });

  $("#chat-message").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      $("#chat-form").requestSubmit();
    }
  });

  $("#task-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const button = event.currentTarget.querySelector('button[type="submit"]');
    button.disabled = true;
    try {
      await submitTask(
        String(form.get("title")).trim(),
        String(form.get("instruction") || "").trim(),
        String(form.get("data_class")),
      );
      event.currentTarget.reset();
      toast("Task saved.");
    } catch (error) {
      toast(error.message);
    } finally {
      button.disabled = false;
    }
  });

  async function openTask(taskId) {
    const panel = $("#task-detail");
    panel.classList.remove("hidden");
    panel.replaceChildren();
    addText(panel, "p", "eyebrow", "TASK DETAIL");
    try {
      const task = await api("/v1/tasks/" + encodeURIComponent(taskId));
      const heading = document.createElement("div");
      heading.className = "section-head";
      const details = document.createElement("div");
      addText(details, "p", "eyebrow", task.status.toUpperCase());
      addText(details, "h2", "", task.title);
      addText(details, "p", "list-meta", task.task_id + " · " + task.data_class + " · version " + task.version);
      heading.append(details);
      panel.append(heading);
      addText(panel, "h3", "", "Task history");
      addText(panel, "pre", "", (task.events || []).map((item) =>
        item.to_status + " · " + new Date(item.occurred_at).toLocaleString() +
        (item.reason ? " · " + item.reason : "")
      ).join("\n") || "No events");
      addText(panel, "p", "muted small", "The task is persisted. The execution engine and model runtime are not deployed yet.");
    } catch (error) {
      addText(panel, "p", "error", error.message);
    }
  }

  $("#refresh-tasks").addEventListener("click", refreshTasks);
  $("#new-chat").addEventListener("click", () => {
    document.querySelectorAll(".conversation-entry").forEach((item) => item.classList.remove("selected"));
    $("#chat-messages").replaceChildren();
    const empty = document.createElement("div"); empty.className = "chat-empty";
    addText(empty, "span", "chat-orb", "A"); addText(empty, "h3", "", "What can I help with?");
    addText(empty, "p", "", "Messages are saved as private encrypted tasks. Execution is not enabled yet.");
    $("#chat-messages").append(empty); $("#chat-message").focus();
  });
  $("#open-controls").addEventListener("click", () => {
    const showingTasks = !$("#tasks-tab").classList.contains("hidden");
    $("#tasks-tab").classList.toggle("hidden", !showingTasks);
    $("#chat-tab").classList.toggle("hidden", showingTasks);
    $("#open-controls").textContent = showingTasks ? "⚙ Control center" : "← Back to chat";
    if (showingTasks) $("#chat-message").focus(); else refreshTasks();
  });
  document.querySelectorAll("[data-tab]").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelectorAll("[data-tab]").forEach((item) => item.classList.toggle("active", item === button));
      $("#chat-tab").classList.toggle("hidden", button.dataset.tab !== "chat");
      $("#tasks-tab").classList.toggle("hidden", button.dataset.tab !== "tasks");
      if (button.dataset.tab === "tasks") refreshTasks();
    });
  });

  async function start() {
    try {
      const identity = await api("/v1/me");
      if (!identity.authenticated || !identity.email) throw new Error("Access identity was not verified.");
      showWorkspace(identity.email);
    } catch (error) {
      showAccessError(error.status === 401
        ? "Cloudflare Access did not provide a valid owner session. Reload this page to retry sign-in."
        : error.message);
    }
  }

  start();
})();
