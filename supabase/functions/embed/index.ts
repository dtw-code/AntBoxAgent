const model = new Supabase.ai.Session("gte-small");

function hasBackendKey(request: Request): boolean {
  const key = request.headers.get("apikey") ||
    request.headers.get("authorization")?.replace(/^Bearer\s+/i, "");
  if (!key) return false;
  const secretKeys = JSON.parse(Deno.env.get("SUPABASE_SECRET_KEYS") || "{}");
  return key === Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") ||
    Object.values(secretKeys).includes(key);
}

Deno.serve(async (request: Request) => {
  if (!hasBackendKey(request)) return Response.json({ error: "Unauthorized" }, { status: 401 });
  if (request.method !== "POST") return new Response(null, { status: 405, headers: { Allow: "POST" } });
  const payload = await request.json().catch(() => null);
  if (typeof payload?.text !== "string" || !payload.text.trim()) {
    return Response.json({ error: "Provide a nonempty text field" }, { status: 400 });
  }
  try {
    const result = await model.run(payload.text, { mean_pool: true, normalize: true });
    const embedding = Array.from(result as ArrayLike<number>);
    if (embedding.length !== 384 || !embedding.every(Number.isFinite)) {
      throw new Error("Invalid model output");
    }
    return Response.json({ embedding });
  } catch {
    return Response.json({ error: "Embedding unavailable" }, { status: 503 });
  }
});
