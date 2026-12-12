// FD-buffer: een Cloudflare Worker die de FD-feed elk half uur ophaalt en
// drie dagen bewaart.
//
// Waarom: de FD-bronfeed gaat op werkdagen maar 9 à 12 uur terug, en GitHub
// start de geplande run van fd-rss vaak maar twee keer per dag. Artikelen die
// tussen twee runs verschenen en weer verdwenen, gingen zo verloren. Deze
// Worker vangt ze op; de GitHub-run haalt ze hier op. GitHub hoeft daardoor
// niet vaker of langer te draaien.
//
// Opslag: elke ophaalbeurt is één sleutel "snap:<tijd>" in Workers KV, die na
// drie dagen vanzelf verloopt. De Worker leest of parseert de XML niet (de
// gratis versie geeft 10 ms rekentijd per aanroep).
//
// Endpoints (alleen met ?token=<TOKEN> als het geheim TOKEN is ingesteld):
//   GET /snapshots          lijst met sleutels, oudste eerst
//   GET /snapshot/<sleutel> de bewaarde feed van dat moment

const FD_RSS = "https://fd.nl/laatste-nieuws?rss=";
const BEWAAR_SECONDEN = 3 * 24 * 60 * 60;

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(ophalen(env));
  },

  async fetch(request, env) {
    const url = new URL(request.url);
    if (env.TOKEN && url.searchParams.get("token") !== env.TOKEN) {
      return new Response("Geen toegang\n", { status: 403 });
    }
    if (url.pathname === "/snapshots") {
      const sleutels = [];
      let cursor;
      do {
        const lijst = await env.BUFFER.list({ prefix: "snap:", cursor });
        for (const k of lijst.keys) sleutels.push(k.name);
        cursor = lijst.list_complete ? undefined : lijst.cursor;
      } while (cursor);
      sleutels.sort();
      return Response.json(sleutels);
    }
    if (url.pathname.startsWith("/snapshot/")) {
      const sleutel = decodeURIComponent(url.pathname.slice("/snapshot/".length));
      const xml = await env.BUFFER.get(sleutel);
      if (xml === null) return new Response("Niet gevonden\n", { status: 404 });
      return new Response(xml, {
        headers: { "content-type": "application/rss+xml; charset=utf-8" },
      });
    }
    if (url.pathname === "/ophalen" && request.method === "POST") {
      // Handmatig testen na het instellen.
      return new Response((await ophalen(env)) + "\n");
    }
    return new Response("FD-buffer\n");
  },
};

async function ophalen(env) {
  const resp = await fetch(FD_RSS, {
    headers: { "User-Agent": "FD-RSS-Filter/1.0" },
  });
  const xml = await resp.text();
  if (!resp.ok || !xml.includes("<rss")) {
    console.log(`FD niet op te halen: HTTP ${resp.status}`);
    return `mislukt: HTTP ${resp.status}`;
  }
  const sleutel = "snap:" + new Date().toISOString();
  await env.BUFFER.put(sleutel, xml, { expirationTtl: BEWAAR_SECONDEN });
  return `bewaard als ${sleutel}`;
}
