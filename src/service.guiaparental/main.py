import sys
import re
import json
import time
import difflib
import unicodedata
import xbmc
import xbmcgui
import xbmcaddon
import xbmcvfs
import requests

# Configuración del Addon
_addon_name = "Control Parental IMDb"
ADDON_ID = "service.guiaparental"


def create_addon(addon_id=ADDON_ID, attempts=20, wait_ms=250):
    """Devuelve el objeto del addon aunque Kodi lo esté actualizando en ese momento.

    Si Kodi instala una versión nueva del addon justo mientras se inicia el
    servicio, durante unos instantes el addon todavía no está registrado y
    xbmcaddon.Addon(id) lanza «Unknown addon id». Reintentamos unos segundos
    para que el arranque no falle ni muestre un error al usuario.
    """
    try:
        # Sin id: Kodi lo deduce de la carpeta del script en ejecución.
        return xbmcaddon.Addon()
    except Exception:
        pass

    for _ in range(attempts):
        try:
            return xbmcaddon.Addon(addon_id)
        except Exception:
            try:
                xbmc.sleep(wait_ms)
            except Exception:
                pass

    # Último intento: si falla, que el error quede visible en el log.
    return xbmcaddon.Addon(addon_id)


ADDON = create_addon()


def read_setting(setting_id):
    """
    Read a setting from a fresh Addon instance. The long-running service would otherwise keep seeing the
    values loaded at startup and ignore changes made later in the settings dialog.
    """
    try:
        return xbmcaddon.Addon(ADDON.getAddonInfo('id')).getSetting(setting_id)
    except Exception:
        return ADDON.getSetting(setting_id)

# Diccionario para los colores y símbolos de severidad
SEVERITY_VISUALS = {
    "noneVotes":     {'color': 'white',  'char': '[COLOR white]█[/COLOR]'},
    "mildVotes":     {'color': 'green',  'char': '[COLOR green]█[/COLOR]'},
    "moderateVotes": {'color': 'yellow', 'char': '[COLOR yellow]█[/COLOR]'},
    "severeVotes":   {'color': 'red',    'char': '[COLOR red]█[/COLOR]'}
}

# Orden de aparición en pantalla
CATEGORY_ORDER = ["SEXUAL_CONTENT", "VIOLENCE", "PROFANITY", "ALCOHOL_DRUGS", "FRIGHTENING_INTENSE_SCENES"]

# Textos según el idioma utilizando strings.po de Kodi
STRING_MAPPING = {
    'SEXUAL_CONTENT': 30000,
    'VIOLENCE': 30001,
    'PROFANITY': 30002,
    'ALCOHOL_DRUGS': 30003,
    'FRIGHTENING_INTENSE_SCENES': 30004,
    'none': 30005,
    'no_data': 30030,
    'mild': 30006,
    'moderate': 30007,
    'severe': 30008,
    'title': 30009,
    'connecting': 30010,
    'processing': 30011,
    'finalizing': 30012,
    'no_results_title': 30013,
    'no_results_body': 30014,
    'error_title': 30015,
    'error_format': 30016,
    'error_connect': 30017,
    'keyboard_prompt': 30018,
    'post_credits': 30021,
    'rating': 30035,
    'rated': 30036,
    'votes': 30037,
    'show_overlay': 30038,
    'show_rating': 30039,
    'show_certificate': 30040,
    'show_post_credits': 30041,
    'layout': 30042,
    'layout_sidebar': 30043,
    'layout_minimal': 30046,
    'animation': 30048,
    'anim_fade': 30049,
    'anim_slide': 30050,
    'anim_slide_v': 30051,
    'anim_stagger': 30052,
    'anim_none': 30053,
    'anim_classic': 30063,
    'show_overall': 30054,
    'overall': 30055,
    'show_extra_meta': 30056,
    'show_imdb_id': 30057,
    'show_countdown': 30058,
    'year': 30059,
    'runtime': 30060,
    'genres': 30061,
    'imdb_id': 30062,
}

FALLBACK_STRINGS = {
    'es': {
        'SEXUAL_CONTENT': "Desnudos",
        'VIOLENCE': "Violencia",
        'PROFANITY': "Groserias",
        'ALCOHOL_DRUGS': "Alcohol y Drogas",
        'FRIGHTENING_INTENSE_SCENES': "Escenas intensas",
        'none': "Ninguna",
        'no_data': "Sin datos",
        'mild': "Leve",
        'moderate': "Moderada",
        'severe': "Severa",
        'title': "Control Parental IMDb",
        'connecting': "Conectando con IMDb...",
        'processing': "Procesando clasificaciones...",
        'finalizing': "Finalizando...",
        'no_results_title': "Sin Resultados",
        'no_results_body': 'No se encontró guía parental para "{title}".',
        'error_title': "Error",
        'error_format': "El formato del ID de IMDb es incorrecto.",
        'error_connect': "No se pudo obtener la guía parental: {error}",
        'keyboard_prompt': "Introduce el ID de IMDb (ttxxxxxxx)",
        'post_credits': "Post-Créditos",
        'rating': "Valoración",
        'rated': "Clasificación",
        'votes': "votos",
        'show_overlay': "Mostrar overlay",
        'show_rating': "Mostrar valoración y votos",
        'show_certificate': "Mostrar clasificación por edades",
        'show_post_credits': "Mostrar escenas post-créditos (requiere API de TMDb)",
        'layout': "Diseño del overlay",
        'layout_sidebar': "Barra lateral",
        'layout_minimal': "Minimalista",
        'animation': "Animación del overlay",
        'anim_classic': "Clásica (original)",
        'anim_fade': "Fundido",
        'anim_slide': "Deslizar lateral",
        'anim_slide_v': "Deslizar vertical",
        'anim_stagger': "Escalonada",
        'anim_none': "Sin animación",
        'show_overall': "Mostrar nivel general",
        'overall': "Nivel general",
        'show_extra_meta': "Mostrar año, duración y géneros",
        'show_imdb_id': "Mostrar ID de IMDb",
        'show_countdown': "Mostrar barra de duración",
        'year': "Año",
        'runtime': "Duración",
        'genres': "Géneros",
        'imdb_id': "ID IMDb",
    },
    'en': {
        'SEXUAL_CONTENT': "Nudity",
        'VIOLENCE': "Violence",
        'PROFANITY': "Profanity",
        'ALCOHOL_DRUGS': "Alcohol & Drugs",
        'FRIGHTENING_INTENSE_SCENES': "Intense Scenes",
        'none': "None",
        'no_data': "No data",
        'mild': "Mild",
        'moderate': "Moderate",
        'severe': "Severe",
        'title': "IMDb Parental Guide",
        'connecting': "Connecting to IMDb...",
        'processing': "Processing ratings...",
        'finalizing': "Finalizing...",
        'no_results_title': "No Results",
        'no_results_body': 'No parental guide found for "{title}".',
        'error_title': "Error",
        'error_format': "The format of the IMDb ID is incorrect.",
        'error_connect': "Could not retrieve parental guide: {error}",
        'keyboard_prompt': "Enter IMDb ID (ttxxxxxxx)",
        'post_credits': "Post-Credits",
        'rating': "Rating",
        'rated': "Rated",
        'votes': "votes",
        'show_overlay': "Show overlay",
        'show_rating': "Show rating and votes",
        'show_certificate': "Show age rating",
        'show_post_credits': "Show post-credits scenes (TMDb API required)",
        'layout': "Overlay design",
        'layout_sidebar': "Sidebar",
        'layout_minimal': "Minimal",
        'animation': "Overlay animation",
        'anim_classic': "Classic (original)",
        'anim_fade': "Fade",
        'anim_slide': "Slide side",
        'anim_slide_v': "Slide vertical",
        'anim_stagger': "Staggered",
        'anim_none': "No animation",
        'show_overall': "Show overall level",
        'overall': "Overall level",
        'show_extra_meta': "Show year, runtime and genres",
        'show_imdb_id': "Show IMDb ID",
        'show_countdown': "Show duration bar",
        'year': "Year",
        'runtime': "Runtime",
        'genres': "Genres",
        'imdb_id': "IMDb ID",
    }
}

def get_language():
    try:
        # Método 1: Código ISO 639-1 (ej. 'en', 'es')
        lang = xbmc.getLanguage(xbmc.ISO_639_1)
        if lang:
            return 'es' if lang.lower().startswith('es') else 'en'
    except Exception:
        pass
    try:
        # Método 2: Nombre en inglés del idioma (ej. 'English', 'Spanish')
        lang_name = xbmc.getLanguage()
        if lang_name:
            if 'spanish' in lang_name.lower() or 'espanol' in lang_name.lower():
                return 'es'
            return 'en'
    except Exception:
        pass
    # Defecto: inglés
    return 'en'

def get_string(key):
    string_id = STRING_MAPPING.get(key, key)
    if isinstance(string_id, int):
        try:
            val = ADDON.getLocalizedString(string_id)
            if val:
                return val
        except Exception:
            pass
    # Fallback si getLocalizedString devuelve vacío (p.ej. al arrancar Kodi)
    lang = get_language()
    result = FALLBACK_STRINGS[lang].get(key, FALLBACK_STRINGS['en'].get(key, str(key)))
    return result

def log(msg, level=xbmc.LOGINFO):
    """Función para escribir en el log de Kodi."""
    xbmc.log(f"[{_addon_name}] {msg}", level=level)

# Keywords de TMDB para escenas durante/post créditos (dato estructurado, sin parsear comentarios)
TMDB_KEYWORD_POST = 179430  # "post-credit scene"
TMDB_KEYWORD_MID = 179431   # "during-credits stinger"

# Caché en memoria por sesión: imdb_id -> conteo (0-2) o None si no se pudo resolver
_tmdb_stinger_cache = {}


def get_tmdb_api_key():
    """Devuelve la API key de TMDB configurada en los ajustes (o cadena vacía)."""
    try:
        return (read_setting('tmdb_api_key') or '').strip()
    except Exception:
        return ''


def get_tmdb_movie_id(imdb_id, api_key):
    """Mapea un IMDb ID a su TMDB ID usando /find. Devuelve int o None."""
    try:
        r = requests.get(
            f'https://api.themoviedb.org/3/find/{imdb_id}',
            params={'api_key': api_key, 'external_source': 'imdb_id'},
            timeout=10
        )
        if r.status_code != 200:
            log(f"TMDb /find devolvió código {r.status_code} para {imdb_id}", level=xbmc.LOGWARNING)
            return None
        results = r.json().get('movie_results', [])
        if results and results[0].get('id'):
            return int(results[0]['id'])
        log(f"TMDb no encontró película para {imdb_id}", level=xbmc.LOGWARNING)
    except Exception as e:
        log(f"Error mapeando IMDb ID en TMDb: {e}", level=xbmc.LOGWARNING)
    return None


def get_tmdb_stinger_count(imdb_id):
    """
    Cuenta los tramos con stinger según TMDB (0-2): mitad (179431) y/o final (179430).
    Devuelve None si no hay API key o no se pudo resolver (la fila se oculta).
    """
    api_key = get_tmdb_api_key()
    if not api_key:
        # Las escenas post-créditos dependen de TMDb: sin clave de API no hay dato.
        log("Sin clave de API de TMDb: no se pueden consultar las escenas "
            "post-créditos. Configúrala en los ajustes del addon, pestaña «API».",
            level=xbmc.LOGWARNING)
        return None
    if imdb_id in _tmdb_stinger_cache:
        return _tmdb_stinger_cache[imdb_id]
    count = None
    try:
        tmdb_id = get_tmdb_movie_id(imdb_id, api_key)
        if tmdb_id:
            r = requests.get(
                f'https://api.themoviedb.org/3/movie/{tmdb_id}/keywords',
                params={'api_key': api_key},
                timeout=10
            )
            if r.status_code == 200:
                kw_ids = {k.get('id') for k in r.json().get('keywords', [])}
                count = (TMDB_KEYWORD_MID in kw_ids) + (TMDB_KEYWORD_POST in kw_ids)
            else:
                log(f"TMDb keywords devolvió código {r.status_code} para {tmdb_id}", level=xbmc.LOGWARNING)
    except Exception as e:
        log(f"Error consultando keywords de TMDb: {e}", level=xbmc.LOGWARNING)
    _tmdb_stinger_cache[imdb_id] = count
    return count


def get_tmdb_stinger_info(imdb_id):
    """
    Construye el dict stinger_info para el overlay desde TMDB.
    Solo devuelve datos si hay al menos un tramo con stinger; si no hay
    (o no hay API key / falló la consulta) devuelve None y la fila se oculta.
    """
    count = get_tmdb_stinger_count(imdb_id)
    if not count:
        return None
    return {
        'has_stinger': True,
        'stinger_text': str(count),
        'stinger_color': "FF00E5FF"
    }


# ---------------------------------------------------------------------------
# Look up the IMDb ID by title (live TV / PVR recordings)
# ---------------------------------------------------------------------------
# Programmes played from the PVR (e.g. Tvheadend) have no IMDb ID. When the user enables it, the title
# of the EPG is searched on TMDb and the IMDb ID is read from /external_ids.
# Only exact (or, with the exact year, almost exact) title matches are accepted, to never show the guide of another film.
LIVE_LOOKUP_MAX_ENTRIES = 300
LIVE_LOOKUP_NOT_FOUND_TTL = 12 * 3600   # a title not found is not searched again for 12 h
_live_lookup_cache = None


def _live_lookup_cache_path():
    try:
        profile = xbmcvfs.translatePath(ADDON.getAddonInfo('profile'))
        if not xbmcvfs.exists(profile):
            xbmcvfs.mkdirs(profile)
        return profile.rstrip('/\\') + '/live_lookup_cache.json'
    except Exception:
        return None


def _get_live_lookup_cache():
    """Persistent cache: key -> {'id': 'tt...' or '', 'kind': 'movie'/'tv', 'ts': epoch}."""
    global _live_lookup_cache
    if _live_lookup_cache is None:
        _live_lookup_cache = {}
        path = _live_lookup_cache_path()
        if path:
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    _live_lookup_cache = data
            except Exception:
                pass
    return _live_lookup_cache


def _save_live_lookup_cache():
    cache = _get_live_lookup_cache()
    if len(cache) > LIVE_LOOKUP_MAX_ENTRIES:
        # The oldest entries are dropped
        for key, _ in sorted(cache.items(), key=lambda kv: kv[1].get('ts', 0))[:len(cache) - LIVE_LOOKUP_MAX_ENTRIES]:
            cache.pop(key, None)
    path = _live_lookup_cache_path()
    if path:
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(cache, f)
        except Exception as e:
            log(f"No se pudo guardar la caché de búsquedas de TV: {e}", level=xbmc.LOGWARNING)


def _normalize_title(text):
    """Lower case, without accents and punctuation, to compare titles."""
    text = unicodedata.normalize('NFKD', text or '')
    text = ''.join(c for c in text if not unicodedata.combining(c)).lower()
    return re.sub(r'[^a-z0-9]+', ' ', text).strip()


# Some EPGs (e.g. mujtvprogram.cz with ČSFD data) append the rating to the title, "Title (71%)"
_RATING_SUFFIX = re.compile(r'(\s*\(\s*\d{1,3}\s*%\s*\))+\s*$')
# First line of the description of those EPGs: "2015 - film", "S5E10 - 2012 - seriál", "zprávy", "sport"...
_EPG_KIND_MOVIE = ('film',)
_EPG_KIND_TV = ('serial',)
_EPG_KIND_SKIP = ('zpravy', 'zabava', 'sport', 'pocasi', 'hudba', 'soutez', 'magazin', 'publicistika')


def clean_epg_title(title):
    """Remove the rating "(71%)" that some EPGs append to the title."""
    return _RATING_SUFFIX.sub('', title or '').strip()


def parse_epg_info(title, plot=''):
    """
    Interpret the title and the description of the EPG.
    :return: dict with 'title' (cleaned), 'kind' ('movie', 'tv', 'skip' or None when unknown), 'year' and 'season' / 'episode'
    """
    info = {'title': clean_epg_title(title), 'kind': None, 'year': '', 'season': None, 'episode': None}
    lines = (plot or '').strip().splitlines()
    first = lines[0].strip() if lines else ''
    # The data line is short: "S5E10 - 2012 - seriál". A normal sentence of the description does not count
    if not first or len(first) > 40 or '.' in first:
        return info
    parts = [p.strip() for p in first.split(' - ')]
    word = _normalize_title(parts[-1])
    if word in _EPG_KIND_MOVIE:
        info['kind'] = 'movie'
    elif word in _EPG_KIND_TV:
        info['kind'] = 'tv'
    elif word in _EPG_KIND_SKIP:
        info['kind'] = 'skip'
    year = re.search(r'\b(19|20)\d{2}\b', first)
    if year and len(parts) > 1:
        info['year'] = year.group(0)
    se = re.search(r'\bS(\d+)E(\d+)\b', first)
    if se:
        info['season'], info['episode'] = int(se.group(1)), int(se.group(2))
    else:
        ep = re.search(r'^E(\d+)\b', first)
        if ep:
            info['episode'] = int(ep.group(1))
    return info


def _tmdb_get(path, api_key, params):
    headers = {}
    params = dict(params)
    if len(api_key) > 40:
        headers['Authorization'] = f'Bearer {api_key}'   # the "API Read Access Token" of TMDb
    else:
        params['api_key'] = api_key
    r = requests.get(f'https://api.themoviedb.org/3{path}', params=params, headers=headers, timeout=8)
    r.raise_for_status()
    return r.json()


def _tmdb_search_exact(kind, title, year, language, api_key):
    """Search on TMDb and return the id of the result whose title matches exactly, or None."""
    wanted = _normalize_title(title)
    name_keys = ('name', 'original_name') if kind == 'tv' else ('title', 'original_title')
    seen = []   # what TMDb returned, for the log when nothing matches

    def remember(results):
        for r in results[:3]:
            date = (r.get('release_date') or r.get('first_air_date') or '')[:4]
            seen.append(f"{r.get(name_keys[0])} ({date or '?'})")

    def exact_matches(extra):
        params = {'query': title, 'language': language}
        params.update(extra)
        results = _tmdb_get(f'/search/{kind}', api_key, params).get('results') or []
        remember(results)
        return [r for r in results if wanted in [_normalize_title(r.get(k)) for k in name_keys]]

    if year and kind == 'movie':
        params = {'query': title, 'language': language, 'year': year}
        results = _tmdb_get('/search/movie', api_key, params).get('results') or []
        remember(results)
        results = [r for r in results if (r.get('release_date') or '')[:4] == year]
        for r in results:
            if wanted in [_normalize_title(r.get(k)) for k in name_keys]:
                return r['id']
        # With the exact year an almost equal title is accepted ("II" / "2", a different subtitle...)
        best, best_ratio = None, 0.0
        for r in results:
            ratio = max(difflib.SequenceMatcher(None, wanted, _normalize_title(r.get(k))).ratio() for k in name_keys)
            if ratio > best_ratio:
                best, best_ratio = r, ratio
        if best and best_ratio >= 0.88:
            return best['id']
    matches = exact_matches({})
    # Movies without a reliable year: only when there is no doubt (a single title with that name). For tv shows the first one
    if len(matches) == 1 or (matches and kind == 'tv'):
        return matches[0]['id']
    log(f"TMDb {kind}/{language}: no match for «{title}» ({year or 'no year'}), "
        f"it returned: {', '.join(seen) or 'nothing'}")
    return None


def _lookup_languages():
    """
    Languages used to search on TMDb: the one of the setting (default: the language of Kodi) and English as a
    fallback. TMDb returns the titles in the requested language, so the Czech title of the EPG only matches
    a Czech search, and an original (English) title of the EPG only matches the English one.
    """
    configured = (read_setting('live_tv_language') or '').strip()
    # 'auto' is the non-empty value of the "Same as Kodi" entry (an empty <option> value crashes Kodi)
    if not configured or configured.lower() == 'auto':
        configured = _kodi_language()
    languages = [configured]
    if configured.lower() not in ('en', 'en-us'):
        languages.append('en-US')
    return languages


def _kodi_language():
    try:
        return xbmc.getLanguage(xbmc.ISO_639_1) or 'en'
    except Exception:
        return 'en'


def find_imdb_id_by_title(title, year='', series_title='', kind=None):
    """
    Look up the IMDb ID of a programme from its EPG title (via TMDb).
    :param title: title of the programme (EPG)
    :param year: year (can be empty)
    :param series_title: title of the series, when the EPG gives it (then only tv shows are searched)
    :param kind: 'movie' or 'tv' when the EPG says so (then only that type is searched); None when unknown
    :return: (imdb_id, 'movie' | 'tv'), or (None, None) when not found or TMDb cannot be queried
    """
    api_key = get_tmdb_api_key()
    if not api_key:
        log("Sin clave de API de TMDb: no se puede buscar el ID de IMDb por título. "
            "Configúrala en los ajustes del addon, pestaña «API».", level=xbmc.LOGWARNING)
        return None, None
    title, series_title = clean_epg_title(title), clean_epg_title(series_title)
    if kind == 'tv' and not series_title:
        series_title = title
    wanted = series_title or title
    norm = _normalize_title(wanted)
    if not norm:
        return None, None
    kinds = ('tv',) if series_title else ((kind,) if kind in ('movie', 'tv') else ('movie', 'tv'))
    languages = _lookup_languages()
    key = f"{'+'.join(kinds)}|{norm}|{'' if series_title else (year or '')}|{languages[0]}"
    cache = _get_live_lookup_cache()
    entry = cache.get(key)
    if entry:
        if entry.get('id'):
            return entry['id'], entry.get('kind')
        if time.time() - entry.get('ts', 0) < LIVE_LOOKUP_NOT_FOUND_TTL:
            return None, None
    imdb_id, kind = None, None
    try:
        # Language first (the Czech search is the likely one), then the type
        for language in languages:
            for search_kind in kinds:
                tmdb_id = _tmdb_search_exact(search_kind, wanted, year, language, api_key)
                if not tmdb_id:
                    continue
                found = (_tmdb_get(f'/{search_kind}/{tmdb_id}/external_ids', api_key, {}).get('imdb_id') or '')
                if found.startswith('tt'):
                    imdb_id, kind = found, search_kind
                    break
            if imdb_id:
                break
    except (requests.RequestException, ValueError, KeyError, TypeError) as e:
        # Not cached, it will be retried the next time
        log(f"Error buscando «{wanted}» en TMDb: {e}", level=xbmc.LOGWARNING)
        return None, None
    cache[key] = {'id': imdb_id or '', 'kind': kind or '', 'ts': int(time.time())}
    _save_live_lookup_cache()
    log(f"Búsqueda por título «{wanted}» ({year or 'sin año'}): {imdb_id or 'no encontrado'}")
    return imdb_id, kind


def severity_to_class(level):
    """Convierte el nivel de severidad de IMDb a la clase visual interna."""
    mapping = {
        "none":     (get_string("none"),  "noneVotes"),
        "mild":     (get_string("mild"),  "mildVotes"),
        "moderate": (get_string("moderate"), "moderateVotes"),
        "severe":   (get_string("severe"),   "severeVotes"),
    }
    return mapping.get(level, (get_string("none"), "noneVotes"))


def format_votes(n):
    """Formatea el número de votos de forma compacta: 1200 -> 1.2k, 3253614 -> 3.3M."""
    try:
        n = int(n)
    except Exception:
        return ""
    if n >= 1_000_000:
        return ("%.1fM" % (n / 1_000_000.0)).replace(".0M", "M")
    if n >= 1_000:
        return ("%.1fk" % (n / 1_000.0)).replace(".0k", "k")
    return str(n)


def format_runtime(seconds):
    """Formatea la duración: 8160 -> '2h 16min'."""
    try:
        total = int(seconds)
    except Exception:
        return ""
    if total <= 0:
        return ""
    minutes = total // 60
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes:02d}min"
    return f"{minutes}min"


# IMDb devuelve los géneros en inglés; los traducimos al español si el idioma de Kodi lo es.
_GENRES_ES = {
    "Action": "Acción", "Adult": "Adultos", "Adventure": "Aventura", "Animation": "Animación",
    "Biography": "Biografía", "Comedy": "Comedia", "Crime": "Crimen", "Documentary": "Documental",
    "Drama": "Drama", "Family": "Familia", "Fantasy": "Fantasía", "Film-Noir": "Cine negro",
    "Game-Show": "Concurso", "History": "Historia", "Horror": "Terror", "Music": "Música",
    "Musical": "Musical", "Mystery": "Misterio", "News": "Noticias", "Reality-TV": "Reality show",
    "Romance": "Romance", "Sci-Fi": "Ciencia ficción", "Short": "Cortometraje", "Sport": "Deporte",
    "Talk-Show": "Tertulia", "Thriller": "Suspense", "War": "Bélica", "Western": "Western",
}


def translate_genres(genres):
    """Traduce la lista de géneros de IMDb al idioma actual de Kodi (español o inglés)."""
    if not genres:
        return []
    try:
        lang = (xbmc.getLanguage(xbmc.ISO_639_1) or 'en').lower()
    except Exception:
        lang = 'en'
    if lang.startswith('es'):
        return [_GENRES_ES.get(g, g) for g in genres]
    return list(genres)


def get_bool_setting(setting_id, default=True):
    """Lee un ajuste booleano del addon ('true'/'false')."""
    try:
        val = read_setting(setting_id)
    except Exception:
        return default
    if val is None or val == '':
        return default
    return str(val).strip().lower() in ('true', '1', 'yes', 'on')

# api.graphql.imdb.com answers 403 to some networks, while caching.graphql.imdb.com (the endpoint of the imdb.com
# web app, it wants the x-imdb-client-name header) answers the same query, so both are tried, in this order.
IMDB_GRAPHQL_URLS = ('https://caching.graphql.imdb.com/', 'https://api.graphql.imdb.com/')


def imdb_graphql_post(query, headers, timeout=12):
    """
    POST a GraphQL query to IMDb and return the response of the first endpoint that answers 200,
    otherwise the last response; if no endpoint could be reached the last exception is raised.
    """
    headers = dict(headers, **{'x-imdb-client-name': 'imdb-web-next'})
    response, error = None, None
    for url in IMDB_GRAPHQL_URLS:
        try:
            response = requests.post(url, json={'query': query}, headers=headers, timeout=timeout)
        except requests.RequestException as e:
            error = e
            log(f"IMDb GraphQL {url}: {e}", level=xbmc.LOGWARNING)
            continue
        if response.status_code == 200:
            return response
        log(f"IMDb GraphQL {url} respondió con código {response.status_code}", level=xbmc.LOGWARNING)
    if response is None and error is not None:
        raise error
    return response


def get_episode_imdb_id(series_id, season, episode):
    """Resuelve el IMDb ID específico de un episodio usando la API de GraphQL de IMDb."""
    try:
        query = """
        query {
          title(id: "%s") {
            episodes {
              episodes(filter: {includeSeasons: ["%s"]}, first: 250) {
                edges {
                  node {
                    id
                    series {
                      displayableEpisodeNumber {
                        episodeNumber {
                          episodeNumber
                        }
                      }
                    }
                  }
                }
              }
            }
          }
        }
        """ % (series_id, season)
        
        headers = {
            'Content-Type': 'application/json',
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36',
            'Referer': 'https://www.imdb.com/',
            'Origin': 'https://www.imdb.com',
            'Accept': '*/*',
            'Accept-Language': 'en-US,en;q=0.9,es;q=0.8'
        }
        r = imdb_graphql_post(query, headers)
        if r.status_code != 200:
            log(f"IMDb GraphQL devolvió código {r.status_code} al buscar episodios", level=xbmc.LOGWARNING)
            return None
            
        data = r.json()
        edges = data.get('data', {}).get('title', {}).get('episodes', {}).get('episodes', {}).get('edges', [])
        
        for edge in edges:
            node = edge.get('node', {})
            ep_num_str = node.get('series', {}).get('displayableEpisodeNumber', {}).get('episodeNumber', {}).get('episodeNumber')
            if ep_num_str and int(ep_num_str) == int(episode):
                ep_id = node.get('id', '')
                if ep_id.startswith('tt'):
                    return ep_id
                    
        log(f"Episodio S{season:02d}E{episode:02d} no encontrado en la respuesta de GraphQL", level=xbmc.LOGWARNING)
    except Exception as e:
        log(f"Error buscando ID de episodio en GraphQL: {e}", level=xbmc.LOGWARNING)
    return None

def empty_guide():
    """Guía de 5 filas marcadas como sin información (distinto de votado 'ninguna')."""
    return [{
        'category': get_string(cat_key),
        'raw_category': cat_key,
        'severity_text': get_string('no_data'),
        'severity_class': 'noneVotes',
        'item_list': [],
        'is_default': True
    } for cat_key in CATEGORY_ORDER]


def is_empty_guide(guide):
    """True si la guía no trae información real (todas las filas por defecto)."""
    return not guide or all(item.get('is_default') for item in guide)


def get_parental_guide(imdb_id, progress_dialog=None, silent=False, media_type=None):
    """
    Obtiene la guía parental directamente de IMDb usando la API de GraphQL.
    Devuelve (title, parental_guide_list, stinger_info, meta) o (None, None, None, None) en caso de error.
    meta = { 'rating': float|None, 'votes': int|None, 'certificate': str|None }
    """
    if not imdb_id or not imdb_id.startswith('tt') or not imdb_id[2:].isdigit():
        log(f"ID de IMDb inválido: {imdb_id}", level=xbmc.LOGERROR)
        if not silent:
            xbmcgui.Dialog().ok(get_string("error_title"), get_string("error_format"))
        return None, None, None, None

    if progress_dialog:
        progress_dialog.update(20, get_string("connecting"))

    try:
        query = """
        query {
          title(id: "%s") {
            id
            titleText {
              text
            }
            ratingsSummary {
              aggregateRating
              voteCount
            }
            certificate {
              rating
            }
            releaseYear {
              year
            }
            runtime {
              seconds
            }
            genres {
              genres {
                text
              }
            }
            parentsGuide {
              categories {
                category {
                  id
                  text
                }
                severity {
                  id
                }
              }
            }
          }
        }
        """ % imdb_id

        headers = {
            'Content-Type': 'application/json',
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36',
            'Referer': 'https://www.imdb.com/',
            'Origin': 'https://www.imdb.com',
            'Accept': '*/*',
            'Accept-Language': 'en-US,en;q=0.9,es;q=0.8'
        }
        
        log(f"Consultando IMDb GraphQL para la guía parental y post-créditos: {imdb_id}")
        r = imdb_graphql_post(query, headers)

        if r.status_code != 200:
            log(f"IMDb GraphQL respondió con código {r.status_code}", level=xbmc.LOGWARNING)
            return imdb_id, None, None, None

        data = r.json()
        title_data = data.get("data", {}).get("title")
        if not title_data:
            log(f"No hay datos de título en GraphQL para ID: {imdb_id}")
            return imdb_id, None, None, None

        movie_title = title_data.get("titleText", {}).get("text", imdb_id)
        parents_guide = title_data.get("parentsGuide")

        # Rating + votos + clasificación por edades (certificado IMDb)
        ratings_summary = title_data.get("ratingsSummary") or {}
        genres = []
        try:
            for g in ((title_data.get("genres") or {}).get("genres") or []):
                if g and g.get("text"):
                    genres.append(g["text"])
        except Exception:
            genres = []
        meta = {
            'rating': ratings_summary.get("aggregateRating"),
            'votes': ratings_summary.get("voteCount"),
            'certificate': (title_data.get("certificate") or {}).get("rating"),
            'year': (title_data.get("releaseYear") or {}).get("year"),
            'runtime': (title_data.get("runtime") or {}).get("seconds"),
            'genres': genres,
        }

        # Post-créditos: solo desde TMDB (número de tramos 0-2). Sin key -> None (sin fila).
        stinger_info = get_tmdb_stinger_info(imdb_id)

        if not parents_guide:
            log(f"No hay guía parental en GraphQL para ID: {imdb_id}")
            return movie_title, empty_guide(), stinger_info, meta

        categories = parents_guide.get("categories", [])
        if not categories:
            log(f"No hay categorías de guía parental en GraphQL para ID: {imdb_id}")
            return movie_title, empty_guide(), stinger_info, meta

    except Exception as err:
        log(f"Error al conectar con IMDb GraphQL: {err}", level=xbmc.LOGERROR)
        if not silent:
            xbmcgui.Dialog().ok(get_string("error_title"), get_string("error_connect").format(error=err))
        return None, None, None, None

    if progress_dialog:
        progress_dialog.update(70, get_string("processing"))

    # Map GraphQL category IDs to our internal category keys
    # GraphQL category IDs: NUDITY, VIOLENCE, PROFANITY, ALCOHOL, FRIGHTENING
    graphql_cat_map = {
        "NUDITY": "SEXUAL_CONTENT",
        "VIOLENCE": "VIOLENCE",
        "PROFANITY": "PROFANITY",
        "ALCOHOL": "ALCOHOL_DRUGS",
        "FRIGHTENING": "FRIGHTENING_INTENSE_SCENES"
    }

    # Indexar por categoría interna
    entries_by_cat = {}
    for cat_item in categories:
        g_cat_id = cat_item.get("category", {}).get("id")
        internal_key = graphql_cat_map.get(g_cat_id)
        if internal_key:
            entries_by_cat[internal_key] = cat_item

    parental_guide = []
    for cat_key in CATEGORY_ORDER:
        cat_label = get_string(cat_key)
        entry = entries_by_cat.get(cat_key)

        if entry and entry.get("severity"):
            # GraphQL severity.id can be: noneVotes, mildVotes, moderateVotes, severeVotes
            sev_id = entry["severity"].get("id", "noneVotes")
            # Map severity.id back to clean level: none, mild, moderate, severe
            level = sev_id.replace("Votes", "")
            sev_text, sev_class = severity_to_class(level)
        else:
            # Sin entrada o sin severidad: no hay información (distinto de votado "ninguna")
            sev_text, sev_class = get_string("no_data"), "noneVotes"

        parental_guide.append({
            'category':      cat_label,
            'raw_category':  cat_key,
            'severity_text': sev_text,
            'severity_class': sev_class,
            'item_list':     [],
            'is_default':    False
        })

    if progress_dialog:
        progress_dialog.update(95, get_string("finalizing"))

    return movie_title, parental_guide, stinger_info, meta


def process_id(imdb_id):
    """Lógica de carga y visualización formateada para búsqueda manual."""
    log(f"Procesando ID manualmente: {imdb_id}")

    pDialog = xbmcgui.DialogProgress()
    pDialog.create(get_string("title"), get_string("connecting"))

    res = get_parental_guide(imdb_id, pDialog)
    if res and len(res) == 4:
        movie_title, guide, stinger_info, meta = res
    elif res and len(res) == 3:
        movie_title, guide, stinger_info = res
        meta = {}
    elif res and len(res) == 2:
        movie_title, guide = res
        stinger_info = None
        meta = {}
    else:
        movie_title, guide, stinger_info, meta = None, None, None, {}

    if not pDialog.iscanceled():
        pDialog.update(100, get_string("finalizing"))
        pDialog.close()

    if movie_title is not None and guide is not None:
        if guide:
            text = ""
            if get_bool_setting('show_rating', True) and meta.get('rating'):
                votes_txt = (" / " + format_votes(meta.get('votes'))) if meta.get('votes') else ""
                text += f"[B]{get_string('rating')}:[/B] [COLOR=FFD24A]{meta['rating']}{votes_txt}[/COLOR]\n"
            if get_bool_setting('show_certificate', True) and meta.get('certificate'):
                text += f"[B]{get_string('rated')}:[/B] [COLOR=4AC1FF]{meta['certificate']}[/COLOR]\n"
            if (get_bool_setting('show_rating', True) and meta.get('rating')) or (get_bool_setting('show_certificate', True) and meta.get('certificate')):
                text += "\n"

            for item in guide:
                visual_info = SEVERITY_VISUALS.get(item['severity_class'], {'color': 'white', 'char': ' '})
                color = visual_info['color']
                text += f"{visual_info['char']} [B]{item['category']}:[/B] [COLOR={color}]{item['severity_text']}[/COLOR]\n\n"

            if stinger_info and stinger_info.get('stinger_text') and get_bool_setting('show_post_credits', True):
                c_name = 'cyan' if stinger_info.get('has_stinger') else 'grey'
                text += f"[B]{get_string('post_credits')}:[/B] [COLOR={c_name}]{stinger_info['stinger_text']}[/COLOR]\n"

            xbmcgui.Dialog().textviewer(f"{get_string('title')}: {movie_title}", text)
        else:
            xbmcgui.Dialog().ok(get_string("no_results_title"), get_string("no_results_body").format(title=movie_title))


def main():
    while True:
        kb = xbmc.Keyboard('', get_string("keyboard_prompt"))
        kb.doModal()
        if kb.isConfirmed() and kb.getText():
            process_id(kb.getText().strip())
            break
        else:
            break


if __name__ == '__main__':
    main()