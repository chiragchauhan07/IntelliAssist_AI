import assert from "node:assert/strict";
import test from "node:test";
import { copyText, locationLabel, normalizeCitations, splitPassage } from "../web/passage.js";

test("Python offsets include emoji before and inside the passage", () => {
  const source = { start_offset: 3, end_offset: 6, text: "A\u{1F319}B" };
  const prefix = "\u{1F680}\u{1D11E} ";
  assert.deepEqual(splitPassage(prefix + source.text + "!", source), [prefix, source.text, "!"]);
  assert.throws(() => splitPassage("different text", source), /no longer matches/);
});

test("saved citations are renumbered by appearance and keep their passages", () => {
  const result = normalizeCitations("First [S3], then [S1].", [
    { label: "[S3]", document_id: 3 },
    { label: "[S1]", document_id: 1 },
  ]);
  assert.equal(result.text, "First [S1], then [S2].");
  assert.deepEqual(result.sources.map((source) => source.document_id), [3, 1]);
  assert.deepEqual(result.sources.map((source) => source.label), ["[S1]", "[S2]"]);
});

test("Citation locations use the document format", () => {
  assert.equal(locationLabel("slides.PPTX"), "Slide");
  assert.equal(locationLabel("budget.v2.xlsx"), "Sheet");
  assert.equal(locationLabel("notes.pdf"), "Page");
});

test("Copy matches repeated badges and the original offsets remain usable", () => {
  const sources = [
    { label: "[S1]", text: "one", start_offset: 0, end_offset: 3 },
    { label: "[S4]", text: "two", start_offset: 4, end_offset: 7 },
  ];
  const result = normalizeCitations("A [S4][S4] B [S1] C [S4]", sources);
  assert.equal(copyText(result.text), "A [1] B [2] C [1]");
  assert.equal(splitPassage("one two", result.sources[0])[1], "two");
  assert.equal(sources[1].label, "[S4]");
});
