import test from "node:test";
import assert from "node:assert/strict";
import { setImmediate } from "node:timers/promises";
import { AuthorFeed, RequestQueue } from "../web/following-data.js";

const user = { id: "author", name: "作者", avatar_url: "https://media.otobanana.com/avatar.png" };
const cast = id => ({ post_ptr_id: id, audio_url: `https://media.otobanana.com/${id}.mp3`, post: { title: `作品 ${id}` } });

test("shows three at a time and consumes the entire buffered page", () => {
  const feed = new AuthorFeed(user, true);
  feed.accept({ data: Array.from({ length: 8 }, (_, id) => cast(id)), next_cursor: "page2" }, null);
  feed.reveal();
  assert.deepEqual(feed.items.map(c => c.post_ptr_id), [0, 1, 2]);
  assert.equal(feed.buffer.length, 5);
  feed.reveal();
  assert.equal(feed.items.length, 6);
  feed.reveal();
  assert.equal(feed.items.length, 8);
  assert.equal(feed.cursor, "page2");
  assert.equal(feed.hasMore, true);
  assert.equal(feed.items[0].post.user.name, user.name);
  assert.equal(feed.items[0].thumbnail_url, user.avatar_url);
});

test("deduplicates IDs across pages and filters non-audio posts", () => {
  const feed = new AuthorFeed(user, true);
  feed.accept({ data: [cast(1), cast(2), { post_ptr_id: 8 }], next_cursor: "next" }, null);
  feed.reveal();
  feed.accept({ data: [cast("2"), cast(3), cast(3)], next_cursor: null }, "next");
  feed.reveal();
  assert.deepEqual(feed.items.map(c => c.post_ptr_id), [1, 2, 3]);
  assert.equal(feed.hasMore, false);
});

test("keeps the tail of the final page available until revealed", () => {
  const feed = new AuthorFeed(user, true);
  feed.accept({ data: Array.from({ length: 7 }, (_, id) => cast(id)) }, null);
  feed.reveal(); assert.equal(feed.hasMore, true);
  feed.reveal(); assert.equal(feed.hasMore, true);
  feed.reveal(); assert.equal(feed.hasMore, false);
  assert.equal(feed.items.length, 7);
});

test("handles empty pages and stops cyclic cursors", () => {
  const feed = new AuthorFeed(user, false);
  feed.accept({ data: [], next_cursor: "a" }, null);
  assert.equal(feed.hasMore, true);
  feed.accept({ data: [], next_cursor: "b" }, "a");
  feed.accept({ data: [cast(1)], next_cursor: "a" }, "b");
  feed.reveal();
  assert.equal(feed.cursor, null);
  assert.equal(feed.hasMore, false);
  const empty = new AuthorFeed(user, false);
  empty.accept({ data: [] }, null);
  assert.equal(empty.hasMore, false);
});

test("supports nested posts and URL fallback without losing the author", () => {
  const feed = new AuthorFeed(user, true);
  feed.accept({ data: [{ cast: { audio_url: "https://media.otobanana.com/a.mp3", post: {} } }, { audio_url: "https://media.otobanana.com/a.mp3" }] }, null);
  feed.reveal();
  assert.equal(feed.items.length, 1);
  assert.equal(feed.items[0].post.user.id, user.id);
});

test("limits active author requests to two", async () => {
  const queue = new RequestQueue(2);
  let release, active = 0, maximum = 0;
  const gate = new Promise(resolve => { release = resolve; });
  const jobs = Array.from({ length: 6 }, () => queue.run(async () => {
    active++; maximum = Math.max(maximum, active);
    await gate; active--;
  }, new AbortController().signal));
  await setImmediate(); assert.equal(active, 2);
  release(); await Promise.all(jobs);
  assert.equal(maximum, 2);
});

test("cancelled queued authors never request data", async () => {
  const queue = new RequestQueue(1);
  let release, requested = false;
  const first = queue.run(() => new Promise(resolve => { release = resolve; }), new AbortController().signal);
  await setImmediate();
  const controller = new AbortController();
  const cancelled = queue.run(() => { requested = true; }, controller.signal);
  const rejected = assert.rejects(cancelled, { name: "AbortError" });
  controller.abort(); await rejected;
  release(); await first;
  assert.equal(requested, false);
});

test("a failed author does not block later queued authors", async () => {
  const queue = new RequestQueue(1);
  const outcomes = await Promise.allSettled([
    queue.run(() => { throw new Error("offline failure"); }, new AbortController().signal),
    queue.run(() => "next author", new AbortController().signal)
  ]);
  assert.equal(outcomes[0].status, "rejected");
  assert.equal(outcomes[1].value, "next author");
});
