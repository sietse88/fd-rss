# FD-buffer

De FD-bronfeed gaat op werkdagen maar 9 à 12 uur terug. GitHub start de
geplande run van deze repo vaak maar twee keer per dag (soms met 15 tot 26 uur
ertussen), dus artikelen gingen verloren. Deze Cloudflare Worker haalt de
FD-feed elk half uur op en bewaart elke versie drie dagen. `generate.py` leest
bij elke GitHub-run wat de Worker sinds de vorige run bewaarde.

GitHub Actions draait daardoor niet vaker of langer dan nu: de Worker start
geen runs. Alles valt binnen de gratis versie van Cloudflare (48 aanroepen en
48 KV-schrijfacties per dag; het maximum is 100.000 en 1.000).

## Instellen (eenmalig, via het Cloudflare-dashboard)

1. Maak een gratis account op https://dash.cloudflare.com/sign-up.
2. **Storage & Databases → KV → Create**: naam `fd-buffer`.
3. **Compute → Workers & Pages → Create → Worker**: naam `fd-buffer`,
   Deploy. Klik dan **Edit code**, vervang alles door de inhoud van
   `fd-buffer.js` en klik **Deploy**.
4. In de Worker, **Settings → Bindings → Add → KV namespace**: variabele
   `BUFFER`, namespace `fd-buffer`.
5. **Settings → Variables and Secrets → Add**: type *Secret*, naam `TOKEN`,
   waarde een lang willekeurig wachtwoord (bijvoorbeeld uit een
   wachtwoordmanager).
6. **Settings → Trigger events → Add → Cron trigger**: `*/30 * * * *`.
7. Noteer de URL van de Worker (`https://fd-buffer.<naam>.workers.dev`).
8. In GitHub, **fd-rss → Settings → Secrets and variables → Actions → New
   repository secret**: `FD_BUFFER_URL` = die URL, en `FD_BUFFER_TOKEN` =
   hetzelfde wachtwoord als bij stap 5.

Testen: open `https://fd-buffer.<naam>.workers.dev/snapshots?token=<wachtwoord>`
na een half uur. Daar hoort een lijst met `snap:`-sleutels te staan.

Wie liever de command line gebruikt: vul in `wrangler.toml` de id van de
KV-namespace in en draai `npx wrangler deploy` en
`npx wrangler secret put TOKEN` in deze map.
