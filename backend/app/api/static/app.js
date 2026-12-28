(() => {
  "use strict";
  const $ = (selector) => document.querySelector(selector);
  const tokenKey = "aether.access-token";
  let token = sessionStorage.getItem(tokenKey) || "";
  let currentUser = "";
  let activeTaskId = "";

  function toast(message) {
    const node = $("#toast");
    node.textContent = message;
    node.classList.remove("hidden");
    window.clearTimeout(toast.timer);
    toast.timer = window.setTimeout(() => node.classList.add("hidden"), 3200);
  }

  function setError(selector, message) {
    $(selector).textContent = message || "";
  }

  let refreshInFlight = null;

  async function refreshAccessToken(failedToken) {
    if (token !== failedToken) return token;
    if (refreshInFlight) return refreshInFlight;
    refreshInFlight = (async () => {
      const response = await fetch("/v1/auth/refresh", {
        method: "POST",
        headers: { Authorization: "Bearer " + failedToken },
        cache: "no-store",
      });
      if (!response.ok) {
        token = "";
        sessionStorage.removeItem(tokenKey);
        showAuth();
        throw new Error("Session expired. Sign in again.");
      }
      const data = await response.json();
      if (!data.access_token) throw new Error("Session refresh returned no access token.");
      token = data.access_token;
      sessionStorage.setItem(tokenKey, token);
      if (data.user && data.user.email) currentUser = data.user.email;
      return token;
    })();
    try {
      return await refreshInFlight;
    } finally {
      refreshInFlight = null;
    }
  }

  async function api(path, options = {}) {
    const send = async (authToken) => {
      const headers = new Headers(options.headers || {});
      if (authToken) headers.set("Authorization", "Bearer " + authToken);
      if (options.body && !(options.body instanceof FormData)) {
        headers.set("Content-Type", "application/json");
      }
      return fetch(path, { ...options, headers, cache: "no-store" });
    };
    let usedToken = token;
    let response = await send(usedToken);
    if (response.status === 401 && usedToken) {
      try {
        if (token === usedToken) await refreshAccessToken(usedToken);
        usedToken = token;
        if (!usedToken) throw new Error("Session expired. Sign in again.");
        response = await send(usedToken);
      } catch (error) {
        throw error;
      }
    }
    const text = await response.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = { detail: "Invalid server response" }; }
    if (!response.ok) {
      const detail = typeof data.detail === "string" ? data.detail : "Request failed (" + response.status + ")";
      const error = new Error(detail);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function showWorkspace(email) {
    currentUser = email || currentUser;
    $("#user-email").textContent = currentUser;
    $("#auth-view").classList.add("hidden");
    $("#app-view").classList.remove("hidden");
    $("#logout").classList.remove("hidden");
    $("#new-recovery").classList.remove("hidden");
    $("#connection").textContent = "AUTHENTICATED · LOCAL API";
    refreshTasks();
    refreshMemory();
    loadChatHistory();
  }

  function showAuth() {
    $("#auth-view").classList.remove("hidden");
    $("#app-view").classList.add("hidden");
    $("#logout").classList.add("hidden");
    $("#new-recovery").classList.add("hidden");
    $("#connection").textContent = "LOCAL CONTROL PANEL";
  }

  async function login(email, password) {
    const data = await api("/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    token = data.access_token;
    sessionStorage.setItem(tokenKey, token);
    showWorkspace(data.user && data.user.email ? data.user.email : email);
  }

  $("#login-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setError("#login-error", "");
    try {
      await login(String(form.get("email")).trim(), String(form.get("password")));
      event.currentTarget.reset();
      toast("Signed in.");
    } catch (error) {
      setError("#login-error", error.message);
    }
  });

  $("#recover-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setError("#recover-error", "");
    try {
      const email = String(form.get("email")).trim();
      const newPassword = String(form.get("new_password"));
      await api("/v1/auth/recover", {
        method: "POST",
        body: JSON.stringify({
          email,
          recovery_code: String(form.get("recovery_code")).trim(),
          new_password: newPassword,
        }),
      });
      event.currentTarget.reset();
      toast("Password reset. Sign-in sessions were revoked.");
      await login(email, newPassword);
    } catch (error) {
      setError("#recover-error", error.message);
    }
  });

  const recoveryDialog = $("#recovery-dialog");
  recoveryDialog.addEventListener("cancel", (event) => event.preventDefault());
  $("#copy-recovery").addEventListener("click", async () => {
    const codes = $("#recovery-codes").textContent;
    try {
      await navigator.clipboard.writeText(codes);
      toast("Recovery codes copied. Store them offline.");
    } catch {
      toast("Select and copy the recovery codes manually.");
    }
  });
  $("#close-recovery").addEventListener("click", () => recoveryDialog.close());

  $("#new-recovery").addEventListener("click", async () => {
    if (!window.confirm("Generate new recovery codes? All previously unused recovery codes will stop working.")) return;
    try {
      const data = await api("/v1/auth/recovery-codes", { method: "POST" });
      $("#recovery-codes").textContent = (data.recovery_codes || []).join("\n");
      recoveryDialog.showModal();
    } catch (error) {
      toast(error.message);
    }
  });

  $("#bootstrap-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setError("#bootstrap-error", "");
    try {
      const tokenValue = String(form.get("token"));
      const email = String(form.get("email")).trim();
      const password = String(form.get("password"));
      const bootstrapResponse = await fetch("/v1/auth/bootstrap", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Aether-Bootstrap-Token": tokenValue,
        },
        body: JSON.stringify({ email, password }),
        cache: "no-store",
      });
      const bootstrapData = await bootstrapResponse.json().catch(() => ({}));
      if (!bootstrapResponse.ok) {
        throw new Error(typeof bootstrapData.detail === "string" ? bootstrapData.detail : "Account setup failed");
      }
      $("#recovery-codes").textContent = (bootstrapData.recovery_codes || []).join("\n");
      recoveryDialog.showModal();
      await new Promise((resolve) => {
        recoveryDialog.addEventListener("close", resolve, { once: true });
      });
      event.currentTarget.reset();
      await login(email, password);
      toast("First account created.");
    } catch (error) {
      setError("#bootstrap-error", error.message);
    }
  });

  $("#logout").addEventListener("click", async () => {
    try { await api("/v1/auth/logout", { method: "POST" }); } catch { /* local sign-out still clears this tab */ }
    token = "";
    currentUser = "";
    activeTaskId = "";
    sessionStorage.removeItem(tokenKey);
    showAuth();
    toast("Signed out.");
  });

  document.querySelectorAll("[data-tab]").forEach((button) => {
    button.addEventListener("click", () => {
      document.querySelectorAll("[data-tab]").forEach((item) => item.classList.toggle("active", item === button));
      $("#chat-tab").classList.toggle("hidden", button.dataset.tab !== "chat");
      $("#tasks-tab").classList.toggle("hidden", button.dataset.tab !== "tasks");
      $("#memory-tab").classList.toggle("hidden", button.dataset.tab !== "memory");
      if (button.dataset.tab === "memory") refreshMemory();
      if (button.dataset.tab === "tasks") refreshTasks();
    });
  });

  function addText(parent, tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.textContent = text == null ? "" : String(text);
    parent.append(node);
    return node;
  }

  function actionButton(parent, label, action, className = "secondary") {
    const button = document.createElement("button");
    button.type = "button";
    button.className = className;
    button.textContent = label;
    button.addEventListener("click", action);
    parent.append(button);
    return button;
  }

  async function refreshTasks() {
    if (!token) return;
    const list = $("#task-list");
    list.replaceChildren();
    try {
      const data = await api("/v1/tasks?limit=50&offset=0");
      if (!data.items || !data.items.length) {
        addText(list, "p", "muted", "No tasks yet. Create one above.");
        return;
      }
      data.items.forEach((task) => {
        const item = document.createElement("article");
        item.className = "list-item";
        const main = document.createElement("div");
        main.className = "list-main";
        addText(main, "div", "list-title", task.title);
        addText(main, "div", "list-meta", task.status + " · " + task.data_class + " · v" + task.version);
        const status = addText(item, "span", "status", task.status.replaceAll("_", " "));
        const actions = document.createElement("div");
        actions.className = "item-actions";
        actionButton(actions, "Open", () => openTask(task.task_id));
        item.append(main, status, actions);
        list.append(item);
      });
      if (data.has_more) addText(list, "p", "muted small", "Showing the latest 50 tasks.");
    } catch (error) {
      addText(list, "p", "error", error.message);
    }
  }

  function addChatMessage(role, text, extraClass = "") {
    const list = $("#chat-messages");
    const empty = list.querySelector(".chat-empty");
    if (empty) empty.remove();
    const item = document.createElement("article");
    item.className = "chat-message " + (role === "user" ? "user-message" : "assistant-message") + (extraClass ? " " + extraClass : "");
    const label = addText(item, "div", "message-label", role === "user" ? "YOU" : "AETHER");
    const body = addText(item, "div", "message-body", text);
    list.append(item);
    list.scrollTop = list.scrollHeight;
    return { item, body };
  }

  async function loadChatHistory() {
    if (!token) return;
    const list = $("#chat-messages");
    list.replaceChildren();
    try {
      const data = await api("/v1/tasks?limit=20&offset=0");
      const tasks = (data.items || []).slice().reverse();
      if (!tasks.length) {
        const empty = document.createElement("div");
        empty.className = "chat-empty";
        addText(empty, "span", "chat-orb", "A");
        addText(empty, "h3", "", "Your workspace starts here.");
        addText(empty, "p", "", "Send a task or question. AETHER will track it and show the result when its configured worker finishes.");
        list.append(empty);
        return;
      }
      for (const task of tasks) {
        addChatMessage("user", task.title);
        if (task.status === "succeeded") {
          try {
            const result = await api("/v1/tasks/" + encodeURIComponent(task.task_id) + "/result");
            addChatMessage("assistant", result.content || result.result || "Task completed.");
          } catch {
            addChatMessage("assistant", "Task completed. Open Control to inspect its result.");
          }
        } else {
          addChatMessage("assistant", "Task status: " + task.status.replaceAll("_", " ") + ". Open Control for execution details.");
        }
      }
    } catch (error) {
      addChatMessage("assistant", "Chat history could not be loaded: " + error.message);
    }
  }

  async function followTask(taskId, responseNode) {
    const terminal = new Set(["succeeded", "failed", "cancelled", "waiting_for_approval", "waiting_for_resource", "paused"]);
    for (let attempt = 0; attempt < 90; attempt += 1) {
      await new Promise((resolve) => window.setTimeout(resolve, 2000));
      const task = await api("/v1/tasks/" + encodeURIComponent(taskId));
      if (task.status === "succeeded") {
        const result = await api("/v1/tasks/" + encodeURIComponent(taskId) + "/result");
        responseNode.textContent = result.content || result.result || "Task completed.";
        responseNode.parentElement.classList.remove("message-pending");
        await refreshTasks();
        return;
      }
      if (terminal.has(task.status)) {
        responseNode.textContent = task.status === "waiting_for_approval"
          ? "This task needs your approval. Open Control → Tasks to review the exact requested action."
          : "Task stopped with status: " + task.status.replaceAll("_", " ") + ". Open Control to inspect it.";
        responseNode.parentElement.classList.remove("message-pending");
        await refreshTasks();
        return;
      }
    }
    responseNode.textContent = "Still processing. The task remains saved; open Control and refresh its status.";
    responseNode.parentElement.classList.remove("message-pending");
    await refreshTasks();
  }

  $("#chat-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const message = String(form.get("message") || "").trim();
    if (!message || !token) return;
    const sendButton = $("#chat-send");
    sendButton.disabled = true;
    addChatMessage("user", message);
    const pending = addChatMessage("assistant", "Submitting your task…", "message-pending");
    $("#chat-message").value = "";
    try {
      const task = await api("/v1/tasks", {
        method: "POST",
        body: JSON.stringify({
          title: message.slice(0, 200),
          instruction: message,
          data_class: String(form.get("data_class") || "confidential"),
        }),
      });
      pending.body.textContent = "Task saved securely. Waiting for the configured worker…";
      await refreshTasks();
      await followTask(task.task_id, pending.body);
    } catch (error) {
      pending.body.textContent = error.message;
      pending.item.classList.remove("message-pending");
    } finally {
      sendButton.disabled = false;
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
    const button = event.currentTarget.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      await api("/v1/tasks", {
        method: "POST",
        body: JSON.stringify({
          title: String(form.get("title")).trim(),
          instruction: String(form.get("instruction") || "").trim() || null,
          data_class: String(form.get("data_class")),
        }),
      });
      event.currentTarget.reset();
      toast("Task queued.");
      await refreshTasks();
    } catch (error) {
      toast(error.message);
    } finally {
      button.disabled = false;
    }
  });

  $("#refresh-tasks").addEventListener("click", refreshTasks);

  async function openTask(taskId) {
    activeTaskId = taskId;
    const panel = $("#task-detail");
    panel.classList.remove("hidden");
    panel.replaceChildren();
    addText(panel, "p", "eyebrow", "TASK DETAIL");
    addText(panel, "p", "muted", "Loading task state…");
    try {
      const task = await api("/v1/tasks/" + encodeURIComponent(taskId));
      panel.replaceChildren();
      const head = document.createElement("div");
      head.className = "section-head";
      const heading = document.createElement("div");
      addText(heading, "p", "eyebrow", "TASK · " + task.status.toUpperCase());
      addText(heading, "h2", "", task.title);
      addText(heading, "p", "list-meta", task.task_id + " · " + task.data_class + " · version " + task.version);
      head.append(heading);
      const buttons = document.createElement("div");
      buttons.className = "item-actions";
      if (["paused", "waiting_for_resource"].includes(task.status)) {
        actionButton(buttons, "Resume", () => resumeTask(task), "primary");
      }
      if (!["succeeded", "failed", "cancelled"].includes(task.status)) {
        actionButton(buttons, "Cancel", () => cancelTask(task), "quiet");
      }
      actionButton(buttons, "Refresh", () => openTask(taskId));
      head.append(buttons);
      panel.append(head);

      const detail = document.createElement("div");
      detail.className = "detail-grid";
      const events = document.createElement("div");
      events.className = "detail-block";
      addText(events, "h3", "", "Task history");
      const eventLines = (task.events || []).map((item) =>
        item.to_status + " · " + new Date(item.occurred_at).toLocaleString() +
        (item.reason ? " · " + item.reason : "")
      );
      addText(events, "pre", "", eventLines.join("\n") || "No events");
      detail.append(events);

      const actionsBlock = document.createElement("div");
      actionsBlock.className = "detail-block";
      addText(actionsBlock, "h3", "", "Pending approvals");
      try {
        const approvals = await api("/v1/tasks/" + encodeURIComponent(taskId) + "/approvals");
        if (!approvals.items.length) addText(actionsBlock, "p", "muted small", "No approval requests.");
        approvals.items.filter((item) => item.status === "pending").forEach((item) => {
          addText(actionsBlock, "pre", "", item.tool_name + "\n" + JSON.stringify(item.arguments, null, 2));
          actionButton(actionsBlock, "Approve exact action", async () => {
            await api("/v1/tasks/" + encodeURIComponent(taskId) + "/approvals/" + encodeURIComponent(item.approval_id) + "/approve", {
              method: "POST", body: JSON.stringify({ expected_version: task.version }),
            });
            toast("Approval accepted. Task requeued.");
            openTask(taskId);
          }, "primary");
          actionButton(actionsBlock, "Reject and cancel", async () => {
            if (!window.confirm("Reject this action and cancel the task?")) return;
            await api("/v1/tasks/" + encodeURIComponent(taskId) + "/approvals/" + encodeURIComponent(item.approval_id) + "/reject", {
              method: "POST", body: JSON.stringify({ expected_version: task.version }),
            });
            toast("Action rejected.");
            openTask(taskId);
          }, "quiet");
        });
      } catch (error) {
        addText(actionsBlock, "p", "muted small", error.message);
      }
      detail.append(actionsBlock);

      const operationsBlock = document.createElement("div");
      operationsBlock.className = "detail-block";
      addText(operationsBlock, "h3", "", "External operation recovery");
      try {
        const operations = await api("/v1/tasks/" + encodeURIComponent(taskId) + "/operations");
        if (!operations.items.length) {
          addText(operationsBlock, "p", "muted small", "No external write operations.");
        }
        operations.items.filter((item) => ["started", "uncertain"].includes(item.status)).forEach((item) => {
          addText(
            operationsBlock,
            "pre",
            "",
            item.tool_name + " · " + item.status + "\n" + JSON.stringify(item.arguments, null, 2)
          );
          actionButton(operationsBlock, "Confirm succeeded", async () => {
            const verifiedResult = window.prompt(
              "Enter the result you independently verified with the external provider:"
            );
            if (verifiedResult === null || !verifiedResult.trim()) return;
            if (!window.confirm("Confirm that this external action definitely succeeded?")) return;
            try {
              await api(
                "/v1/tasks/" + encodeURIComponent(taskId) + "/operations/" +
                encodeURIComponent(item.idempotency_key) + "/reconcile-succeeded",
                {
                  method: "POST",
                  body: JSON.stringify({
                    confirmed: true,
                    expected_version: task.version,
                    result: verifiedResult,
                  }),
                }
              );
              toast("Operation marked succeeded. Resume the task when ready.");
              openTask(taskId);
            } catch (error) { toast(error.message); }
          }, "primary");
          actionButton(operationsBlock, "Confirm not executed", async () => {
            if (!window.confirm("Have you independently verified that this action did not execute?")) return;
            try {
              await api(
                "/v1/tasks/" + encodeURIComponent(taskId) + "/operations/" +
                encodeURIComponent(item.idempotency_key) + "/reconcile-not-executed",
                {
                  method: "POST",
                  body: JSON.stringify({
                    confirmed: true,
                    expected_version: task.version,
                  }),
                }
              );
              toast("Operation marked retryable. Resume the task when ready.");
              openTask(taskId);
            } catch (error) { toast(error.message); }
          }, "quiet");
        });
      } catch (error) {
        addText(operationsBlock, "p", "muted small", error.message);
      }
      detail.append(operationsBlock);

      if (task.status === "succeeded") {
        const result = await api("/v1/tasks/" + encodeURIComponent(taskId) + "/result");
        const resultBlock = document.createElement("div");
        resultBlock.className = "detail-block";
        addText(resultBlock, "h3", "", "Completed result");
        addText(resultBlock, "pre", "", result.content || result.result || JSON.stringify(result));
        detail.append(resultBlock);
      }
      panel.append(detail);
    } catch (error) {
      panel.replaceChildren();
      addText(panel, "p", "error", error.message);
    }
  }

  async function resumeTask(task) {
    try {
      await api("/v1/tasks/" + encodeURIComponent(task.task_id) + "/resume", {
        method: "POST", body: JSON.stringify({ expected_version: task.version }),
      });
      toast("Task requeued.");
      await refreshTasks();
      await openTask(task.task_id);
    } catch (error) { toast(error.message); }
  }

  async function cancelTask(task) {
    if (!window.confirm("Cancel this task?")) return;
    try {
      await api("/v1/tasks/" + encodeURIComponent(task.task_id) + "/cancel", {
        method: "POST", body: JSON.stringify({ expected_version: task.version }),
      });
      toast("Task cancelled.");
      await refreshTasks();
      await openTask(task.task_id);
    } catch (error) { toast(error.message); }
  }

  async function refreshMemory() {
    if (!token) return;
    const list = $("#memory-list");
    list.replaceChildren();
    try {
      const data = await api("/v1/memory?limit=50&offset=0");
      if (!data.items || !data.items.length) {
        addText(list, "p", "muted", "No saved memories.");
        return;
      }
      data.items.forEach((memory) => {
        const item = document.createElement("article");
        item.className = "list-item memory-card";
        const main = document.createElement("div");
        main.className = "list-main";
        addText(main, "div", "list-title", memory.title);
        addText(main, "div", "list-meta", memory.kind + " · " + memory.sensitivity + " · " + (memory.share_with_model ? "model sharing on" : "local only") + " · v" + memory.version);
        addText(main, "p", "memory-content", memory.content);
        const actions = document.createElement("div");
        actions.className = "item-actions";
        actionButton(actions, "Edit", () => editMemory(memory));
        actionButton(actions, "Delete", async () => {
          if (!window.confirm("Permanently delete this memory?")) return;
          try {
            await api("/v1/memory/" + encodeURIComponent(memory.memory_id) + "?expected_version=" + memory.version, { method: "DELETE" });
            toast("Memory deleted.");
            refreshMemory();
          } catch (error) { toast(error.message); }
        }, "quiet");
        item.append(main, actions);
        list.append(item);
      });
    } catch (error) {
      addText(list, "p", "error", error.message);
    }
  }

  function resetMemoryEditor() {
    const form = $("#memory-form");
    form.reset();
    form.elements.memory_id.value = "";
    form.elements.expected_version.value = "";
    form.elements.kind.disabled = false;
    $("#memory-submit").textContent = "Save encrypted memory";
    $("#memory-cancel").classList.add("hidden");
  }

  function editMemory(memory) {
    const form = $("#memory-form");
    form.elements.memory_id.value = memory.memory_id;
    form.elements.expected_version.value = String(memory.version);
    form.elements.title.value = memory.title;
    form.elements.content.value = memory.content;
    form.elements.kind.value = memory.kind;
    form.elements.kind.disabled = true;
    form.elements.sensitivity.value = memory.sensitivity;
    form.elements.source.value = memory.source;
    form.elements.provenance.value = memory.provenance;
    form.elements.share_with_model.checked = memory.share_with_model;
    const retention = form.elements.retention_days;
    retention.value = "";
    if (memory.retention_until) {
      const remaining = Math.max(1, Math.ceil(
        (new Date(memory.retention_until).getTime() - Date.now()) / 86400000
      ));
      const value = String(Math.min(3650, remaining));
      if (![...retention.options].some((option) => option.value === value)) {
        retention.add(new Option("Keep remaining retention (" + value + " days)", value));
      }
      retention.value = value;
    }
    $("#memory-submit").textContent = "Update memory";
    $("#memory-cancel").classList.remove("hidden");
    form.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  $("#memory-cancel").addEventListener("click", resetMemoryEditor);

  $("#memory-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const retention = String(form.get("retention_days") || "");
    const memoryId = String(form.get("memory_id") || "");
    const payload = {
      title: String(form.get("title")).trim(),
      content: String(form.get("content")),
      sensitivity: String(form.get("sensitivity")),
      source: String(form.get("source")).trim(),
      provenance: String(form.get("provenance")).trim(),
      share_with_model: form.get("share_with_model") === "on",
      retention_days: retention ? Number(retention) : null,
    };
    try {
      if (memoryId) {
        payload.expected_version = Number(form.get("expected_version"));
        await api("/v1/memory/" + encodeURIComponent(memoryId), {
          method: "PUT", body: JSON.stringify(payload),
        });
        toast("Memory updated.");
      } else {
        payload.kind = String(form.get("kind"));
        await api("/v1/memory", { method: "POST", body: JSON.stringify(payload) });
        toast("Encrypted memory saved.");
      }
      resetMemoryEditor();
      refreshMemory();
    } catch (error) { toast(error.message); }
  });

  $("#refresh-memory").addEventListener("click", refreshMemory);

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {
      // The control panel remains usable without offline shell caching.
    });
  }

  // In a private Codespaces mock environment, prefill the bootstrap token
  // without requiring the user to open a terminal or copy a secret manually.
  const bootstrapTokenField = $("#bootstrap-form input[name='token']");
  if (bootstrapTokenField && !bootstrapTokenField.value) {
    fetch("/__codespaces/bootstrap-token", { cache: "no-store" })
      .then((response) => response.ok ? response.json() : null)
      .then((data) => {
        if (data && typeof data.token === "string" && data.token.length >= 32) {
          bootstrapTokenField.value = data.token;
        }
      })
      .catch(() => {
        // Ordinary local setups continue to accept a manually supplied token.
      });
  }

  if (token) {
    api("/v1/tasks?limit=1&offset=0").then(() => showWorkspace("Signed-in account")).catch(() => {
      token = "";
      sessionStorage.removeItem(tokenKey);
      showAuth();
    });
  } else {
    showAuth();
  }
})();
