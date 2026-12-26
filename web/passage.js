// Python offsets count Unicode code points, not UTF-16 code units.
export function splitPassage(text, { start_offset: start, end_offset: end, text: saved }) {
  const chars = Array.from(text);
  const passage = chars.slice(start, end).join("");
  if (!passage || passage !== saved) throw Error("The saved passage no longer matches this document.");
  return [chars.slice(0, start).join(""), passage, chars.slice(end).join("")];
}

export function locationLabel(filename) {
  return { pptx: "Slide", xlsx: "Sheet" }[filename.split(".").pop().toLowerCase()] || "Page";
}
