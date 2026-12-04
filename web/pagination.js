// A recommendation cursor belongs to a temporary server-side snapshot.
// Retry once from page one, and tell the caller to replace its cached pages.
export async function requestPage(ctx, path, params) {
  try {
    return { data: await ctx.api(path + "?" + params), reset: false };
  } catch (error) {
    if (error.status !== 410 || error.code !== "recommendation_expired" || !params.has("cursor") || !ctx.active()) throw error;
    const fresh = new URLSearchParams(params);
    fresh.delete("cursor");
    return { data: await ctx.api(path + "?" + fresh), reset: true };
  }
}
