// Python offsets count Unicode code points, not UTF-16 code units.
export function splitPassage(text, { start_offset: start, end_offset: end, text: saved }) {
  const chars = Array.from(text);
  const passage = chars.slice(start, end).join("");
  if (!passage || passage !== saved) throw Error("The saved passage no longer matches this document.");
  return [chars.slice(0, start).join(""), passage, chars.slice(end).join("")];
}

export function normalizeCitations(text, sources) {
  const ordered = [];
  const numbers = new Map();
  const normalized = text.replace(/\[S\d+\]/g, (label) => {
    const source = sources.find((item) => item.label === label);
    if (!source) return label;
    if (!numbers.has(label)) {
      const number = ordered.length + 1;
      numbers.set(label, number);
      ordered.push({ ...source, label: `[S${number}]` });
    }
    return `[S${numbers.get(label)}]`;
  });
  return {
    text: normalized.replace(/(\[S\d+\])(?:[ \t]*\1)+/g, "$1"),
    sources: ordered.length ? ordered : sources,
  };
}

export function copyText(text) {
  return text.replace(/\[S(\d+)\]/g, "[$1]");
}

export function locationLabel(filename) {
  return { pptx: "Slide", xlsx: "Sheet" }[filename.split(".").pop().toLowerCase()] || "Page";
}
