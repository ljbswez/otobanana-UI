import { castKey } from "./core.js";
import { normalize } from "./cards.js";

export class AuthorFeed {
  constructor(user, adult) {
    this.user = user; this.adult = adult;
    this.items = []; this.buffer = []; this.cursor = null;
    this.loaded = false; this.error = "";
    this.seen = new Set(); this.pages = new Set();
  }
  accept(data, requestedCursor) {
    this.pages.add(requestedCursor);
    for (const raw of data.data || []) {
      const cast = normalize(raw);
      if (!cast?.audio_url || this.seen.has(castKey(cast))) continue;
      this.seen.add(castKey(cast));
      const post = cast.post || {};
      const user = { ...this.user, ...post.user };
      user.name ||= this.user.name;
      user.username ||= this.user.username;
      user.id ||= this.user.id;
      this.buffer.push({ ...cast, post: { ...post, user }, thumbnail_url: cast.thumbnail_url || this.user.avatar_url });
    }
    const next = data.next_cursor || null;
    this.cursor = this.pages.has(next) ? null : next;
    this.loaded = true; this.error = "";
  }
  reveal(count = 3) { this.items.push(...this.buffer.splice(0, count)); }
  get hasMore() { return !this.loaded || this.buffer.length > 0 || !!this.cursor; }
}

export class RequestQueue {
  constructor(limit = 2) { this.limit = limit; this.active = 0; this.pending = []; }
  run(work, signal) {
    return new Promise((resolve, reject) => {
      const entry = { work, signal, resolve, reject };
      entry.abort = () => {
        const index = this.pending.indexOf(entry);
        if (index >= 0) this.pending.splice(index, 1);
        reject(new DOMException("请求已取消", "AbortError"));
      };
      if (signal.aborted) { entry.abort(); return; }
      signal.addEventListener("abort", entry.abort, { once: true });
      this.pending.push(entry); this.pump();
    });
  }
  pump() {
    while (this.active < this.limit && this.pending.length) {
      const entry = this.pending.shift();
      entry.signal.removeEventListener("abort", entry.abort);
      if (entry.signal.aborted) { entry.abort(); continue; }
      this.active++;
      Promise.resolve().then(() => {
        if (entry.signal.aborted) throw new DOMException("请求已取消", "AbortError");
        return entry.work();
      }).then(entry.resolve, entry.reject).finally(() => { this.active--; this.pump(); });
    }
  }
}
