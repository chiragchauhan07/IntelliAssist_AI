import assert from "node:assert/strict";
import test from "node:test";
import { locationLabel, normalizeCitations, splitPassage } from "../web/passage.js";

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
