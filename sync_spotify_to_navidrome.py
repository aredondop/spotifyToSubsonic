import argparse
import csv
import hashlib
import os
import random
import re
import time
import unicodedata
from dataclasses import dataclass
from typing import List, Optional, Dict, Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import spotipy
from spotipy.oauth2 import SpotifyOAuth
from rapidfuzz import fuzz
import yaml

# -----------------------------
# Models
# -----------------------------
@dataclass
class Track:
    title: str
    artists: List[str]
    duration_ms: int
    isrc: Optional[str] = None

@dataclass
class NDTrackCandidate:
    id: str
    title: str
    artist: str
    album: str
    duration_ms: int
    bit_rate: Optional[int]
    score_title: int
    score_artist: int

# -----------------------------
# Normalización / utilidades
# -----------------------------
def strip_accents(s: str) -> str:
    if not s:
        return ""
    nfkd = unicodedata.normalize("NFKD", s)
    return "".join(c for c in nfkd if not unicodedata.combining(c))

def simplify_spaces(s: str) -> str:
    return " ".join((s or "").split())

def normalize_quotes(s: str) -> str:
    # Unifica comillas/apóstrofes tipográficos y guiones
    return (s or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"').replace("–", "-").replace("—", "-")

def remove_bracketed(s: str) -> str:
    # Quita contenidos entre () [] {} → "(1)", "(Remastered 2009)", "(Live)", etc.
    return re.sub(r"[\(\[\{][^)\]\}]*[\)\]\}]", " ", s or "")

def keep_alnum_space(s: str) -> str:
    # Deja solo letras/números/espacios (robustece fuzzy)
    return re.sub(r"[^0-9a-zA-Z ]+", " ", s or "")

def normalize_title(t: str) -> str:
    t = normalize_quotes(t)
    t = remove_bracketed(t)
    t = strip_accents(t)
    t = t.lower()
    t = keep_alnum_space(t)
    t = simplify_spaces(t)
    return t.strip()

def normalize_artists(artists: List[str]) -> List[str]:
    out = []
    for a in artists:
        a = normalize_quotes(a)
        a = strip_accents(a)
        a = a.replace(" feat.", " ").replace(" ft.", " ")
        a = keep_alnum_space(a.lower())
        out.append(simplify_spaces(a).strip())
    return out

def best_artist_match(candidate_artist: str, target_artists: List[str]) -> int:
    cand = normalize_artists([candidate_artist])[0] if candidate_artist else ""
    scores = [fuzz.token_set_ratio(cand, ta) for ta in target_artists]
    return max(scores) if scores else 0

def within_duration(a_ms: int, b_ms: int, tolerance_ms: int) -> bool:
    return abs(a_ms - b_ms) <= tolerance_ms

# Sufijos típicos que molesta incluir en la búsqueda dentro de Navidrome
SUFFIX_RE = re.compile(
    r"\s*-\s*(?:"
    r"remaster(?:ed)?(?:\s*\d{2,4})?|"
    r"live|mono|stereo|single(?:\s+version)?|radio\s+edit|radio\s+mix|"
    r"edit|version|mix|extended|acoustic|demo|deluxe|anniversary|reissue|"
    r"remix|club\s+mix|instrumental|karaoke|clean|explicit"
    r")\b.*",
    re.IGNORECASE
)

def title_for_query(title: str) -> str:
    """
    Versión del título ideal para la consulta a search3:
    - sin contenidos entre paréntesis
    - sin sufijos tras ' - ' comunes (remaster, live, edit...)
    - sin espacios dobles
    """
    t = normalize_quotes(title)
    t = remove_bracketed(t)
    t = SUFFIX_RE.sub("", t)
    t = simplify_spaces(t)
    return t

def canonical_key_from_strings(title: str, artist: str, duration_ms: int, bucket_ms: int = 4000) -> str:
    """
    Clave canónica para deduplicar: título normalizado + primer artista normalizado + cubo de duración.
    bucket_ms agrupa pequeñas variaciones de duración (p. ej., fades distintos).
    """
    t = normalize_title(title)  # o title_for_query(title) si quieres ignorar más sufijos aún
    a = normalize_artists([artist])[0] if artist else ""
    d_bucket = int(round((duration_ms or 0) / bucket_ms))
    return f"{t}|{a}|{d_bucket}"

# -----------------------------
# Config
# -----------------------------
def load_config(path="config.yml") -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)

# -----------------------------
# Spotify
# -----------------------------
def get_spotify_tracks(cfg: dict) -> List[Track]:
    sp = spotipy.Spotify(auth_manager=SpotifyOAuth(
        client_id=cfg["spotify"]["client_id"],
        client_secret=cfg["spotify"]["client_secret"],
        redirect_uri=cfg["spotify"]["redirect_uri"],
        scope="playlist-read-private"
    ))
    playlist = cfg["spotify"]["playlist"]
    playlist_id = playlist.rstrip("/").split("/")[-1].split("?")[0] if playlist.startswith("http") else playlist

    tracks: List[Track] = []
    results = sp.playlist_items(playlist_id, additional_types=["track"], limit=100)
    while results:
        for item in results.get("items") or []:
            t = item.get("track")
            if not t:
                continue
            title = t.get("name")
            artists = [a.get("name") for a in t.get("artists") or []]
            duration_ms = t.get("duration_ms") or 0
            isrc = (t.get("external_ids") or {}).get("isrc")
            tracks.append(Track(title=title, artists=artists, duration_ms=duration_ms, isrc=isrc))
        results = sp.next(results) if results.get("next") else None
    return tracks

# -----------------------------
# Subsonic / Navidrome API
# -----------------------------
def md5_hex(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()

def make_subsonic_auth(username: str, password: str) -> Dict[str, str]:
    # Subsonic token auth: token = md5(password + salt)
    salt = "".join(random.choices("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", k=8))
    token = md5_hex(password + salt)
    return {"u": username, "t": token, "s": salt}

class Subsonic:
    def __init__(self, base_url: str, username: str, password: str, client_name: str, api_version: str):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.client_name = client_name
        self.api_version = api_version
        self.common = {"v": self.api_version, "c": self.client_name, "f": "json"}

        # Sesión HTTP con reintentos
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": f"{client_name}/1.0"})
        try:
            retry = Retry(
                total=5,
                backoff_factor=0.4,
                status_forcelist=(429, 500, 502, 503, 504),
                allowed_methods=frozenset(["GET"]),
            )
        except TypeError:
            # fallback para urllib3 antiguos
            retry = Retry(
                total=5,
                backoff_factor=0.4,
                status_forcelist=(429, 500, 502, 503, 504),
                method_whitelist=frozenset(["GET"]),
            )
        adapter = HTTPAdapter(max_retries=retry)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

    def _auth_params(self) -> Dict[str, str]:
        return make_subsonic_auth(self.username, self.password)

    def _get(self, endpoint: str, params: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{self.base_url}/{endpoint}"
        qp = {**self.common, **self._auth_params(), **params}
        r = self.session.get(url, params=qp, timeout=20)
        r.raise_for_status()
        data = r.json()
        if "subsonic-response" not in data or data["subsonic-response"]["status"] != "ok":
            raise RuntimeError(f"Subsonic call failed: {data}")
        return data["subsonic-response"]

    def search_songs(self, query: str, count: int = 100) -> List[Dict[str, Any]]:
        resp = self._get("search3.view", {"query": query, "songCount": count})
        songs = resp.get("searchResult3", {}).get("song", []) or []
        return songs if isinstance(songs, list) else [songs]

    def get_or_create_playlist(self, name: str) -> str:
        resp = self._get("getPlaylists.view", {})
        pls = resp.get("playlists", {}).get("playlist", []) or []
        if isinstance(pls, dict): pls = [pls]
        for p in pls:
            if p.get("name") == name:
                return p["id"]
        self._get("createPlaylist.view", {"name": name})
        resp = self._get("getPlaylists.view", {})
        pls = resp.get("playlists", {}).get("playlist", []) or []
        if isinstance(pls, dict): pls = [pls]
        for p in pls:
            if p.get("name") == name:
                return p["id"]
        raise RuntimeError("No se pudo crear/recuperar la playlist")

    def get_playlist_song_ids(self, playlist_id: str) -> List[str]:
        resp = self._get("getPlaylist.view", {"id": playlist_id})
        entries = resp.get("playlist", {}).get("entry", []) or []
        if isinstance(entries, dict): entries = [entries]
        return [str(e["id"]) for e in entries]

    def get_playlist_entries(self, playlist_id: str) -> List[Dict[str, Any]]:
        resp = self._get("getPlaylist.view", {"id": playlist_id})
        entries = resp.get("playlist", {}).get("entry", []) or []
        return entries if isinstance(entries, list) else [entries]

    def add_to_playlist(self, playlist_id: str, song_ids: List[str]) -> None:
        # updatePlaylist.view con songIdToAdd repetidos
        params = {"playlistId": playlist_id}
        for sid in song_ids:
            params.setdefault("songIdToAdd", []).append(sid)
        self._get("updatePlaylist.view", params)

# -----------------------------
# Búsqueda y ranking
# -----------------------------
_search_cache: Dict[str, List[Dict[str, Any]]] = {}

def cached_search(nd: Subsonic, query: str, count: int) -> List[Dict[str, Any]]:
    key = f"{nd.base_url}|{query}|{count}"
    if key in _search_cache:
        return _search_cache[key]
    res = nd.search_songs(query, count=count)
    _search_cache[key] = res
    return res

def rank_candidates(spotify_track: Track, nd_songs: List[Dict[str, Any]]) -> List[NDTrackCandidate]:
    norm_title = normalize_title(spotify_track.title)
    norm_artists = normalize_artists(spotify_track.artists)
    ranked: List[NDTrackCandidate] = []

    for s in nd_songs:
        title = s.get("title", "") or ""
        artist = s.get("artist", "") or ""
        duration_ms = int(s.get("duration", 0) or 0) * 1000  # Subsonic → segundos
        bitrate = s.get("bitRate")
        try:
            bitrate = int(bitrate) if bitrate is not None else None
        except Exception:
            bitrate = None

        score_title = fuzz.token_set_ratio(normalize_title(title), norm_title)
        score_artist = best_artist_match(artist, norm_artists)

        ranked.append(NDTrackCandidate(
            id=str(s.get("id")),
            title=title,
            artist=artist,
            album=s.get("album", "") or "",
            duration_ms=duration_ms,
            bit_rate=bitrate,
            score_title=score_title,
            score_artist=score_artist
        ))

    # Orden: más score, mayor bitrate, y más cerca en duración
    ranked.sort(key=lambda c: (
        -(c.score_title + c.score_artist),
        -(c.bit_rate or 0),
        abs((c.duration_ms or 0) - spotify_track.duration_ms)
    ))
    return ranked

def select_with_fallback(sp_track: Track, ranked: List[NDTrackCandidate], min_title: int, min_artist: int, dur_tol: int) -> Optional[NDTrackCandidate]:
    # 1) Estricto
    strict = [c for c in ranked if c.score_title >= min_title and c.score_artist >= min_artist and within_duration(c.duration_ms, sp_track.duration_ms, dur_tol)]
    if strict:
        return strict[0]
    # 2) Relajado
    relaxed = [c for c in ranked if c.score_title >= max(min_title-5, 70) and c.score_artist >= max(min_artist-10, 60) and within_duration(c.duration_ms, sp_track.duration_ms, dur_tol*3)]
    if relaxed:
        return relaxed[0]
    # 3) Texto muy fuerte (ignora duración)
    override = [c for c in ranked if c.score_title >= 95 and c.score_artist >= 90]
    if override:
        return override[0]
    return None

# -----------------------------
# CSV logging
# -----------------------------
def append_csv(path: str, row: Dict[str, Any]):
    if not path:
        return
    file_exists = os.path.exists(path)
    with open(path, "a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=row.keys())
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)

# -----------------------------
# Helpers
# -----------------------------
def chunks(lst, n):
    for i in range(0, len(lst), n):
        yield lst[i:i+n]

def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--playlist", help="Override Spotify playlist ID/URL")
    p.add_argument("--limit", type=int, default=0, help="Process only first N tracks")
    p.add_argument("--dry-run", action="store_true", help="Do everything except write to Navidrome")
    p.add_argument("--debug", action="store_true", help="Print top-5 candidates when no match")
    return p.parse_args()

# -----------------------------
# Main
# -----------------------------
def main():
    args = parse_args()
    cfg = load_config()

    # Permite override por CLI
    if args.playlist:
        cfg["spotify"]["playlist"] = args.playlist

    # Defaults por si faltan claves en config.yml
    cfg.setdefault("matching", {})
    cfg["matching"].setdefault("min_title_score", 85)
    cfg["matching"].setdefault("min_artist_score", 80)
    cfg["matching"].setdefault("max_duration_diff_ms", 5000)
    cfg.setdefault("logging", {})
    cfg["logging"].setdefault("not_found_csv", "pendientes.csv")
    cfg["logging"].setdefault("added_csv", "anadidos.csv")

    print("Obteniendo pistas de Spotify…")
    sp_tracks = get_spotify_tracks(cfg)
    if args.limit:
        sp_tracks = sp_tracks[:args.limit]
    print(f"Total en Spotify: {len(sp_tracks)}")

    nd = Subsonic(
        base_url=cfg["navidrome"]["base_url"],
        username=cfg["navidrome"]["username"],
        password=cfg["navidrome"]["password"],
        client_name=cfg["navidrome"]["client_name"],
        api_version=cfg["navidrome"]["api_version"],
    )

    playlist_name = cfg["navidrome"]["target_playlist"]
    print(f"Usando/creando playlist en Navidrome: {playlist_name}")
    pl_id = nd.get_or_create_playlist(playlist_name)

    # Carga entradas existentes para deduplicar por ID y por clave canónica
    entries = nd.get_playlist_entries(pl_id)
    existing_ids = set(str(e.get("id")) for e in entries)
    existing_keys = set()
    for e in entries:
        etitle = e.get("title", "") or ""
        eartist = e.get("artist", "") or ""
        edur_ms = int(e.get("duration", 0) or 0) * 1000  # segundos -> ms
        existing_keys.add(canonical_key_from_strings(etitle, eartist, edur_ms))

    print(f"Temas ya en playlist: {len(existing_ids)} (claves únicas: {len(existing_keys)})")

    min_title = int(cfg["matching"]["min_title_score"])
    min_artist = int(cfg["matching"]["min_artist_score"])
    dur_tol = int(cfg["matching"]["max_duration_diff_ms"])

    added_count = 0
    not_found_count = 0
    to_add_ids: List[str] = []
    seen_spotify_keys = set()

    for i, t in enumerate(sp_tracks, start=1):
        sp_first_artist = t.artists[0] if t.artists else ""
        sp_key = canonical_key_from_strings(title_for_query(t.title), sp_first_artist, t.duration_ms)
        if sp_key in seen_spotify_keys:
            print("  → Duplicado en la playlist de Spotify (clave canónica). Se ignora.")
            continue
        seen_spotify_keys.add(sp_key)

        print(f"[{i}/{len(sp_tracks)}] {t.title} — {', '.join(t.artists)} ({t.duration_ms} ms)")

        best: Optional[NDTrackCandidate] = None

        # 0) Intento por ISRC (si lo tienes y tu ND lo indexa en el fulltext)
        if t.isrc:
            cand_isrc = cached_search(nd, t.isrc, count=50)
            ranked_isrc = rank_candidates(t, cand_isrc)
            best = select_with_fallback(t, ranked_isrc, min_title, min_artist, dur_tol)

        # Prepara un título “limpio” para buscar (sin " - Remastered 2016" y similares)
        q_title = title_for_query(t.title)
        first_artist = sp_first_artist

        # 1) Búsqueda: título_limpio + primer artista
        if not best:
            q1 = f"{q_title} {first_artist}".strip()
            cand1 = cached_search(nd, q1, count=250)
            ranked = rank_candidates(t, cand1)
            best = select_with_fallback(t, ranked, min_title, min_artist, dur_tol)

        # 2) Búsqueda: solo título_limpio
        if not best:
            cand2 = cached_search(nd, q_title, count=300)
            ranked = rank_candidates(t, cand2)
            best = select_with_fallback(t, ranked, min_title, min_artist, dur_tol)

        # 3) Búsqueda: artista solo (gran abanico, luego filtramos por título/artista)
        if not best and first_artist:
            cand3 = cached_search(nd, first_artist, count=500)
            ranked = rank_candidates(t, cand3)
            best = select_with_fallback(t, ranked, min_title, min_artist, dur_tol)

        # 4) Búsqueda: "artista - título" (muy común en compilatorios)
        if not best and first_artist:
            q4 = f"{first_artist} - {q_title}"
            cand4 = cached_search(nd, q4, count=300)
            ranked = rank_candidates(t, cand4)
            best = select_with_fallback(t, ranked, min_title, min_artist, dur_tol)

        if not best:
            if args.debug:
                top5 = (ranked or [])[:5]
                if top5:
                    print("  → Debug: mejores candidatos (no pasan filtros):")
                    for c in top5:
                        dms = c.duration_ms or 0
                        ddiff = dms - t.duration_ms
                        print(f"     - {c.title} / {c.artist} | scoreT={c.score_title} scoreA={c.score_artist} | bitrate={c.bit_rate or '?'} | dur={dms}ms Δ={ddiff}ms")
            print("  → No encontrada. Se anota en pendientes.")
            append_csv(cfg["logging"]["not_found_csv"], {
                "title": t.title,
                "artists": ", ".join(t.artists),
                "duration_ms": t.duration_ms
            })
            not_found_count += 1
            continue

        # Deduplicación por clave canónica (aunque sea otro ID/álbum)
        cand_key = canonical_key_from_strings(best.title, best.artist, best.duration_ms)
        if cand_key in existing_keys:
            print(f"  → Ya hay una versión equivalente en la playlist (clave={cand_key}). Se ignora.")
            continue

        # Deduplicación por ID
        if best.id in existing_ids:
            print(f"  → Ya estaba (match: {best.title} / {best.artist} | {best.bit_rate or '?'} kbps).")
            continue

        # Acumula para batch (o imprime en dry-run)
        if args.dry_run:
            print(f"  → [dry-run] Añadir: {best.title} / {best.artist} | {best.bit_rate or '?'} kbps")
        else:
            to_add_ids.append(best.id)
            existing_ids.add(best.id)
            existing_keys.add(cand_key)  # evita duplicados equivalentes dentro del mismo run
            added_count += 1
            print(f"  → Añadir: {best.title} / {best.artist} | {best.bit_rate or '?'} kbps")

            append_csv(cfg["logging"]["added_csv"], {
                "spotify_title": t.title,
                "spotify_artists": ", ".join(t.artists),
                "match_title": best.title,
                "match_artist": best.artist,
                "bitrate": best.bit_rate or "",
                "duration_ms_spotify": t.duration_ms,
                "duration_ms_navidrome": best.duration_ms,
                "score_title": best.score_title,
                "score_artist": best.score_artist
            })

        time.sleep(0.02)

    # Batch add (si no es dry-run)
    if not args.dry_run and to_add_ids:
        # Quita posibles duplicados por ID respetando el orden
        to_add_ids = list(dict.fromkeys(to_add_ids))
        for batch in chunks(to_add_ids, 200):
            nd.add_to_playlist(pl_id, batch)

    print(f"\nHecho. Añadidos: {added_count}, Pendientes: {not_found_count}")

if __name__ == "__main__":
    main()
