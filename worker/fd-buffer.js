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
//   GET /ophalen            nu één keer ophalen en bewaren
//   GET /test               laat zien wat FD terugstuurt (bewaart niets)

const FD_RSS = "https://fd.nl/laatste-nieuws?rss=";
const BEWAAR_SECONDEN = 3 * 24 * 60 * 60;
const HEADERS = { "User-Agent": "FD-RSS-Filter/1.0" };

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
    if (url.pathname === "/ophalen") {
      // Handmatig één keer ophalen en bewaren, om te testen.
      return new Response((await ophalen(env)) + "\n");
    }
    if (url.pathname === "/test") {
      // Laat zien wat FD terugstuurt, zonder iets te bewaren.
      const resp = await fetch(FD_RSS, { headers: HEADERS });
      const tekst = await resp.text();
      return new Response(
        `HTTP ${resp.status}\n` +
          `content-type: ${resp.headers.get("content-type")}\n` +
          `lengte: ${tekst.length}\n` +
          `items: ${(tekst.match(/<item>/g) || []).length}\n\n` +
          tekst.slice(0, 1500) + "\n",
        { headers: { "content-type": "text/plain; charset=utf-8" } },
      );
    }
    return new Response("FD-buffer\n");
  },
};

async function ophalen(env) {
  const resp = await fetch(FD_RSS, { headers: HEADERS });
  const xml = await resp.text();
  if (!resp.ok || !xml.includes("<rss")) {
    console.log(`FD niet op te halen: HTTP ${resp.status}`);
    return `mislukt: HTTP ${resp.status}`;
  }
  const sleutel = "snap:" + new Date().toISOString();
  await env.BUFFER.put(sleutel, xml, { expirationTtl: BEWAAR_SECONDEN });
  return `bewaard als ${sleutel}`;
}
