import asyncio
import os
import re
import time
import traceback
from datetime import datetime

from flask import Flask, render_template, request, redirect, jsonify
from bs4 import BeautifulSoup

from anime_av1 import AnimeAV1Scraper

app = Flask(__name__, template_folder="templates", static_folder="static")

DIAS_SEMANA = ["Lunes", "Martes", "Miércoles", "Jueves",
               "Viernes", "Sábado", "Domingo"]

AUDIO_LABELS = {
    "SUB": "Subtitulado", "LAT": "Latino", "LATINO": "Latino",
    "DUAL": "Doblaje", "DUB": "Doblaje", "ESP": "Español",
}

SERVIDORES_EMBEBIBLES = {"MP4Upload", "Voe", "Byse", "Streamtape", "Mega", "Okru"}
SERVIDORES_NO_EMBEBIBLES = {"HLS", "player.zilla-networks.com", "Fembed", "Streamlare"}

COLOR_FONDO = "#1a1a3e"

_cache: dict[str, tuple[float, object]] = {}
CACHE_TTL = 600


def run_async(coro):
    return asyncio.run(coro)


def ep_number(ep) -> int:
    return getattr(ep, "episode_number", None) or getattr(ep, "number", 0)


def _err(e: Exception) -> str:
    """Convierte cualquier excepción en un mensaje legible."""
    tipo = type(e).__name__
    msg = str(e).strip()
    if not msg:
        # asyncio.TimeoutError y algunos errores de aiohttp tienen str() vacío
        msg = {
            "TimeoutError": "Tiempo de espera agotado (el sitio no responde)",
            "ServerTimeoutError": "El servidor no respondió a tiempo",
            "ClientConnectorError": "No se pudo conectar al sitio (¿IP bloqueada?)",
            "ClientSSLError": "Error de SSL/TLS",
            "ClientResponseError": "Respuesta HTTP de error",
        }.get(tipo, f"({tipo} sin mensaje)")
    return f"{tipo}: {msg}"


def _extract_script(html: str, marker: str) -> str | None:
    soup = BeautifulSoup(html, "lxml")
    for script in soup.find_all("script"):
        content = str(script)
        if "__sveltekit_" in content and marker in content:
            return content[8:-9]
    return None


def _balanced(text: str, start: int, open_c: str, close_c: str) -> str | None:
    depth, i = 0, start
    while i < len(text):
        if text[i] == open_c:
            depth += 1
        elif text[i] == close_c:
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
        i += 1
    return None


def _extract_balanced_objects(text: str, start: int) -> list[str]:
    objects = []
    i = start
    while i < len(text):
        if text[i] == "{":
            obj = _balanced(text, i, "{", "}")
            if obj:
                objects.append(obj)
                i += len(obj)
                continue
        i += 1
    return objects


def parse_audio_sections(script: str | None, field: str) -> dict:
    if not script:
        return {}
    pos = script.find(field + ":")
    if pos == -1:
        return {}
    i = pos + len(field) + 1
    while i < len(script) and script[i] != "{":
        i += 1
    if i >= len(script):
        return {}
    obj = _balanced(script, i, "{", "}")
    if not obj:
        return {}
    out: dict[str, list] = {}
    for m in re.finditer(r'([A-Za-z][A-Za-z0-9_]{1,9})\s*:\s*\[', obj):
        key = m.group(1).upper()
        arr = _balanced(obj, m.end() - 1, "[", "]")
        if not arr:
            continue
        pairs = re.findall(r'server:\s*"([^"]+)",\s*url:\s*"([^"]+)"', arr)
        if pairs:
            out.setdefault(key, []).extend({"server": s, "url": u} for s, u in pairs)
    return out


def parse_schedule_items(html: str) -> list:
    script = _extract_script(html, "media:")
    if not script:
        return []
    pos = script.find("media:")
    if pos == -1:
        return []
    i = pos + 6
    while i < len(script) and script[i] != "[":
        i += 1
    if i >= len(script):
        return []
    arr = _balanced(script, i, "[", "]")
    if not arr:
        return []
    objects = _extract_balanced_objects(arr, 0)
    items = []
    for obj in objects:
        m_slug = re.search(r'slug:\s*"([^"]+)"', obj)
        m_id = re.search(r'\bid:\s*(\d+)', obj)
        m_title = re.search(r'title:\s*"([^"]+)"', obj)
        m_type = re.search(r'type:\s*(\d+)', obj)
        m_date = re.search(r'createdAt:\s*"([^"]+)"', obj)
        m_status = re.search(r'status:\s*(\d+)', obj)
        m_poster = (
            re.search(r'poster:\s*"([^"]+)"', obj) or
            re.search(r'image:\s*"([^"]+)"', obj) or
            re.search(r'cover:\s*"([^"]+)"', obj) or
            re.search(r'thumbnail:\s*"([^"]+)"', obj)
        )
        dt = None
        if m_date:
            try:
                dt = datetime.fromisoformat(m_date.group(1).replace("+00:00", ""))
            except ValueError:
                pass
        anime_id = m_slug.group(1) if m_slug else (m_id.group(1) if m_id else None)
        type_map = {1: "TV Anime", 2: "Película", 3: "OVA", 4: "ONA", 5: "Especial"}
        anime_type = type_map.get(int(m_type.group(1)) if m_type else 1, "TV Anime")
        status_map = {1: "Emitido", 2: "Retrasado", 3: "Próximamente"}
        ep_status = status_map.get(int(m_status.group(1)) if m_status else 1, "Emitido")
        poster_url = ""
        if m_poster:
            poster_url = m_poster.group(1)
            if poster_url.startswith("/"):
                poster_url = "https://animeav1.com" + poster_url
        if not poster_url and m_id:
            poster_url = f"https://cdn.animeav1.com/covers/{m_id.group(1)}.jpg"
        if anime_id:
            items.append({
                "id": anime_id,
                "title": m_title.group(1) if m_title else anime_id,
                "poster": poster_url,
                "type": anime_type,
                "date": dt,
                "ep_status": ep_status,
            })
    return items


def parse_latest_anime_from_catalogo(html: str) -> list:
    from anime_av1 import AnimeAV1Parser
    try:
        parsed = AnimeAV1Parser.parse_search_results(html)
        return [{
            "id": a.id, "title": a.title,
            "poster": a.poster or "",
            "type": a.type if isinstance(a.type, str) else getattr(a.type, "value", str(a.type)),
        } for a in parsed]
    except Exception as e:
        print(f"Error parseando catálogo: {_err(e)}")
        return []


def seleccionar_mejor_servidor(servers: list) -> dict | None:
    if not servers:
        return None
    for s in servers:
        if s["server"] in SERVIDORES_EMBEBIBLES:
            return s
    for s in servers:
        if s["server"] not in SERVIDORES_NO_EMBEBIBLES:
            return s
    return servers[0]


# ============================================================
# ENDPOINT DE DIAGNÓSTICO
# ============================================================
@app.route('/debug')
def debug():
    """Prueba la conectividad con AnimeAV1 y muestra el error real."""
    async def test():
        try:
            async with AnimeAV1Scraper() as s:
                html = await s._get_text("catalogo", {"page": 1})
                return {
                    "ok": True,
                    "longitud_html": len(html),
                    "tiene_sveltekit": "__sveltekit_" in html,
                    "primeros_200": html[:200],
                }
        except Exception as e:
            return {
                "ok": False,
                "tipo": type(e).__name__,
                "mensaje": _err(e),
                "traceback": traceback.format_exc(),
            }
    return jsonify(run_async(test()))


# ============================================================
# RUTAS
# ============================================================
@app.route('/')
def index():
    cache_key = "home"
    ahora = datetime.now()
    hoy_str = ahora.strftime("%Y-%m-%d")
    dia_hoy = DIAS_SEMANA[ahora.weekday()]

    if cache_key in _cache and time.time() - _cache[cache_key][0] < CACHE_TTL:
        emitidos_hoy, programados_hoy, fallback = _cache[cache_key][1]
        error = None
    else:
        emitidos_hoy, programados_hoy, fallback = [], [], []
        error = None

        async def fetch():
            nonlocal emitidos_hoy, programados_hoy, fallback
            async with AnimeAV1Scraper() as scraper:
                html = await scraper._get_text("horario")
                items = parse_schedule_items(html)
                for it in items:
                    if not it["date"]:
                        continue
                    if it["date"].strftime("%Y-%m-%d") == hoy_str:
                        emitidos_hoy.append(it)
                    elif DIAS_SEMANA[it["date"].weekday()] == dia_hoy:
                        programados_hoy.append(it)
                emitidos_hoy.sort(key=lambda x: x["date"], reverse=True)
                programados_hoy.sort(key=lambda x: x["date"], reverse=True)
                if not emitidos_hoy and not programados_hoy:
                    html_cat = await scraper._get_text("catalogo", {"page": 1})
                    fallback = parse_latest_anime_from_catalogo(html_cat)[:16]

        try:
            run_async(fetch())
            _cache[cache_key] = (time.time(), (emitidos_hoy, programados_hoy, fallback))
        except Exception as e:
            error = f"Error al cargar inicio: {_err(e)}"
            traceback.print_exc()

    return render_template('index.html',
                           emitidos_hoy=emitidos_hoy,
                           programados_hoy=programados_hoy,
                           fallback=fallback,
                           dia_hoy=dia_hoy,
                           fecha_hoy=ahora.strftime('%d/%m/%Y'),
                           error=error,
                           color_fondo=COLOR_FONDO)


@app.route('/catalogo')
def catalogo():
    q = request.args.get('q', '').strip()
    status = request.args.get('status', '').strip()
    try:
        page = max(1, int(request.args.get('page', 1) or 1))
    except ValueError:
        page = 1

    cache_key = f"cat:{q}:{status}:{page}"

    if cache_key in _cache and time.time() - _cache[cache_key][0] < CACHE_TTL:
        animes, total_pages = _cache[cache_key][1]
        error = None
    else:
        animes, total_pages, error = [], page, None

        async def fetch():
            nonlocal total_pages
            async with AnimeAV1Scraper() as scraper:
                from anime_av1 import AnimeAV1Parser
                if not q:
                    params = {"page": page}
                    if status:
                        params["status"] = status
                    html = await scraper._get_text("catalogo", params)
                    parsed = AnimeAV1Parser.parse_search_results(html)
                    total_pages = AnimeAV1Parser.parse_total_pages(html)
                    if total_pages <= page and len(parsed) >= 12:
                        total_pages = page + 1
                    for a in parsed:
                        animes.append({
                            'title': a.title, 'id': a.id,
                            'image': a.poster or 'https://via.placeholder.com/180x260?text=Sin+Imagen',
                        })
                else:
                    res = await scraper.search_anime(q, page=page)
                    total_pages = res.total_pages or 1
                    for a in res.animes:
                        animes.append({
                            'title': a.title, 'id': a.id,
                            'image': a.poster or 'https://via.placeholder.com/180x260?text=Sin+Imagen',
                        })

        try:
            run_async(fetch())
            _cache[cache_key] = (time.time(), (animes, total_pages))
        except Exception as e:
            error = f"Error: {_err(e)}"
            traceback.print_exc()

    return render_template('catalogo.html', animes=animes, query=q,
                           status=status, page=page, total_pages=total_pages,
                           error=error, color_fondo=COLOR_FONDO)


@app.route('/horarios')
def horarios():
    cache_key = "horarios"
    ahora = datetime.now()

    if cache_key in _cache and time.time() - _cache[cache_key][0] < CACHE_TTL:
        return render_template('horarios.html', dias=_cache[cache_key][1],
                               hoy=DIAS_SEMANA[ahora.weekday()],
                               hora_local=ahora.strftime('%I:%M %p'),
                               error=None, color_fondo=COLOR_FONDO)

    dias: dict[str, list] = {}
    error = None

    async def fetch():
        async with AnimeAV1Scraper() as s:
            html = await s._get_text("horario")
        for item in parse_schedule_items(html):
            if not item["date"]:
                continue
            nombre = DIAS_SEMANA[item["date"].weekday()]
            dias.setdefault(nombre, []).append(item)
        for lst in dias.values():
            lst.sort(key=lambda x: x["date"])

    try:
        run_async(fetch())
        _cache[cache_key] = (time.time(), dias)
    except Exception as e:
        error = f"No se pudo cargar el horario: {_err(e)}"
        traceback.print_exc()

    return render_template('horarios.html', dias=dias,
                           hoy=DIAS_SEMANA[ahora.weekday()],
                           hora_local=ahora.strftime('%I:%M %p'),
                           error=error, color_fondo=COLOR_FONDO)


@app.route('/ver/<anime_id>')
def ver(anime_id):
    ep_req = request.args.get('ep')
    audio_req = (request.args.get('audio') or '').upper()
    server_req = request.args.get('server')

    ctx = {
        "titulo": anime_id, "poster": "", "descripcion": "", "generos": [],
        "is_finished": False, "next": None, "episodes": [], "related": [],
        "audios": [], "audio": None, "servers": [], "server": None,
        "embed_url": None, "downloads": [], "ep": None, "error": None,
        "iframe_fallido": False, "mensaje_iframe": "",
    }

    async def fetch():
        async with AnimeAV1Scraper() as scraper:
            info = await scraper.get_anime_info(anime_id, include_episodes=True)
            ctx.update({
                "titulo": info.title,
                "poster": info.poster or 'https://via.placeholder.com/180x260?text=Sin+Imagen',
                "descripcion": info.description,
                "generos": info.genres,
                "is_finished": info.is_finished,
                "next": info.next_episode_date,
                "episodes": sorted(ep_number(e) for e in info.episodes),
                "related": [{"id": r.id, "title": r.title, "type": r.type}
                            for r in info.related_info if r.id],
            })
            if not ctx["episodes"]:
                ctx["error"] = "Este anime no tiene episodios publicados."
                return

            try:
                cur = int(ep_req) if ep_req else ctx["episodes"][0]
            except ValueError:
                cur = ctx["episodes"][0]
            if cur not in ctx["episodes"]:
                cur = min(ctx["episodes"], key=lambda n: abs(n - cur))
            ctx["ep"] = cur

            html = await scraper._get_text(f"media/{anime_id}/{cur}")
            script = (_extract_script(html, "downloads:") or
                      _extract_script(html, "embeds:"))
            embeds = parse_audio_sections(script, "embeds")
            downloads = parse_audio_sections(script, "downloads")

            ctx["audios"] = list(embeds.keys()) or list(downloads.keys())
            if not ctx["audios"]:
                ctx["error"] = "No se encontraron enlaces de video."
                return

            ctx["audio"] = audio_req if audio_req in ctx["audios"] else ctx["audios"][0]
            pool = embeds.get(ctx["audio"]) or downloads.get(ctx["audio"]) or []
            ctx["servers"] = [s["server"] for s in pool]

            if server_req:
                chosen = next((s for s in pool if s["server"] == server_req), None)
            else:
                chosen = seleccionar_mejor_servidor(pool)

            if not chosen:
                ctx["error"] = "No hay servidores disponibles."
                return

            ctx["server"] = chosen["server"]
            ctx["embed_url"] = chosen["url"]

            if chosen["server"] in SERVIDORES_NO_EMBEBIBLES:
                ctx["iframe_fallido"] = True
                ctx["mensaje_iframe"] = (
                    f"El servidor {chosen['server']} no permite reproducción "
                    "embebida. Prueba MP4Upload, Voe o Byse."
                )

            ctx["downloads"] = downloads.get(ctx["audio"], [])

    try:
        run_async(fetch())
    except Exception as e:
        ctx["error"] = f"Error: {_err(e)}"
        traceback.print_exc()

    return render_template('ver.html', ctx=ctx, anime_id=anime_id,
                           AUDIO_LABELS=AUDIO_LABELS,
                           SERVIDORES_EMBEBIBLES=SERVIDORES_EMBEBIBLES,
                           color_fondo=COLOR_FONDO)


@app.route('/favoritos')
def favoritos():
    return render_template('favoritos.html', color_fondo=COLOR_FONDO)


def run_server():
    port = int(os.environ.get("PORT", 8000))
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)


if __name__ == '__main__':
    run_server()
