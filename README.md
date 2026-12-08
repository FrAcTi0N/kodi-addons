# kodi-addons

Vlastní Kodi repozitář (`https://app.rotbot.eu/kodi/`), který se sám udržuje:

| add-on | zdroj (upstream) | jak se spojují tvoje změny |
|---|---|---|
| `skin.arctic.zephyr.rounded` | Nanomani/skin.arctic.zephyr.rounded | tvůj fork `FrAcTi0N/...` (Emby skip dialogy jsou commitnuté přímo v něm, `1080i/`) |
| `plugin.video.netflix` | lekma/plugin.video.netflix | tvůj fork `FrAcTi0N/...` |
| `service.guiaparental` | složka v 01xKeven/kodi-addons | tvoje vlastní repo `FrAcTi0N/service.guiaparental` (add-on v kořeni), 3-cestný merge, výsledek se pushne do tvého repa |

## Co dělá každých 6 hodin (GitHub Actions)

1. Zjistí, jestli se změnil upstream, tvůj fork nebo tvoje soubory. Když ne, skončí (pár `git fetch`).
2. **Fork:** sloučí upstream do forku. **Guiaparental:** 3-cestný merge (základ = upstream commit, na kterém stojí tvoje změny).
3. Položí `overlay/` přes výsledek a spustí kontroly (viz níže).
4. Když je vše v pořádku: pushne merge do tvého forku, postaví zip, nahraje na VPS, přepíše `addons.xml`.
5. Pošle ntfy: co se vydalo, verze před → po, upstream commity, varování.

**Při kolizi nebo neprošlé kontrole se nevydá nic.** Na Kodi zůstane poslední funkční verze, fork se nepushne
a přijde ntfy s důvodem (stejná chyba se neopakuje každých 6 hodin, jen při nové změně upstreamu).

### Verze
Vydaná verze je `<verze upstreamu>.<N>`, např. `2.4.4.1`. `N` se zvýší, když se změní obsah (tvoje změna) na stejné
verzi upstreamu, a začne znovu od 1 při nové verzi upstreamu. `2.4.4.1` je pro Kodi vyšší než `2.4.4`, takže
tvoje verze vyhraje, i kdyby zůstal zapnutý původní repozitář. Ověř to při prvním updatu.

### Kontroly (blokují vydání)
- `addon.xml` je validní a má správné `id`; všechny `.xml` soubory jdou naparsovat; všechny `.py` mají platnou syntaxi.
- **Overlay skinu:** každá `$VAR[...]`, `$EXP[...]`, `<include>` a font, které tvoje dialogy používají, musí v novém skinu
  pořád existovat. Window id `3301` a control id `1` (na ně se váže Emby addon) musí zůstat. Chybějící textura je jen varování.
- Varování (neblokuje): upstream změnil soubor, který overlay přepisuje.

Co kontroly **nevidí**: jak věci vypadají a fungují v Kodi. Špatný vzhled nebo chyba za běhu projde. Na VPS je
vždy jen poslední verze každého add-onu (starší zipy se při nasazení mažou). Když se po updatu něco pokazí, vrať
změnu v repu (nebo ve forku) a pipeline vydá opravenou verzi s vyšším číslem.

## Jednorázové nasazení

1. **GitHub:** vytvoř repo `FrAcTi0N/kodi-addons` (doporučuji privátní) a nahraj do něj tuto složku.
2. **Token pro forky:** Settings → Developer settings → Fine-grained token, repozitáře jen
   `skin.arctic.zephyr.rounded` a `plugin.video.netflix`, oprávnění *Contents: Read and write*.
   V repu `kodi-addons`: Settings → Secrets → Actions → `FORKS_TOKEN`.
3. **Deploy klíč:** `ssh-keygen -t ed25519 -N "" -f kodi_deploy`.
   - privátní klíč → secret `VPS_SSH_KEY`
   - na VPS jako root: `bash vps/setup.sh "$(cat kodi_deploy.pub)"`
   - secrety `VPS_HOST` = `app.rotbot.eu`, `VPS_USER` = `kodideploy`, `VPS_KNOWN_HOSTS` = výstup `ssh-keyscan -t ed25519 app.rotbot.eu`
4. **Webserver:** přidej `vps/nginx-kodi.conf` nebo `vps/apache-kodi.conf` do konfigurace `app.rotbot.eu`
   (pokud tam běží aplikace přes proxy, musí `/kodi` jít před ni). Test: `https://app.rotbot.eu/kodi/` musí vrátit `index.html`.
5. **ntfy:** v aplikaci odebírej topic `fra-kodi-updates`. Topic na ntfy.sh je veřejný: kdo zná název, může číst i psát.
   Pro méně uhodnutelný název nastav v repu Variables `NTFY_TOPIC`.
6. **První běh:** Actions → *sync* → Run workflow. První běh **pushne do tvých forků** čtyři chybějící upstream commity skinu
   a merge commit.
7. **Kodi:** nainstaluj ze zipu `https://app.rotbot.eu/kodi/repository.fracti0n-1.0.0.zip`, pak aktualizuj add-ony
   z tohoto repozitáře. Původní repozitáře Nanomani / lekma / 01xKeven vypni, ať se verze nepřetahují.

## Každodenní práce

- **Změna skinu nebo Netflixu:** commit do svého forku (jako dosud). Do hodin to pipeline vydá, nebo spusť *sync* ručně.
- **Další vlastní soubor ve skinu:** commitni ho do forku a přidej jeho cestu do `checked_files` v `addons.yml`, aby ho kontrola
  porovnala se skinem po každém updatu. (Alternativa: složka `overlay/skin.arctic.zephyr.rounded/` v tomto repu, `overlay:` v `addons.yml`.)
- **Změna guiaparental:** commit do repa `FrAcTi0N/service.guiaparental` (větev `main`), jako u forků. Add-on je v kořeni repa;
  soubory jako `README.md` by skončily v zipu, proto je tam nedávej. `.gitignore` a `.github/` se do zipu nedávají.
- **Nové texty v nastavení guiaparental:** čísluj od `30900` výš (rozsah Kodi je 30000–30999). Upstream roste od `30080` nahoru.
- **Nový add-on:** přidej blok do `addons.yml`.
- **Vynutit přebuild:** *Run workflow* → Force.
- **Lokální test bez nasazení:** `python tools/sync.py --dry-run --state state.dry.json` (nic nepushne, do `src/` nezapisuje).

## Kolize u guiaparental

Když upstream změní stejné místo jako ty, nevydá se nic nového (zůstane poslední verze) a přijde ntfy. Postup:

1. `python tools/sync.py --dry-run --only service.guiaparental --state state.dry.json` (nebo artifact `conflicts` z běhu v Actions).
   Vznikne `conflicts/service.guiaparental/`: soubory se značkami `<<<<<<< mine` / `>>>>>>> upstream` a složka `_clean_merged_files/`.
2. V klonu `FrAcTi0N/service.guiaparental` zkopíruj `_clean_merged_files/*`, soubory s kolizí dořeš ručně a pushni do `main`.
3. `python tools/sync.py --accept-merge service.guiaparental` posune základ na aktuální upstream, commitni `state.json`.
4. Pipeline vydá novou verzi. Při dalších čistých mergích už pushne výsledek do tvého repa sama.

**Pozor na čísla textů** (`strings.po`): nové upstreamové texty mohou kolidovat s tvými. Tvoje drž ve 30900+.
