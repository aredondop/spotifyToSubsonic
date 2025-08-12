import csv
import hashlib
import os
import random
import string
import time
import urllib.parse
import yaml
import requests
from dataclasses import dataclass
from typing import List, Optional, Dict, Any, Tuple
from rapidfuzz import fuzz, process
from slugify import slugify

# --- Spotify (Spotipy sin dependencia directa para mantenerlo ligero) ---
# Usaremos spotipy porque simplifica OAuth y paginación.
import spotipy
from spotipy.oauth2 import SpotifyOAuth

# -----------------------------
# Models
# -----------------------------
@dataclass
class Track:
    title: str
    artists: List[str]
    duration_ms: int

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
# Utilidades
# -----------------------------
def load_config(path="config.yml") -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)

def md5_hex(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()

def make_subsonic_auth(username: str, password: str) -> Dict[str, str]:
    # Auth con token+salt (Subsonic): token = md5(password + salt)
    salt = "".join(random.choices(string.ascii_letters + string.digits, k=8))
    token = md5_hex(password + salt)
    return {"u": username, "t": token, "s": salt}

def normalize_title(t: str) -> str:
    # Quita “(feat. …)”, “- Remastered 2009”, “- Live”, etc.
    t = t.replace("–", "-")
    lowers = t.lower()
    # Limpiezas básicas
    drop_markers = [" - remaster", " - live", " - single version", " - mono", " - stereo"]
    for m in drop_markers:
        idx = lowers.find(m)
        if idx >= 0:
            t = t[:idx]
            break
    # Quitar paréntesis comunes: (Remastered 2011), (Live), (feat. X)
    for marker in ["(remaster", "(live", "(feat", "(version", "(mono", "(stereo"]:
        idx = t.lower().find(marker)
        if idx >= 0:
            t = t[:idx]
    return " ".join(t.split()).strip()

def normalize_artists(artists: List[str]) -> List[str]:
    # Pasa a minúsculas, sin “feat.” dentro del nombre, recorta espacios
    out = []
    for a in artists:
        a = a.replace("–", "-")
        a = a.split(" feat.")[0].split(" ft.")[0]
        out.append(" ".join(a.split()).strip().lower())
    return out

def best_artist_match(candidate_artist: str, target_artists: List[str]) -> int:
    # Compara el artist string de ND contra cada artista objetivo
    cand = candidate_artist.lower()
    scores = [fuzz.token_set_ratio(cand, ta) for ta in target_artists]
    return max(scores) if scores else 0

def within_duration(a_ms: int, b_ms: int, tolerance_ms: int) -> bool:
    return abs(a_ms - b_ms) <= tolerance_ms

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
    if playlist.startswith("http"):
        playlist_id = playlist.rstrip("/").split("/")[-1].split("?")[0]
    else:
        playlist_id = playlist

    tracks: List[Track] = []
    results = sp.playlist_items(playlist_id, additional_types=["track"], limit=100)
    while results:
        for item in results["items"]:
            t = item.get("track")
            if not t:
                continue
            title = t["name"]
            artists = [a["name"] for a in t["artists"]]
            duration_ms = t["duration_ms"]
            tracks.append(Track(title=title, artists=artists, duration_ms=duration_ms))
        if results.get("next"):
            results = sp.next(results)
        else:
            break
    return tracks

# -----------------------------
# Navidrome / Subsonic API
# -----------------------------
class Subsonic:
    def __init__(self, base_url: str, username: str, password: str, client_name: str, api_version: str):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.client_name = client_name
        self.api_version = api_version
        self.common = {
            "v": self.api_version,
            "c": self.client_name,
            "f": "json",
        }
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": f"{client_name}/1.0"})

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

    def search_songs(self, query: str, artist: Optional[str]=None, count: int=50) -> List[Dict[str, Any]]:
        params = {"query": query, "songCount": count}
        # search3.view soporta query libre; no separa filtros, así que incluimos artista en el query si viene
        if artist:
            params["query"] = f"{query} {artist}"
        resp = self._get("search3.view", params)
        songs = resp.get("searchResult3", {}).get("song", []) or []
        # Asegura lista
        return songs if isinstance(songs, list) else [songs]

    def get_or_create_playlist(self, name: str) -> str:
        # 1) buscar
        resp = self._get("getPlaylists.view", {})
        pls = resp.get("playlists", {}).get("playlist", []) or []
        if isinstance(pls, dict): pls = [pls]
        for p in pls:
            if p.get("name") == name:
                return p["id"]
        # 2) crear
        resp = self._get("createPlaylist.view", {"name": name})
        # createPlaylist no devuelve la playlist; vuelve a listar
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
        return [e["id"] for e in entries]

    def add_to_playlist(self, playlist_id: str, song_ids: List[str]) -> None:
        # updatePlaylist.view con songIdToAdd repeated
        params = {"playlistId": playlist_id}
        for sid in song_ids:
            params.setdefault("songIdToAdd", [])
            params["songIdToAdd"].append(sid)
        # requests maneja lista → múltiples params
        self._get("updatePlaylist.view", params)

# -----------------------------
# Matching y selección
# -----------------------------
def rank_candidates(spotify_track: Track, nd_songs: List[Dict[str, Any]], cfg: dict) -> List[NDTrackCandidate]:
    norm_title = normalize_title(spotify_track.title)
    norm_artists = normalize_artists(spotify_track.artists)
    ranked: List[NDTrackCandidate] = []

    for s in nd_songs:
        title = s.get("title", "")
        artist = s.get("artist", "")
        duration_ms = int(s.get("duration", 0)) * 1000  # Subsonic devuelve en segundos
        bitrate = s.get("bitRate")
        try:
            bitrate = int(bitrate) if bitrate is not None else None
        except:
            bitrate = None

        score_title = fuzz.token_set_ratio(normalize_title(title).lower(), norm_title.lower())
        score_artist = best_artist_match(artist, norm_artists)
        ranked.append(NDTrackCandidate(
            id=str(s.get("id")),
            title=title,
            artist=artist,
            album=s.get("album", ""),
            duration_ms=duration_ms,
            bit_rate=bitrate,
            score_title=score_title,
            score_artist=score_artist
        ))

    # Filtra por umbrales y cercanía de duración
    min_ts = int(cfg["matching"]["min_title_score"])
    min_as = int(cfg["matching"]["min_artist_score"])
    dur_tol = int(cfg["matching"]["max_duration_diff_ms"])

    filtered = [
        c for c in ranked
        if c.score_title >= min_ts and c.score_artist >= min_as and within_duration(c.duration_ms, spotify_track.duration_ms, dur_tol)
    ]

    # Orden: mejor puntuación global y luego mayor bitrate
    filtered.sort(key=lambda c: (c.score_title + c.score_artist, c.bit_rate or 0), reverse=True)
    return filtered

# -----------------------------
# CSV logging
# -----------------------------
def append_csv(path: str, row: Dict[str, Any]):
    file_exists = os.path.exists(path)
    with open(path, "a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=row.keys())
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)

# -----------------------------
# Main
# -----------------------------
def main():
    cfg = load_config()

    # 1) Spotify
    print("Obteniendo pistas de Spotify…")
    sp_tracks = get_spotify_tracks(cfg)
    print(f"Total en Spotify: {len(sp_tracks)}")

    # 2) Navidrome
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
    existing_ids = set(nd.get_playlist_song_ids(pl_id))
    print(f"Temas ya en playlist: {len(existing_ids)}")

    added_count = 0
    not_found_count = 0

    for i, t in enumerate(sp_tracks, start=1):
        base_title = normalize_title(t.title)
        print(f"[{i}/{len(sp_tracks)}] {base_title} — {', '.join(t.artists)}")

        # 2.a) Buscar en ND
        query = f"{base_title} {t.artists[0]}"
        candidates_raw = nd.search_songs(query=query, artist=t.artists[0], count=80)

        ranked = rank_candidates(t, candidates_raw, cfg)

        if not ranked:
            print("  → No encontrada. Se anota en pendientes.")
            append_csv(cfg["logging"]["not_found_csv"], {
                "title": t.title,
                "artists": ", ".join(t.artists),
                "duration_ms": t.duration_ms
            })
            not_found_count += 1
            continue

        best = ranked[0]
        if best.id in existing_ids:
            print(f"  → Ya estaba en la playlist (mejor match: {best.title} / {best.artist} | {best.bit_rate or '?'} kbps).")
            continue

        # 2.b) Añadir
        nd.add_to_playlist(pl_id, [best.id])
        existing_ids.add(best.id)
        added_count += 1
        print(f"  → Añadida: {best.title} / {best.artist} | {best.bit_rate or '?'} kbps")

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

        # Pequeño sleep opcional para no saturar
        time.sleep(0.1)

    print(f"\nHecho. Añadidos: {added_count}, Pendientes: {not_found_count}")

if __name__ == "__main__":
    main()
