import assert from "node:assert/strict";
import test from "node:test";
import { splitPassage } from "../web/passage.js";

test("Python offsets include emoji before and inside the passage", () => {
  const source = { start_offset: 3, end_offset: 6, text: "A\u{1F319}B" };
  const prefix = "\u{1F680}\u{1D11E} ";
  assert.deepEqual(splitPassage(prefix + source.text + "!", source), [prefix, source.text, "!"]);
  assert.throws(() => splitPassage("different text", source), /no longer matches/);
});
