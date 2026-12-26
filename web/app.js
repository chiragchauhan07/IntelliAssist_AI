const fileInput = document.querySelector("#file-input");
const documentList = document.querySelector("#document-list");
const messages = document.querySelector("#messages");
const chatForm = document.querySelector("#chat-form");
const questionInput = document.querySelector("#question-input");
const sendButton = chatForm.querySelector("button[type=submit]");
const chatState = document.querySelector("#chat-state");
const appStatus = document.querySelector("#app-status");
const themeToggle = document.querySelector("#theme-toggle");

let documents = [];
let pendingUploads = [];
let sending = false;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function announce(message) {
  appStatus.textContent = message;
}

function setMobileView(view) {
  document.body.dataset.view = view;
  document.querySelectorAll("[data-view-button]").forEach((button) => {
    button.setAttribute("aria-selected", String(button.dataset.viewButton === view));
  });
}

document.querySelectorAll("[data-view-button]").forEach((button) => {
  button.addEventListener("click", () => setMobileView(button.dataset.viewButton));
});

function setTheme(theme) {
  document.body.dataset.theme = theme;
  const dark = theme === "dark";
  themeToggle.setAttribute("aria-pressed", String(dark));
  themeToggle.textContent = dark ? "Light theme" : "Dark theme";
  localStorage.setItem("intelliassist-theme", theme);
}

setTheme(localStorage.getItem("intelliassist-theme") || "light");
themeToggle.addEventListener("click", () => {
  setTheme(document.body.dataset.theme === "dark" ? "light" : "dark");
});

function updateChatState() {
  const ready = documents.length > 0;
  questionInput.disabled = !ready || sending;
  sendButton.disabled = !ready || sending;
  chatState.textContent = ready ? "Ask about your documents." : "Upload a document to begin.";
  if (!ready && messages.childElementCount === 0) showEmptyDesk();
  if (ready && messages.querySelector(".empty-state")) messages.replaceChildren();
}

function showEmptyDesk() {
  const empty = element("section", "empty-state");
  empty.append(
    element("h3", "", "Bring a document to the desk"),
    element("p", "", "Upload a PDF, TXT or DOCX file to ask questions and see where answers came from."),
  );
  messages.replaceChildren(empty);
}

function actionButton(label, action, id) {
  const button = element("button", "document-action", label);
  button.type = "button";
  button.addEventListener("click", action);
  button.dataset.documentId = String(id);
  return button;
}

function renderDocuments() {
  documentList.replaceChildren();
  const rows = [
    ...documents.map((file) => ({ ...file, displayStatus: "Ready" })),
    ...pendingUploads,
  ];
  if (rows.length === 0) {
    documentList.append(element("li", "document-empty", "No documents yet. Upload one to begin."));
  }
  for (const file of rows) {
    const item = element("li", "document-item");
    item.append(element("p", "document-name", file.filename));
    item.append(element("p", "document-meta", file.displayStatus || file.status));
    if (file.reason) item.append(element("p", "document-reason", file.reason));
    if (file.status === "ready" || file.displayStatus === "Ready") {
      const actions = element("div", "document-actions");
      actions.append(
        actionButton("Summarize", () => showInsight(file.id, "summary"), file.id),
        actionButton("Tone", () => showInsight(file.id, "sentiment"), file.id),
        actionButton("Remove", () => removeDocument(file), file.id),
      );
      item.append(actions);
    }
    documentList.append(item);
  }
  updateChatState();
}

async function requestJson(url, options = {}) {
  const response = await fetch(url, { credentials: "same-origin", ...options });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.error?.message || "The request failed. Please try again.");
  }
  return data;
}

async function loadDocuments() {
  const data = await requestJson("/api/documents");
  documents = data.documents;
  renderDocuments();
  setMobileView(documents.length ? "chat" : "documents");
}

function messageShell(role, label) {
  const article = element("article", `message message-${role}`);
  article.append(element("p", "message-role", label));
  const content = element("div", "message-content");
  article.append(content);
  messages.append(article);
  messages.scrollTop = messages.scrollHeight;
  return { article, content };
}

function appendInline(parent, text, sources) {
  const sourceMap = new Map(sources.map((source) => [source.label, source]));
  const inline = /\*\*(.+?)\*\*|\[S(\d+)\]/g;
  let start = 0;
  for (const match of text.matchAll(inline)) {
    parent.append(document.createTextNode(text.slice(start, match.index)));
    if (match[1] !== undefined) {
      parent.append(element("strong", "", match[1]));
    } else {
      const label = `[S${match[2]}]`;
      const source = sourceMap.get(label);
      if (source) {
        const citation = element("button", "citation", match[2]);
        citation.type = "button";
        citation.setAttribute("aria-label", `Source ${match[2]} from ${source.filename}`);
        citation.title = source.filename;
        parent.append(citation);
      } else {
        parent.append(document.createTextNode(label));
      }
    }
    start = match.index + match[0].length;
  }
  parent.append(document.createTextNode(text.slice(start)));
}

function renderFormattedText(container, text, sources = []) {
  container.replaceChildren();
  const blocks = text.trim().split(/\n\s*\n/).filter(Boolean);
  for (const block of blocks) {
    const lines = block.split("\n");
    const listLines = lines.every((line) => /^\s*(?:[-*]|\d+\.)\s+/.test(line));
    if (listLines) {
      const ordered = /^\s*\d+\./.test(lines[0]);
      const list = element(ordered ? "ol" : "ul");
      for (const line of lines) {
        const item = element("li");
        appendInline(item, line.replace(/^\s*(?:[-*]|\d+\.)\s+/, ""), sources);
        list.append(item);
      }
      container.append(list);
      continue;
    }
    const paragraph = element("p");
    lines.forEach((line, index) => {
      if (index) paragraph.append(document.createElement("br"));
      appendInline(paragraph, line, sources);
    });
    container.append(paragraph);
  }
  if (sources.length) {
    const sourceList = element("div", "source-list");
    sourceList.append(element("p", "", "Sources"));
    const list = element("ul");
    for (const source of sources) {
      const detail = source.page_number
        ? `${source.filename}, page ${source.page_number}`
        : source.filename;
      list.append(element("li", "", detail));
    }
    sourceList.append(list);
    container.append(sourceList);
  }
}

function renderHistoryMessage(message) {
  const label = message.role === "user" ? "You" : "IntelliAssist";
  const { content } = messageShell(message.role, label);
  if (message.role === "assistant") {
    renderFormattedText(content, message.content, message.sources || []);
  } else {
    content.textContent = message.content;
  }
}

async function loadHistory() {
  const data = await requestJson("/api/history");
  messages.replaceChildren();
  for (const message of data.messages) renderHistoryMessage(message);
  if (!data.messages.length && !documents.length) showEmptyDesk();
}

function uploadRequest(formData, onProcessing) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/documents");
    xhr.upload.addEventListener("load", onProcessing, { once: true });
    xhr.addEventListener("load", () => {
      let data = {};
      try {
        data = JSON.parse(xhr.responseText);
      } catch {
        reject(new Error("The upload response could not be read. Please try again."));
        return;
      }
      if (xhr.status < 200 || xhr.status >= 300) {
        reject(new Error(data.error?.message || "The upload failed. Please try again."));
        return;
      }
      resolve(data);
    });
    xhr.addEventListener("error", () => {
      reject(new Error("The upload lost its network connection. Please try again."));
    });
    xhr.send(formData);
  });
}

async function uploadFiles(files) {
  if (!files.length) return;
  const records = files.map((file) => ({
    filename: file.name,
    status: "uploading",
    displayStatus: "Uploading",
  }));
  pendingUploads = [...pendingUploads, ...records];
  renderDocuments();
  const formData = new FormData();
  files.forEach((file) => formData.append("files", file));
  try {
    const result = await uploadRequest(formData, () => {
      records.forEach((record) => {
        record.displayStatus = "Processing";
      });
      renderDocuments();
    });
    records.forEach((record, index) => {
      const outcome = result.documents[index];
      if (outcome.status === "ready") {
        documents.push(outcome);
      } else {
        record.status = "failed";
        record.displayStatus = "Failed";
        record.reason = outcome.reason;
      }
    });
    pendingUploads = pendingUploads.filter((record) => !records.includes(record) || record.status === "failed");
    renderDocuments();
    if (documents.length) setMobileView("chat");
  } catch (error) {
    records.forEach((record) => {
      record.status = "failed";
      record.displayStatus = "Failed";
      record.reason = error.message;
    });
    renderDocuments();
    announce(error.message);
  } finally {
    fileInput.value = "";
  }
}

fileInput.addEventListener("change", () => uploadFiles([...fileInput.files]));

async function removeDocument(file) {
  if (!window.confirm(`Remove ${file.filename} from your desk?`)) return;
  try {
    await requestJson(`/api/documents/${file.id}`, { method: "DELETE" });
    documents = documents.filter((document) => document.id !== file.id);
    renderDocuments();
    await loadHistory();
  } catch (error) {
    announce(error.message);
  }
}

async function showInsight(documentId, kind) {
  const file = documents.find((document) => document.id === documentId);
  if (!file) return;
  const label = kind === "summary" ? "Summary" : "Tone";
  const { content } = messageShell("assistant", `${label} · ${file.filename}`);
  content.textContent = kind === "summary" ? "Preparing a summary…" : "Checking tone…";
  try {
    const data = await requestJson(`/api/documents/${documentId}/${kind}`, {
      method: "POST",
      headers: kind === "summary" ? { "Content-Type": "application/json" } : {},
      body: kind === "summary" ? JSON.stringify({ kind: "short" }) : undefined,
    });
    const text = kind === "summary"
      ? data.summary
      : `Sentiment: ${data.sentiment}\nTone: ${data.tone}${data.notice ? `\n\n${data.notice}` : ""}`;
    renderFormattedText(content, text, [{ filename: data.filename }]);
    messages.scrollTop = messages.scrollHeight;
  } catch (error) {
    content.classList.add("message-error");
    content.textContent = `${error.message} Please try again.`;
  }
}

function parseSse(block) {
  let event = "message";
  const data = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
  }
  return { event, data: JSON.parse(data.join("\n")) };
}

async function askQuestion(question) {
  sending = true;
  updateChatState();
  messageShell("user", "You").content.textContent = question;
  const assistant = messageShell("assistant", "IntelliAssist");
  assistant.content.textContent = "Searching your documents…";
  let streamedText = "";
  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.error?.message || "The question could not be sent. Please try again.");
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finished = false;
    while (!finished) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
      let boundary = buffer.indexOf("\n\n");
      while (boundary !== -1) {
        const block = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const message = parseSse(block);
        if (message.event === "token") {
          streamedText += message.data.text || "";
          assistant.content.textContent = streamedText;
          messages.scrollTop = messages.scrollHeight;
        } else if (message.event === "final") {
          renderFormattedText(assistant.content, message.data.text, message.data.sources || []);
          finished = true;
        } else if (message.event === "error") {
          throw new Error(message.data.message || message.data.text || "The answer could not be completed. Please try again.");
        }
        boundary = buffer.indexOf("\n\n");
      }
      if (done) break;
    }
    if (!finished) throw new Error("The answer stream ended early. Please try again.");
  } catch (error) {
    assistant.content.classList.add("message-error");
    assistant.content.textContent = error.message.includes("try again")
      ? error.message
      : `${error.message} Check your connection and try again.`;
  } finally {
    sending = false;
    updateChatState();
    questionInput.focus();
  }
}

chatForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const question = questionInput.value.trim();
  if (!question || !documents.length || sending) return;
  questionInput.value = "";
  askQuestion(question);
});

async function startDesk() {
  try {
    await loadDocuments();
    await loadHistory();
    updateChatState();
  } catch (error) {
    showEmptyDesk();
    announce(`${error.message} Refresh the page to try again.`);
  }
}

startDesk();
