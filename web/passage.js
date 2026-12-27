// Python offsets count Unicode code points, not UTF-16 code units.
export function splitPassage(text, { start_offset: start, end_offset: end, text: saved }) {
  const chars = Array.from(text);
  const passage = chars.slice(start, end).join("");
  if (!passage || passage !== saved) throw Error("The saved passage no longer matches this document.");
  return [chars.slice(0, start).join(""), passage, chars.slice(end).join("")];
}

export function normalizeCitations(text, sources) {
  const sourceByLabel = new Map(sources.map((source) => [source.label, source]));
  const labels = [];
  const normalized = text.replace(/\[S(\d+)\]/g, (match, number) => {
    const oldLabel = `[S${number}]`;
    if (!sourceByLabel.has(oldLabel)) return match;
    if (!labels.includes(oldLabel)) labels.push(oldLabel);
    return `[S${labels.indexOf(oldLabel) + 1}]`;
  });
  if (!labels.length) return { text: normalized, sources };
  return {
    text: normalized,
    sources: labels.map((oldLabel, index) => ({
      ...sourceByLabel.get(oldLabel),
      label: `[S${index + 1}]`,
    })),
  };
}

export function locationLabel(filename) {
  return { pptx: "Slide", xlsx: "Sheet" }[filename.split(".").pop().toLowerCase()] || "Page";
}
