# spotifyToSubsonic

Sincroniza una playlist de **Spotify** con una playlist en **Navidrome** (API Subsonic).  
Para cada tema de Spotify, busca el mejor match en tu biblioteca local de Navidrome y, si hay varias coincidencias válidas, escoge el **mayor bitrate**.  
Los no encontrados se guardan en un CSV para revisión posterior.

## ✨ Características

- Lee una playlist de Spotify (por **ID** o **URL**).
- Busca en Navidrome con `search3.view` (API Subsonic).
- **Matching robusto**:
  - Normalización fuerte (acentos, apóstrofes tipográficos, paréntesis como `(1)`, símbolos, espacios).
  - Búsqueda en **dos pasos**: `título + artista` y, si no hay suerte, **solo título**.
  - **Fallback** gradual: relaja tolerancias de duración/score y, si el texto encaja muy fuerte, prioriza por texto.
- Elige el mejor candidato por **score textual** y **bitrate**.
- Crea/usa una playlist objetivo en Navidrome; añade **solo** los que falten.
- CSV de **añadidos** y **pendientes**.
- Cuando no hay match, muestra **debug top-5** candidatos (título, artista, duración, Δms, scores, bitrate).

## 🧰 Requisitos

- Python 3.10+ (recomendado 3.12).
- Cuenta de **Spotify Developer** (Client ID/Secret y Redirect URI).
- Un **Navidrome** accesible en tu red.
- (Opcional) **ngrok** si necesitas HTTPS en el redirect.

## 🗂️ Estructura del repo

```
spotifyToSubsonic/
├─ README.md
├─ LICENSE
├─ requirements.txt
├─ .gitignore
├─ config.sample.yml        # <- copia a config.yml y edita (¡no lo subas!)
└─ sync_spotify_to_navidrome.py
```

## 🚀 Instalación

### Windows 11 (PowerShell)

```powershell
git clone https://github.com/aredondop/spotifyToSubsonic.git
cd spotifyToSubsonic

python -m venv .venv
.\.venv\Scriptsctivate
pip install -r requirements.txt

copy config.sample.yml config.yml
# edita config.yml con tus valores
```

> Si Git avisa de `LF -> CRLF` en Windows es normal. Para silenciar:
> `git config --global core.autocrlf true`

### Linux/macOS (bash)

```bash
git clone https://github.com/aredondop/spotifyToSubsonic.git
cd spotifyToSubsonic

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp config.sample.yml config.yml
# edita config.yml con tus valores
```

## 🔐 Configuración de OAuth (Spotify)

1. Ve a https://developer.spotify.com/dashboard → tu app → **Edit Settings**.
2. En **Redirect URIs**, añade **una** de estas opciones y pulsa **Save**:

**A) Loopback (más simple, si tu cuenta permite HTTP):**
```
http://127.0.0.1:8888/callback
```

**B) Ngrok (HTTPS):**
1) Lanza `ngrok http 8888`  
2) Copia la URL pública que te muestra, p. ej. `https://abcd1234.ngrok-free.app`  
3) Añade en Spotify y en `config.yml`:
```
https://abcd1234.ngrok-free.app/callback
```

> La `redirect_uri` debe coincidir **exactamente** en **Spotify** y en **config.yml**.

## ▶️ Uso

Con el venv activo y `config.yml` listo:

```powershell
python sync_spotify_to_navidrome.py
```

- **Primera vez**: se abrirá el navegador para autorizar.  
  - Con **127.0.0.1**, el script escuchará el callback y seguirá solo.  
  - Con **ngrok**, puede pedirte **pegar la URL** de redirección: copia la URL **completa** de la barra (incluye `?code=...&state=...`) y pégala en la consola.

El script creará (o usará) la playlist destino en Navidrome y añadirá sólo los temas que falten.

## ⚙️ Parámetros de matching (`config.yml`)

```yaml
matching:
  min_title_score: 85        # fuzzy 0-100
  min_artist_score: 80
  max_duration_diff_ms: 5000 # ±5s (el fallback amplía tolerancia si no hay match)
```

Ajusta si ves falsos positivos/negativos. Para directos o remasters, suele ayudar subir `max_duration_diff_ms`.

## 🧾 Salidas (CSV)

- `anadidos.csv`: match elegido por tema (incluye bitrate y scores).
- `pendientes.csv`: temas de Spotify no encontrados en Navidrome.

## 🩺 Troubleshooting

- **INVALID_CLIENT / Invalid redirect URI**  
  La `redirect_uri` del Dashboard no coincide con la de `config.yml`. Corrige y borra caché:
  ```powershell
  del .cache*
  ```
- **invalid_grant / Authorization code expired**  
  Tardaste demasiado o reutilizaste el `code`. Repite login y pega la **URL completa** con `code` y `state`.
- **ERR_NGROK_8012**  
  ngrok no encuentra nada en `localhost:8888`. Si estás en modo “pegar URL” **no importa**; sólo necesitas la URL con `code`.  
  Para callback automático, usa `http://127.0.0.1:8888/callback` y permite el puerto en el firewall.
- **No aparece `bitRate`**  
  Algunas pistas (transcoding) no exponen bitrate. El script sigue funcionando; prioriza por score y bitrate si existe.

## 🔒 Buenas prácticas

- **No subas `config.yml`** (usa `config.sample.yml`).
- Si alguna vez publicaste credenciales por error, **rota** los secretos (Spotify, etc.).
- Mantén actualizado `requirements.txt` tras añadir librerías.

## 🗺️ Roadmap (ideas)

- Soporte multi-playlist Spotify → múltiples playlists Navidrome.
- `dry-run` / `--only-report`.
- Ajustes de fallback desde `config.yml` (p. ej. `relaxed_duration_factor`, `override_scores`).
- Matching por **ISRC** si Navidrome indexa esa etiqueta.

## 🤝 Contribuir

1. Fork + rama: `feat/mi-mejora`  
2. Ejecuta y prueba antes del PR  
3. Tests si tocas lógica de matching

## 📄 Licencia

[MIT](./LICENSE)
