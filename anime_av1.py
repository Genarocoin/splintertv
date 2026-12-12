"""
Scraper standalone para AnimeAV1.
Usa aiohttp + BeautifulSoup (sin Playwright, sin ani-scrapy).
Compatible con Termux y Render.
"""
import re
import json
from datetime import datetime
from urllib.parse import urljoin
from bs4 import BeautifulSoup
import aiohttp

BASE_URL = "https://animeav1.com"
CDN_URL = "https://cdn.animeav1.com"

# Headers de navegador real para evitar bloqueo por Cloudflare
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/131.0.0.0 Safari/537.36"),
    "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
               "image/avif,image/webp,*/*;q=0.8"),
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "same-origin",
    "Sec-Fetch-User": "?1",
    "Cache-Control": "max-age=0",
}

BRACE_OR_STRING = re.compile(r'"(?:[^"\\]|\\.)*"|[{}]')
MEDIA_KEY = re.compile(r'"(?:[^"\\]|\\.)*"|([A-Za-z_$][\w$]*)(?=\s*:)')


def _quote_key(m):
    k = m.group(1)
    return f'"{k}"' if k else m.group()


def _balanced(text, start, o, c):
    depth, i = 0, start
    while i < len(text):
        if text[i] == o:
            depth += 1
        elif text[i] == c:
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
        i += 1
    return None


def _extract_object(text, start):
    depth, obj_start = 0, -1
    for m in BRACE_OR_STRING.finditer(text, start):
        t = m.group()
        if t == "{":
            if depth == 0:
                obj_start = m.start()
            depth += 1
        elif t == "}" and depth > 0:
            depth -= 1
            if depth == 0:
                return text[obj_start:m.end()]
    return None


def _script(html, marker):
    soup = BeautifulSoup(html, "lxml")
    for s in soup.find_all("script"):
        c = str(s)
        if "__sveltekit_" in c and marker in c:
            return c[8:-9]
    return None


def _media_data(html):
    sc = _script(html, "media:")
    if not sc:
        return None
    pos = sc.find("media:")
    if pos == -1:
        return None
    obj = _extract_object(sc, pos + 6)
    if not obj:
        return None
    try:
        return json.loads(MEDIA_KEY.sub(_quote_key, obj))
    except json.JSONDecodeError:
        return None


def _audio_sections(sc, field):
    if not sc:
        return {}
    pos = sc.find(field + ":")
    if pos == -1:
        return {}
    i = pos + len(field) + 1
    while i < len(sc) and sc[i] != "{":
        i += 1
    if i >= len(sc):
        return {}
    obj = _balanced(sc, i, "{", "}")
    if not obj:
        return {}
    out = {}
    for m in re.finditer(r'([A-Za-z][A-Za-z0-9_]{1,9})\s*:\s*\[', obj):
        key = m.group(1).upper()
        arr = _balanced(obj, m.end() - 1, "[", "]")
        if not arr:
            continue
        pairs = re.findall(r'server:\s*"([^"]+)",\s*url:\s*"([^"]+)"', arr)
        if pairs:
            out.setdefault(key, []).extend({"server": s, "url": u} for s, u in pairs)
    return out


class SearchAnimeInfo:
    def __init__(self, id, title, type, poster):
        self.id = id
        self.title = title
        self.type = type
        self.poster = poster


class EpisodeInfo:
    def __init__(self, number, anime_id="", image_preview=None):
        self.number = number
        self.episode_number = number  # compatibilidad
        self.anime_id = anime_id
        self.image_preview = image_preview


class RelatedInfo:
    def __init__(self, id, title, type):
        self.id = id
        self.title = title
        self.type = type


class AnimeInfo:
    def __init__(self, id, title, poster, description, is_finished,
                 genres, related_info, episodes, next_episode_date=None):
        self.id = id
        self.title = title
        self.poster = poster
        self.description = description
        self.is_finished = is_finished
        self.genres = genres
        self.related_info = related_info
        self.episodes = episodes
        self.next_episode_date = next_episode_date


class DownloadLinkInfo:
    def __init__(self, server, url):
        self.server = server
        self.url = url


class EpisodeDownloadInfo:
    def __init__(self, episode_number, download_links):
        self.episode_number = episode_number
        self.download_links = download_links


class AnimeAV1Parser:
    """Parser estático reutilizable."""

    @staticmethod
    def parse_search_results(html: str) -> list:
        soup = BeautifulSoup(html, "lxml")
        results = []
        for article in soup.select("article"):
            try:
                link_element = article.select_one("a[href^='/media/']")
                if not link_element:
                    continue
                href = str(link_element.get("href", ""))
                if not href:
                    continue
                anime_id = href.split("/media/")[-1]
                title_element = article.select_one("h3")
                title = title_element.text.strip() if title_element else ""
                img_element = article.select_one("figure img")
                poster = str(img_element.get("src", "")).strip() if img_element else ""
                type_element = article.select_one("div.rounded.bg-line")
                type_text = type_element.text.strip() if type_element else "TV Anime"
                if anime_id and title:
                    results.append(SearchAnimeInfo(
                        id=anime_id, title=title, type=type_text, poster=poster))
            except Exception:
                continue
        return results

    @staticmethod
    def parse_total_pages(html: str) -> int:
        soup = BeautifulSoup(html, "lxml")
        pagination_div = soup.select_one(
            "section.col-span-full div.flex.flex-wrap.gap-2")
        if not pagination_div:
            return 1
        pagination = pagination_div.select("a.btn")
        if len(pagination) >= 2:
            page_text = pagination[-2].text.strip()
            if page_text.isdigit():
                return int(page_text)
        return 1


class AnimeAV1Scraper:
    """Scraper HTTP puro para AnimeAV1 (sin Playwright)."""

    def __init__(self):
        self.http = None

    async def __aenter__(self):
        self.http = aiohttp.ClientSession(
            headers=HEADERS,
            timeout=aiohttp.ClientTimeout(total=45, connect=20, sock_read=30),
        )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.http:
            await self.http.close()

    async def _get_text(self, path: str, params: dict | None = None) -> str:
        url = urljoin(BASE_URL + "/", path)
        async with self.http.get(url, params=params) as resp:
            if resp.status == 403:
                raise aiohttp.ClientResponseError(
                    resp.request_info, resp.history, status=403,
                    message="AnimeAV1 bloqueó la conexión (403). "
                            "Probablemente IP de datacenter.")
            if resp.status == 503:
                raise aiohttp.ClientResponseError(
                    resp.request_info, resp.history, status=503,
                    message="AnimeAV1 en mantenimiento o con challenge de Cloudflare.")
            resp.raise_for_status()
            return await resp.text()

    async def search_anime(self, query: str, page: int = 1):
        html = await self._get_text("catalogo", {"search": query, "page": page})
        animes = AnimeAV1Parser.parse_search_results(html)
        total_pages = AnimeAV1Parser.parse_total_pages(html)
        from types import SimpleNamespace
        return SimpleNamespace(page=page, total_pages=total_pages, animes=animes)

    async def get_anime_info(self, anime_id: str, include_episodes: bool = True):
        html = await self._get_text(f"media/{anime_id}")
        md = _media_data(html)
        if not md:
            raise ValueError(f"No se encontró información para {anime_id}")

        soup = BeautifulSoup(html, "lxml")
        img = soup.select_one("div.relative img.aspect-poster")
        poster = img.get("src", "") if img else f"{CDN_URL}/covers/{md.get('id', '')}.jpg"

        episodes = []
        if include_episodes:
            for ep in (md.get("episodes") or []):
                episodes.append(EpisodeInfo(number=ep.get("number", 0), anime_id=anime_id))

        related = []
        for r in (md.get("relations") or []):
            d = r.get("destination") or {}
            if d.get("slug"):
                type_map = {1: "Prequel", 2: "Secuela", 3: "Paralelo", 4: "Principal"}
                related.append(RelatedInfo(
                    id=d["slug"], title=d.get("title", ""),
                    type=type_map.get(r.get("type", 1), "Relación")))

        genres = [g.get("name", "") for g in (md.get("genres") or [])]

        is_finished = False
        st = soup.select_one("div.flex.flex-wrap.items-center.gap-2.text-sm")
        if st:
            sp = st.find_all("span")
            if sp and sp[-1].get_text(strip=True) == "Finalizado":
                is_finished = True

        return AnimeInfo(
            id=anime_id, title=md.get("title", ""), poster=poster,
            description=md.get("synopsis", ""), is_finished=is_finished,
            genres=genres, related_info=related, episodes=episodes,
            next_episode_date=None,
        )

    async def get_iframe_download_links(self, anime_id: str, episode_number: int):
        html = await self._get_text(f"media/{anime_id}/{episode_number}")
        sc = _script(html, "embeds:") or _script(html, "downloads:")
        embeds = _audio_sections(sc, "embeds") or _audio_sections(sc, "downloads")
        links = []
        for items in embeds.values():
            for it in items:
                links.append(DownloadLinkInfo(server=it["server"], url=it["url"]))
        return EpisodeDownloadInfo(episode_number=episode_number, download_links=links)

    async def get_table_download_links(self, anime_id: str, episode_number: int):
        return await self.get_iframe_download_links(anime_id, episode_number)

    async def get_file_download_link(self, link: DownloadLinkInfo):
        return link.url
