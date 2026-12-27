import { copyText, locationLabel, normalizeCitations, splitPassage } from "./passage.js";
import { api, avatar, picker, profile, updateProfile } from "./auth.js";
import { createLiveOrb, dots } from "./orbs.js";

const $ = (selector) => document.querySelector(selector);
const fileInput = $("#file-input"),
  messages = $("#messages"),
  question = $("#question");
const menu = $("#menu"),
  send = $("#send"),
  progress = $("#progress"),
  status = $("#status");
const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
const pending = new Set();
let current = {},
  chats = [],
  files = [],
  uploading = false,
  loaded = false,
  destroy,
  listening = false;
const paths = {
  plus: "M5 12h14M12 5v14",
  mic: "M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0ZM5 11v1a7 7 0 0 0 14 0v-1M12 19v3",
  send: "M12 20V4m-7 7 7-7 7 7",
  file: "M5 2h9l5 5v15H5ZM14 2v6h5",
  copy: "M9 9h12v12H9ZM15 6V3H3v12h3",
  moon: "M21 14A10 10 0 0 1 10 3a9.5 9.5 0 1 0 11 11Z",
  sun: "M7 12a5 5 0 1 0 10 0a5 5 0 1 0-10 0M12 1v2m0 18v2M1 12h2m18 0h2M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2",
  check: "M4 12l5 5L20 6",
};
function icon(path) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg"),
    line = document.createElementNS(ns, "path");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  for (const [key, value] of Object.entries({
    d: path,
    fill: "none",
    stroke: "currentColor",
    "stroke-width": 1.8,
    "stroke-linejoin": "round",
    "stroke-linecap": "round",
  }))
    line.setAttribute(key, value);
  svg.append(line);
  return svg;
}
for (const mark of ["M8 11h5M8 15h8M8 18h8", "", "M9 15h6M12 12v6"]) {
  const tile = element("span");
  tile.append(icon(paths.file + mark));
  $("#tiles").append(tile);
}
$("#plus").append(icon(paths.plus));
$("#card button").prepend(icon(paths.plus));
$("#plus").onclick = () => {
  const r = $("#plus").getBoundingClientRect();
  menu.style.left = r.left + "px";
  menu.style.bottom = innerHeight - r.top + 10 + "px";
};
menu.onclick = () => menu.hidePopover();

const sidebar = $("#sidebar"),
  phone = matchMedia("(max-width:800px)");
function layout() {
  sidebar.toggleAttribute("popover", phone.matches);
}
layout();
phone.onchange = layout;
$("#drawer").popoverTargetElement = sidebar;
$("#drawer").append(icon("M3 6h18M3 12h18M3 18h18"));
sidebar.ontoggle = () =>
  $("#drawer").setAttribute("aria-expanded", sidebar.matches(":popover-open"));
sidebar.onclick = (event) => {
  if (phone.matches && event.target.closest("a,button")) sidebar.hidePopover();
};
const navIcons = [
  paths.plus,
  "M4 5h7l2 2h8v12H4Z",
  "M4 7h4m4 0h8M4 17h9m4 0h3M8 5h4v4H8ZM13 15h4v4h-4Z",
];
document.querySelectorAll("nav a").forEach((a, i) => a.prepend(icon(navIcons[i])));
const settings = $("#settings"),
  profileForm = $("#profile-form"),
  notice = $("#profile-form output");
picker($("#settings fieldset"), profile().avatar_id);
function identity() {
  const { name, avatar_id } = profile();
  $("#identity span").textContent = name;
  profileForm.elements.display.value = name;
  for (const img of document.querySelectorAll(".person")) img.src = avatar(avatar_id);
}
identity();
profileForm.onsubmit = async (e) => {
  e.preventDefault();
  const name = profileForm.elements.display.value.trim();
  if (!name) {
    notice.textContent = "Enter your name.";
    return;
  }
  try {
    await updateProfile({ name, avatar_id: Number(profileForm.elements.avatar.value) });
    identity();
    notice.textContent = "Changes saved.";
  } catch {
    notice.textContent = "Could not save changes. Please try again.";
  }
};
const dialog = $("main dialog");
const keyForm = $("#key-form"),
  keyInput = $("#key-form input"),
  keyNotice = $("#key-form output"),
  keyEye = $("#key-eye"),
  keyTick = $("#key-tick"),
  keySave = $('#key-form [type="submit"]'),
  removeKey = $("#remove-key"),
  steps = $("#key-steps").content;
$("#key-form details").append(steps.cloneNode(true));

keyEye.append($("#eye svg").cloneNode(true));
keyTick.append(icon(paths.check));
let reveal;

function hideKey() {
  reveal?.abort();
  keyInput.type = "password";
  keyInput.value = "";
  keyEye.setAttribute("aria-label", "Show saved key");
}
document.addEventListener("visibilitychange", () => {
  if (document.hidden && keyInput.readOnly) hideKey();
});
window.addEventListener("pagehide", hideKey);

keyEye.onclick = async () => {
  if (keyInput.type === "text") return hideKey();
  reveal?.abort();
  reveal = new AbortController();
  const { signal } = reveal;
  keyNotice.textContent = "";
  try {
    const data = await requestJson("/api/gemini-key/reveal", { method: "POST", signal });
    if (signal.aborted) return;
    keyInput.value = data.key;
    keyInput.type = "text";
    keyEye.setAttribute("aria-label", "Hide saved key");
  } catch (error) {
    if (!signal.aborted) keyNotice.textContent = failure(error);
  }
};

function keyMode(saved) {
  hideKey();
  keyInput.readOnly = saved;
  keyInput.placeholder = saved ? "\u2022".repeat(16) : "Paste your Gemini API key";
  keyEye.hidden = !saved;
  keySave.textContent = saved ? "Replace key" : "Save key";
}

async function updateKey(method) {
  if (keyInput.disabled) return;
  keyNotice.textContent = "";
  for (const field of keyForm.elements) field.disabled = true;
  try {
    const options = { method, cache: "no-store" };
    if (method === "PUT") {
      options.headers = { "Content-Type": "application/json" };
      options.body = JSON.stringify({ key: keyInput.value.trim() });
    }
    hideKey();
    const data = await requestJson("/api/gemini-key", options);
    const active = method === "GET" ? data.configured : method === "PUT";
    removeKey.hidden = !active;
    keyMode(active);
    $("#key-status").textContent = active
      ? "Using your personal key."
      : "Using IntelliAssist's free key.";
    if (method === "PUT" && !settings.hidden) {
      keyEye.hidden = true;
      keyTick.hidden = false;
      setTimeout(() => {
        keyTick.hidden = true;
        keyEye.hidden = !keyInput.readOnly;
      }, 950);
    }
  } catch (error) {
    keyNotice.textContent = failure(error);
  } finally {
    for (const field of keyForm.elements) field.disabled = false;
  }
}
keyForm.onsubmit = (e) => {
  e.preventDefault();
  if (keyInput.readOnly) {
    keyMode(false);
    keyInput.focus();
    return;
  }
  updateKey("PUT");
};
removeKey.onclick = () => updateKey("DELETE");

function confirmDelete(title, path, done) {
  $("#confirm-title").textContent = title + "?";
  dialog.returnValue = "";
  dialog.onclose = async () => {
    if (dialog.returnValue !== "confirm") return;
    try {
      await requestJson("/api/" + path, { method: "DELETE" });
      done();
    } catch (e) {
      status.textContent = failure(e);
    }
  };
  dialog.showModal();
}
for (const button of settings.querySelectorAll("[data-clear]")) {
  button.onclick = () =>
    confirmDelete(button.dataset.clear === "workspace" ? "Delete all documents and chats" : button.textContent,
      button.dataset.clear, () => location.reload());
}

const chatPath = (id) => (id ? "#/chat/" + id : "#/chat");
function listChats() {
  const list = $("#chat-list");
  const active = new Set([...pending].map((chat) => chat.id));
  list.replaceChildren();
  for (const chat of chats) {
    const { id, source_id } = chat;
    const title = files.find((file) => file.id === source_id)?.filename ?? chat.title;
    const row = element("div"),
      link = element("a", "", title),
      remove = element("button");
    link.href = chatPath(id);
    link.title = chat.question || chat.title;
    if (id === current.id) link.setAttribute("aria-current", "page");
    remove.setAttribute("aria-label", "Delete " + title);
    remove.append(icon("M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7M14 10v7"));
    remove.disabled = active.has(id);
    remove.onclick = () =>
      confirmDelete('Delete "' + title + '"', "conversations/" + id, () => {
        chats = chats.filter((chat) => chat.id !== id);
        if (current.id === id) {
          history.replaceState(null, "", "#/chat");
          openChat();
        } else listChats();
      });
    row.append(link, remove);
    list.append(row);
  }
}

function skeleton(container) {
  const shape = $("#account .skeleton").cloneNode(true);
  shape.hidden = false;
  container.replaceChildren(shape);
  return shape;
}

async function openChat(id) {
  closeEvidence(false);
  if (!current.loading) current.nodes = [...messages.children];
  const view = chats.find((chat) => chat.id === id) || { id };
  current = view;
  messages.replaceChildren(...(view.nodes || []));
  question.value = "";
  status.textContent = "";
  view.loading = !!id && !view.nodes;
  listChats();
  render();
  if (!view.loading) return bottom();
  const loading = skeleton(messages);
  try {
    const data = await requestJson("/api/conversations/" + id + "/messages");
    if (!loading.isConnected) return;
    loading.remove();
    for (const m of data.messages) {
      if (m.role === "user") user(m.content);
      else answer(() => ({ text: m.content, sources: m.sources }));
    }
    view.loading = false;
    render();
    bottom();
  } catch (e) {
    if (!loading.isConnected) return;
    loading.remove();
    if (e.status === 404) {
      chats = chats.filter((chat) => chat.id !== id);
      history.replaceState(null, "", "#/chat");
      return openChat();
    }
    status.textContent = failure(e);
  }
}

function theme(value) {
  document.body.dataset.theme = value;
  localStorage.setItem("intelliassist-theme", value);
  $("#theme").replaceChildren(icon(value === "dark" ? paths.sun : paths.moon));
  for (const canvas of messages.querySelectorAll("canvas[data-rest]"))
    dots(canvas, canvas.dataset.rest);
  restartOrb();
}
function restartOrb() {
  destroy?.();
  destroy = null;
  render();
}
$("#theme").onclick = () => theme(document.body.dataset.theme === "dark" ? "light" : "dark");
function render() {
  const manage = location.hash === "#/documents";
  const chat = !manage && location.hash !== "#/settings";
  settings.hidden = chat || manage;
  progress.hidden = !manage;
  const intro = chat && !current.loading && !messages.childElementCount;
  $("#documents").hidden = !manage && !(intro && loaded && !files.length);
  $("#documents").classList.toggle("workspace", manage);
  $("#intro").hidden = !intro;
  $("#ready").hidden = uploading || !files.length;
  $("#upload").hidden = !loaded || uploading;
  $("#card h2").textContent = manage ? "Drop files here" : "No documents yet";
  $("#library").hidden = !manage || (loaded && !files.length);
  $("footer").hidden = !chat;
  messages.hidden = !chat;
  for (const a of document.querySelectorAll("nav a")) {
    if (a.hash === location.hash) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  if (intro && !$("#orb").childElementCount) destroy = createLiveOrb($("#orb"), restartOrb);
  if (!intro) {
    destroy?.();
    destroy = null;
  }
  question.disabled = !loaded || current.loading || pending.has(current) || uploading;
  fileInput.disabled = !!pending.size || uploading || !loaded || current.loading;
  for (const button of document.querySelectorAll(".picker,.row button,[data-clear]")) {
    button.disabled = fileInput.disabled;
  }
  updateSend();
}
function navigate() {
  hideKey();
  if (location.hash === "#/settings") updateKey("GET");
  closeEvidence(false);
  if (location.hash === "#/documents" || location.hash === "#/settings") {
    render();
    $("main").scrollTop = 0;
    return;
  }
  const id = chats.find((chat) => chatPath(chat.id) === location.hash)?.id;
  if (!id) history.replaceState(null, "", "#/chat");
  if (id && current.id === id && !current.loading) {
    render();
    bottom();
  } else openChat(id);
}
$("#new-chat").onclick = () => {
  if (location.hash === "#/chat") openChat();
};

function updateSend() {
  const typing = !!question.value.trim();
  send.hidden = !Speech && !typing;
  send.disabled = question.disabled || listening;
  send.setAttribute("aria-label", typing ? "Send question" : "Dictate question");
  send.replaceChildren(icon(typing ? paths.send : paths.mic));
}
question.oninput = updateSend;
function dictate() {
  const recognition = new Speech();
  recognition.onresult = (e) => {
    question.value = e.results[0][0].transcript;
    updateSend();
  };
  recognition.onerror = (e) =>
    (status.textContent = e.error.includes("allowed")
      ? "Microphone access was denied. Allow it in browser settings or type your question."
      : "Dictation failed. Try again or type your question.");
  recognition.onend = () => {
    listening = false;
    question.placeholder = "Ask about your documents";
    updateSend();
    question.focus();
  };
  recognition.start();
  listening = true;
  question.placeholder = "Listening...";
  updateSend();
}
function chain(parent, title) {
  const box = element("details"),
    heading = element("summary", "", title);
  box.open = true;
  box.append(heading);
  parent.append(box);
  const steps = new Map();
  return {
    box,
    update(data) {
      let current = steps.get(data.step);
      if (!current) {
        current = element("details");
        steps.set(data.step, current);
        box.append(current);
      }
      current.className = data.state;
      const summary = element("summary");
      summary.append(element("span", "", data.label));
      const info = Object.entries(data.details).map(
        ([k, v]) => k.replaceAll("_", " ") + " / " + (typeof v === "number" ? +v.toFixed(4) : v),
      );
      if (data.duration_ms != null && data.state !== "active") info.push(data.duration_ms + " ms");
      current.replaceChildren(summary, element("div", "", info.join(" / ")));
      if (data.state === "error") current.open = true;
      if (data.step === "ready") box.open = false;
    },
  };
}
async function stream(url, body, onEvent) {
  const response = await api(url, {
    method: "POST",
    body,
    headers: typeof body === "string" ? { "Content-Type": "application/json" } : {},
  });
  if (!response.ok) throw Error((await response.json()).error.message);
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) throw Error("Connection interrupted. Refresh and try again.");
    const blocks = (buffer + value).split("\n\n");
    buffer = blocks.pop();
    for (const block of blocks) {
      const { event, data } = parseSse(block);
      if (event === "final") return data;
      if (event === "error")
        throw Object.assign(Error(data.message || data.text), { code: data.code });
      onEvent(event, data);
    }
  }
}
const failure = (e) =>
  e instanceof TypeError ? "Connection failed. Refresh and try again." : e.message;
async function upload(batch) {
  if (!batch.length || fileInput.disabled) return;
  location.hash = "/documents";
  uploading = true;
  status.textContent = "";
  progress.replaceChildren();
  render();
  const chains = [],
    body = new FormData();
  for (const file of batch) body.append("files", file);
  try {
    const result = await stream("/api/documents", body, (_, data) => {
      chains[data.index] ??= chain(progress, data.filename);
      chains[data.index].update(data);
    });
    for (const [i, file] of result.documents.entries()) {
      if (file.status === "ready") {
        files.push(file);
        file.trace = chains[i].box;
      }
    }
  } catch (e) {
    status.textContent = failure(e);
  } finally {
    uploading = false;
    fileInput.value = "";
    listFiles();
    render();
  }
}
fileInput.onchange = () => upload(fileInput.files);
document.querySelectorAll(".picker").forEach(
  (b) =>
    (b.onclick = () => {
      location.hash = "/documents";
      fileInput.click();
    }),
);
const card = $("#card");
document.ondragover = (e) => {
  e.preventDefault();
  card.classList.add("over");
};
document.ondragleave = () => card.classList.remove("over");
document.ondrop = (e) => {
  e.preventDefault();
  document.ondragleave();
  upload(e.dataTransfer.files);
};
function listFiles() {
  const list = $("#files");
  list.replaceChildren();
  $("#file-count").textContent = files.length + " of 5";
  for (const file of files) {
    const entry = element("div", "file-entry"),
      row = element("div", "row"),
      name = element("div", "file-name", file.filename),
      actions = element("div", "actions");
    name.append(element("small", "", "Ready"));
    row.append(icon(paths.file), name, actions);
    for (const action of ["Summarize", "Tone", "Remove"]) {
      const b = element("button", "", action);
      b.onclick = () => act(file, action);
      actions.append(b);
    }
    entry.append(row);
    if (file.trace) {
      file.trace.querySelector("summary").textContent = "Processing details";
      entry.append(file.trace);
    }
    list.append(entry);
  }
}
async function act(file, action) {
  const url = "/api/documents/" + file.id;
  status.textContent = "";
  if (action === "Remove") {
    if (!confirm("Remove " + file.filename + "?")) return;
    try {
      await requestJson(url, { method: "DELETE" });
      files = files.filter((f) => f !== file);
      for (const chat of chats) {
        if (chat !== current && !pending.has(chat)) delete chat.nodes;
      }
      for (const source of messages.querySelectorAll("[data-source]")) {
        if (source.dataset.source === String(file.id)) source.textContent += " (removed)";
      }
      if (!files.length) {
        progress.replaceChildren();
        location.hash = "/chat";
      }
      listFiles();
      listChats();
      render();
    } catch (e) {
      status.textContent = failure(e);
    }
    return;
  }
  history.pushState(null, "", chatPath(current.id));
  const summary = action === "Summarize";
  const text = summary ? "Summarize " + file.filename : "What is the tone of " + file.filename + "?";
  user(text);
  const query = current.id ? "?conversation_id=" + current.id : "";
  await answer(async () => {
    const data = await requestJson(url + (summary ? "/summary" : "/sentiment") + query, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: summary ? "{}" : undefined,
    });
    return {
      conversation_id: data.conversation_id,
      text: summary ? data.summary : data.text,
      sources: [{ document_id: file.id, filename: file.filename }],
    };
  }, text);
}
function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

async function requestJson(url, options = {}) {
  const response = await api(url, { credentials: "same-origin", ...options });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw Object.assign(new Error(data.error?.message || "The request failed. Please try again."), {
      status: response.status,
      code: data.error?.code,
    });
  }
  return data;
}

const reader = $("#evidence"), pages = $("#pages");
let trigger, reading;

function closeEvidence(restore = true) {
  reading?.abort();
  reader.close();
  pages.replaceChildren();
  if (restore) trigger?.focus();
  trigger = null;
}
$("#close-evidence").onclick = () => closeEvidence();
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && reader.open && !dialog.open) {
    event.preventDefault();
    closeEvidence();
  }
});

async function showEvidence(source, button) {
  closeEvidence(false);
  const id = source.document_id ?? source.id;
  const deleted = "This document was deleted. Upload it again to ask about it.";
  if (source.available === false || !files.some(file => file.id === id)) {
    status.textContent = deleted;
    return;
  }
  status.textContent = "";
  trigger = button;
  reading = new AbortController();
  const { signal } = reading;
  $("#filename").textContent = source.filename;
  skeleton(pages);
  if (phone.matches) reader.showModal();
  else reader.show();
  try {
    const doc = await requestJson("/api/documents/" + id + "/content", { signal });
    if (signal.aborted || !reader.open) return;
    pages.replaceChildren();
    let mark;
    for (const page of doc.pages) {
      if (page.page_number) {
        pages.append(element("h3", "", locationLabel(doc.filename) + " " + page.page_number));
      }
      const block = element("div");
      pages.append(block);
      if (page.page_number !== source.page_number || source.start_offset == null) {
        block.textContent = page.text;
        continue;
      }
      const [before, passage, after] = splitPassage(page.text, source);
      mark = element("mark", "", passage);
      block.append(before, mark, after);
    }
    if (mark) mark.scrollIntoView({ block: mark.offsetHeight > pages.clientHeight ? "start" : "center" });
    else if (source.start_offset != null) throw Error("The cited page is unavailable.");
    else pages.scrollTop = 0;
  } catch (error) {
    if (signal.aborted || !reader.open) return;
    closeEvidence();
    status.textContent = error.status === 404 ? deleted : failure(error);
  }
}

function appendInline(parent, text, sources) {
  const sourceMap = new Map(sources.map((source) => [source.label, source]));
  const inline = /\*\*(.+?)\*\*|\[S(\d+)\]/g;
  let start = 0;
  for (const match of text.matchAll(inline)) {
    parent.append(document.createTextNode(text.slice(start, match.index)));
    if (match[1] !== undefined) {
      const strong = element("strong");
      appendInline(strong, match[1], sources);
      parent.append(strong);
    } else {
      const label = `[S${match[2]}]`;
      const source = sourceMap.get(label);
      if (source) {
        const citation = element("button", "citation", match[2]);
        citation.type = "button";
        citation.setAttribute("aria-label", `Source ${match[2]} from ${source.filename}`);
        citation.title = source.filename;
        citation.onclick = () => showEvidence(source, citation);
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
  const blocks = text
    .trim()
    .split(/\n\s*\n/)
    .filter(Boolean);
  for (const block of blocks) {
    let group;
    for (const line of block.split("\n")) {
      const bullet = line.match(/^\s*(?:[-*]|(\d+)\.)\s+/);
      const tag = bullet ? (bullet[1] ? "ol" : "ul") : "p";
      if (group?.localName !== tag) {
        group = element(tag);
        container.append(group);
      } else if (!bullet) group.append(element("br"));
      const node = bullet ? element("li") : group;
      if (bullet) group.append(node);
      appendInline(node, line.slice(bullet?.[0].length || 0), sources);
    }
  }
  if (sources.length) {
    const sourceList = element("div", "source-list");
    sourceList.append(element("p", "", "Sources"));
    const list = element("ol");
    for (const source of sources) {
      const detail = source.page_number
        ? `${source.filename}, ${locationLabel(source.filename).toLowerCase()} ${source.page_number}`
        : source.filename;
      const item = element("li");
      const button = element("button", "", detail + (source.available === false ? " (removed)" : ""));
      button.onclick = () => showEvidence(source, button);
      item.append(button);
      button.dataset.source = source.document_id ?? source.id;
      list.append(item);
    }
    sourceList.append(list);
    container.append(sourceList);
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

function user(text) {
  const row = element("article", "user"),
    picture = element("img", "person");
  picture.alt = "";
  picture.src = avatar(profile().avatar_id);
  row.append(picture, element("div", "content", text));
  messages.append(row);
}
function bottom() {
  $("main").scrollTop = $("main").scrollHeight;
}
async function answer(work, prompt) {
  const view = current;
  const article = element("article"),
    head = element("div", "head"),
    canvas = element("canvas");
  const label = element("span", "shine"),
    content = element("div", "content");
  head.append(canvas, label);
  article.append(head);
  messages.append(article);
  const trace = chain(article, "Processing steps");
  trace.box.open = false;
  trace.box.hidden = true;
  article.append(content);
  let stop;
  function state(name) {
    stop?.();
    stop = dots(canvas, name);
    label.textContent = stop ? name[0].toUpperCase() + name.slice(1) : "";
    if (!stop) canvas.dataset.rest = name;
    else delete canvas.dataset.rest;
  }
  let buffer = "", frame;
  function following() {
    const main = $("main");
    return current === view && !messages.hidden &&
      main.scrollHeight - main.scrollTop - main.clientHeight < 80;
  }
  function flush() {
    frame = null;
    const follow = following();
    content.append(document.createTextNode(buffer));
    buffer = "";
    if (follow) bottom();
  }
  function receive(event, data) {
    if (event === "step") {
      trace.box.hidden = false;
      trace.update(data);
      if (data.state === "active") {
        state(
          {
            keyword: "searching",
            semantic: "searching",
            fusion: "reading",
            relevance: "reading",
            overview: "reading",
            generation: "writing",
            citations: "reading",
          }[data.step] || "thinking",
        );
      }
    } else if (event === "token") {
      buffer += data.text;
      frame ??= requestAnimationFrame(flush);
    }
  }
  if (prompt) {
    pending.add(view);
    listChats();
    render();
    state("thinking");
    bottom();
  }
  try {
    const result = work(receive);
    const response = prompt ? await result : result;
    if (prompt) {
      view.id = response.conversation_id;
      view.title ??= [...prompt].slice(0, 80).join("");
      view.question ??= prompt;
      view.source_id ??= response.sources[0]?.document_id;
      chats = [view, ...chats.filter((chat) => chat !== view)];
      if (current === view && location.hash === "#/chat")
        history.replaceState(null, "", chatPath(view.id));
    }
    const { text, sources } = normalizeCitations(response.text, response.sources);
    const follow = prompt && following();
    renderFormattedText(content, text, sources);
    stop?.();
    head.replaceChildren(element("div", "face"));
    const copy = element("button", "copy");
    copy.setAttribute("aria-label", "Copy answer");
    copy.append(icon(paths.copy));
    copy.onclick = async () => {
      try {
        await navigator.clipboard.writeText(copyText(text));
        copy.replaceChildren(icon(paths.check));
      } catch {
        status.textContent = "Copy failed. Select the answer and copy it manually.";
      }
    };
    article.append(copy);
    if (follow) bottom();
  } catch (e) {
    state("error");
    content.classList.add("error");
    content.textContent = failure(e);
    if (e.code?.startsWith("gemini_") || e.code?.startsWith("personal_")) {
      const link = element("button", "key-link", "Open Settings");
      link.onclick = () => { location.hash = "#/settings"; };
      content.append(steps.cloneNode(true), link);
      if (view === current) bottom();
    }
  } finally {
    cancelAnimationFrame(frame);
    if (prompt) {
      pending.delete(view);
      listChats();
      render();
      if (view === current && !messages.hidden) {
        question.focus({ preventScroll: true });
      }
    }
  }
}
$("footer form").onsubmit = (e) => {
  e.preventDefault();
  if (question.disabled) return;
  status.textContent = "";
  const text = question.value.trim();
  if (!text) {
    if (Speech && !listening) dictate();
    return;
  }
  question.value = "";
  user(text);
  if (!files.length) {
    const article = element("article");
    const content = element("div", "content", "Upload a document so I can answer from it.");
    const button = element("button", "picker", "Upload document");
    button.onclick = () => (location.hash = "/documents");
    article.append(element("div", "face"), content, button);
    messages.append(article);
    render();
    bottom();
    question.focus();
    return;
  }
  const body = JSON.stringify({ question: text, conversation_id: current.id });
  answer((receive) => stream("/api/chat", body, receive), text);
};
for (const box of [$("#chat-list"), $("#files"), messages]) skeleton(box);
theme(document.body.dataset.theme);
try {
  const [docs, saved] = await Promise.all([
    requestJson("/api/documents"),
    requestJson("/api/conversations"),
  ]);
  files = docs.documents;
  chats = saved.conversations;
  messages.replaceChildren();
  listFiles();
  listChats();
  loaded = true;
  if (location.hash === "#/") history.replaceState(null, "", chatPath(chats[0]?.id));
  window.onhashchange = navigate;
  navigate();
} catch (e) {
  document.querySelectorAll(".skeleton:not([hidden])").forEach((shape) => shape.remove());
  status.textContent = failure(e);
}
