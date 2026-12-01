import test from "node:test";
import assert from "node:assert/strict";
import { extractTags, normalizeTag, tagURL } from "../web/tags.js";
import { cardHTML } from "../web/cards.js";

test("normalizes prefixes without changing case or Unicode", () => {
  assert.equal(normalizeTag(" ＃ASMR "), "ASMR");
  assert.equal(normalizeTag("#asmr"), "asmr");
  assert.equal(normalizeTag("###耳かき"), "耳かき");
  assert.equal(normalizeTag(null), "");
});
test("extracts distinct tags delimited by punctuation", () => {
  assert.deepEqual(extractTags("#ASMR #asmr，＃耳かき。#ASMR (#猫) #one#two"), ["ASMR", "asmr", "耳かき", "猫", "one", "two"]);
});
test("ignores URL fragments and empty tag symbols", () => {
  assert.deepEqual(extractTags("https://example.com/#not-a-tag www.example.com/#hidden # ＃ #real"), ["real"]);
});
test("tag URLs preserve special characters as one parameter", () => {
  const url = new URL(tagURL("耳かき&ASMR/猫", false), "http://localhost");
  assert.equal(url.pathname, "/search");
  assert.equal(url.searchParams.get("tag"), "耳かき&ASMR/猫");
  assert.equal(url.searchParams.get("adult"), "false");
});
test("card tags escape text and use the masked description fallback", () => {
  const html = cardHTML({ post: { mask_text: '#ASMR <img src=x onerror=alert(1)> #猫' } });
  assert(html.includes('class="tag-chip"'));
  assert(html.includes('data-nav href="/search?tag=ASMR&amp;adult='));
  assert(!html.includes('<img src=x'));
  assert(html.includes('&lt;img src=x'));
});
