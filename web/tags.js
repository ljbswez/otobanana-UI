import { store } from "./core.js";

export function normalizeTag(value) { return String(value ?? "").trim().replace(/^[#＃]+/u, "").trim(); }
export function tagURL(value, adult = store.adult) {
  return "/search?" + new URLSearchParams({ tag: normalizeTag(value), adult: String(adult) });
}
export function titleURL(value, adult = store.adult) {
  return "/search?" + new URLSearchParams({ mode: "title", q: String(value ?? "").trim(), adult: String(adult) });
}
export function extractTags(text) {
  const source = String(text || "").replace(/(?:https?:\/\/|www\.)[^\s<>]+/giu, " ");
  const tags = new Set();
  for (const match of source.matchAll(/[#＃]([^\s#＃，。！？、,!?;；:：()（）\[\]【】{}<>「」『』"'“”‘’]+)/gu)) {
    const tag = match[1];
    if (tag.length <= 100) tags.add(tag);
  }
  return [...tags];
}
