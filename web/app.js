import {api} from "./auth.js";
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
let files = [],
  busy = false,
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
  person: "M8 8a4 4 0 1 0 8 0a4 4 0 1 0-8 0M4 21a8 7 0 0 1 16 0",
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

function theme(value) {
  document.body.dataset.theme = value;
  localStorage.setItem("intelliassist-theme", value);
  $("#theme").replaceChildren(icon(value === "dark" ? paths.sun : paths.moon));
  destroy?.();
  destroy = null;
  for (const canvas of messages.querySelectorAll("canvas[data-rest]"))
    dots(canvas, canvas.dataset.rest);
  render();
}
$("#theme").onclick = () => theme(document.body.dataset.theme === "dark" ? "light" : "dark");
function render() {
  const manage = location.hash === "#/documents";
  const intro = !manage && (!files.length || !messages.childElementCount);
  $("h1").hidden = !manage;
  $("#intro").hidden = !intro;
  $("#ready").hidden = uploading || !files.length;
  $("#upload").hidden = uploading || (!manage && !!files.length);
  $("#card h2").textContent = files.length ? "Add more documents" : "No documents yet";
  $("#files").hidden = !manage;
  $("footer").hidden = manage;
  messages.hidden = manage || !files.length;
  for (const a of document.querySelectorAll("nav a")) {
    if (a.hash === (manage ? "#/documents" : "#/chat")) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  if (intro && !$("#orb").childElementCount) destroy = createLiveOrb($("#orb"));
  if (!intro) {
    destroy?.();
    destroy = null;
  }
  question.disabled = !files.length || busy || uploading;
  fileInput.disabled = busy || uploading || !loaded;
  document
    .querySelectorAll(".picker,.row button")
    .forEach((b) => (b.disabled = fileInput.disabled));
  updateSend();
}
window.onhashchange = () => {
  render();
  $("main").scrollTop = 0;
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
  question.placeholder = "ListeningÃ¢â‚¬Â¦";
  updateSend();
}
function chain(parent, title) {
  const box = element("details"),
    heading = element("summary", "", title);
  box.open = true;
  box.append(heading);
  parent.append(box);
  let current;
  return {
    box,
    update(data) {
      if (current?.dataset.key !== data.step || current.className === "error") {
        current = element("details");
        current.dataset.key = data.step;
        box.append(current);
      }
      current.className = data.state;
      const summary = element("summary");
      summary.append(element("span", "", data.label));
      const info = Object.entries(data.details).map(
        ([k, v]) => k.replaceAll("_", " ") + " Ã‚Â· " + (typeof v === "number" ? +v.toFixed(4) : v),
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
      if (event === "error") throw Error(data.message || data.text);
      onEvent(event, data);
    }
  }
}
const failure = (e) =>
  e instanceof TypeError ? "Connection failed. Refresh and try again." : e.message;
async function upload(batch) {
  if (!batch.length || fileInput.disabled) return;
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
document.querySelectorAll(".picker").forEach((b) => (b.onclick = () => fileInput.click()));
const card = $("#card");
card.ondragover = (e) => {
  e.preventDefault();
  card.classList.add("over");
};
card.ondragleave = () => card.classList.remove("over");
card.ondrop = (e) => {
  e.preventDefault();
  card.ondragleave();
  upload(e.dataTransfer.files);
};
function listFiles() {
  const list = $("#files");
  list.replaceChildren();
  for (const file of files) {
    const row = element("div", "row"),
      name = element("div", "", file.filename);
    name.append(element("small", "", "Ready"));
    row.append(name);
    for (const action of ["Summarize", "Tone", "Remove"]) {
      const b = element("button", "", action);
      b.onclick = () => act(file, action);
      row.append(b);
    }
    list.append(row);
    if (file.trace) list.append(file.trace);
  }
  if (files.length) {
    const link = element("a", "", "Back to chat");
    link.href = "#/chat";
    list.append(link);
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
      for (const source of messages.querySelectorAll("[data-source]")) {
        if (source.dataset.source === String(file.id)) source.textContent += " (removed)";
      }
      if (!files.length) {
        progress.replaceChildren();
        location.hash = "/chat";
      }
      listFiles();
      render();
    } catch (e) {
      status.textContent = failure(e);
    }
    return;
  }
  location.hash = "/chat";
  const summary = action === "Summarize";
  await answer(async (content) => {
    content.textContent = summary ? "Preparing summaryÃ¢â‚¬Â¦" : "Checking toneÃ¢â‚¬Â¦";
    const data = await requestJson(url + (summary ? "/summary" : "/sentiment"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: summary ? "{}" : undefined,
    });
    return {
      text: summary
        ? data.summary
        : [data.sentiment, data.tone, data.notice].filter(Boolean).join("\n"),
      sources: [file],
    };
  });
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
    throw new Error(data.error?.message || "The request failed. Please try again.");
  }
  return data;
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
  const blocks = text
    .trim()
    .split(/\n\s*\n/)
    .filter(Boolean);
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
      const item = element("li", "", detail + (source.available === false ? " (removed)" : ""));
      item.dataset.source = source.document_id ?? source.id;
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
    avatar = element("div", "person");
  avatar.append(icon(paths.person));
  row.append(avatar, element("div", "content", text));
  messages.append(row);
}
function bottom() {
  $("main").scrollTop = $("main").scrollHeight;
}
async function answer(work, history = false) {
  const article = element("article"),
    head = element("div", "head"),
    canvas = element("canvas");
  const label = element("span", "shine"),
    content = element("div", "content");
  head.append(canvas, label);
  article.append(head);
  messages.append(article);
  const trace = chain(article, "Processing steps");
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
    } else if (event === "token") content.append(document.createTextNode(data.text));
    bottom();
  }
  if (!history) {
    busy = true;
    render();
    state("idle");
    bottom();
  }
  try {
    const { text, sources } = await work(content, receive);
    renderFormattedText(content, text, sources);
    trace.box.open = false;
    state("done");
    const copy = element("button", "copy");
    copy.setAttribute("aria-label", "Copy answer");
    copy.append(icon(paths.copy));
    copy.onclick = async () => {
      try {
        await navigator.clipboard.writeText(text);
        copy.replaceChildren(icon(paths.check));
      } catch {
        status.textContent = "Copy failed. Select the answer and copy it manually.";
      }
    };
    article.append(copy);
  } catch (e) {
    state("error");
    content.classList.add("error");
    content.textContent = failure(e);
  } finally {
    if (!history) {
      busy = false;
      render();
      bottom();
      question.focus();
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
  answer((_, receive) => stream("/api/chat", JSON.stringify({ question: text }), receive));
};
theme(localStorage.getItem("intelliassist-theme") || "light");
try {
  files = (await requestJson("/api/documents")).documents;
  listFiles();
  for (const m of (await requestJson("/api/history")).messages) {
    if (m.role === "user") user(m.content);
    else await answer(() => ({ text: m.content, sources: m.sources }), true);
  }
  loaded = true;
  render();
  bottom();
} catch (e) {
  status.textContent = failure(e);
}
