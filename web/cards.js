import { esc, castKey, icon } from "./core.js";
import { extractTags, tagURL } from "./tags.js";
import { likeButton, likeId } from "./likes.js";
const fmt = value => value == null ? "-" : Number(value).toLocaleString();
export function normalize(c) {
  if (c?.cast && (c.cast.audio_url || c.cast.post)) {
    const user = { ...c.cast.post?.user, ...c.user };
    const post = { ...c, ...c.cast.post, user };
    delete post.cast;
    return { ...c.cast, post_ptr_id: c.cast.post_ptr_id ?? c.id,
      is_liked: typeof c.is_liked === "boolean" ? c.is_liked : c.cast.is_liked,
      post, thumbnail_url: c.cast.thumbnail_url || user.avatar_url };
  }
  return c;
}
export function userId(c) {
  const user = c.post?.user || {};
  if (user.id || user.user_id) return user.id || user.user_id;
  return (user.avatar_url || c.thumbnail_url || "").match(/\/users\/([a-f0-9-]{36})\//i)?.[1] || "";
}
export function cardHTML(c, selected = null) {
  const post = c.post || {}, user = post.user || {};
  const image = c.thumbnail_url || user.avatar_url, id = userId(c);
  const authorHTML = `${user.avatar_url ? `<img src="/api/thumb?url=${encodeURIComponent(user.avatar_url)}" alt="" loading="lazy">` : `<span class="noavatar">${icon("user")}</span>`}<span>${esc(user.name || user.username || "未知作者")}</span>`;
  return `<article class="card" data-cast="${esc(JSON.stringify(c))}">
    <div class="thumb">${selected ? `<input type="checkbox" class="card-check" data-cast-id="${esc(castKey(c))}" ${selected.has(castKey(c)) ? "checked" : ""} aria-label="选择作品">` : ""}
      ${image ? `<img src="/api/thumb?url=${encodeURIComponent(image)}" alt="" loading="lazy">` : `<div class="placeholder">${icon("audio")}</div>`}
      ${likeButton(c)}
      <span class="play-badge" style="display:none">▶ 播放中</span><span class="duration">${esc(c.duration_time || "")}</span>
      ${c.score != null ? `<span class="score">⭐ ${fmt(c.score)}</span>` : ""}</div>
    <div class="body"><h2 class="title" title="${esc(post.title || post.mask_title || "未命名")}">${esc(post.title || post.mask_title || "未命名")}</h2>
      ${id ? `<a class="author" data-nav href="/authors/${encodeURIComponent(id)}">${authorHTML}</a>` : `<div class="author">${authorHTML}</div>`}
      <div class="meta"><span title="播放次数">${icon("play")} ${fmt(post.play_count)}</span><span title="喜欢次数" data-like-count="${esc(likeId(c))}">❤ ${fmt(post.like_count)}</span><span title="评论">${icon("comment")} ${fmt(post.comment_count)}</span><span title="赠送香蕉">${icon("gift")} ${fmt(post.gift_banana)}</span></div>
      <p class="desc">${esc(post.text || post.mask_text || "")}</p>
      <div class="card-tags">${extractTags(post.text || post.mask_text).map(tag => `<a class="tag-chip" data-nav href="${esc(tagURL(tag))}" aria-label="全站搜索标签 ${esc(tag)}">#${esc(tag)}</a>`).join("")}</div>
      <div class="actions"><button class="action btn-play">${icon("play")} 播放</button><button class="action btn-enq" title="加入播放列表">${icon("queue")} 加入列表</button><button class="action btn-dl">${icon("download")} 下载</button></div>
    </div></article>`;
}
