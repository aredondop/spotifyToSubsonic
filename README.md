# spotifyToSubsonic

Sincroniza una playlist de **Spotify** con una playlist en **Navidrome** (API Subsonic). 
Para cada tema de Spotify, busca el mejor match en tu biblioteca local de Navidrome 
(y si hay varias coincidencias válidas, escoge el **mayor bitrate**). 
Los no encontrados se guardan en un CSV para revisión posterior.

## ✨ Características

- Lee una playlist de Spotify (por ID o URL).
- Busca en Navidrome con `search3.view` (API Subsonic).
- Fuzzy-matching de título y artista + filtro por duración.
- Elige el mejor candidato por score y **bitrate**.
- Crea/usa una playlist objetivo en Navidrome; añade solo los que falten.
- CSV de **añadidos** y **pendientes**.

## 🧰 Requisitos

- Python 3.10+ (recomendado 3.12).
- Cuenta de **Spotify Developer** (Client ID/Secret y Redirect URI).
- Un **Navidrome** accesible en tu red.
- (Opcional) **ngrok** si quieres usar HTTPS en el redirect sin complicarte.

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

## 🚀 Instalación (Windows 11 / PowerShell)

Clona el repo y entra al directorio:

```powershell
git clone https://github.com/TU_USUARIO/spotifyToSubsonic.git
cd spotifyToSubsonic
```

Crea y activa un entorno virtual, e instala dependencias:

```powershell
python -m venv .venv
.\.venv\Scriptsctivate
pip install -r requirements.txt
```

Crea tu fichero de configuración **privado** a partir de la plantilla:

```powershell
copy config.sample.yml config.yml
# edita config.yml con tus valores
```

## 🔐 Configuración de OAuth de Spotify

1. Ve a https://developer.spotify.com/dashboard → tu app → **Edit Settings**.
2. En **Redirect URIs**, añade exactamente **una** de estas dos opciones y pulsa **Save**:

   **A) Loopback (sin ngrok)**
   ```
   http://127.0.0.1:8888/callback
   ```

   **B) Ngrok (HTTPS)**
   - Instala y ejecuta: `ngrok http 8888`
   - Copia la URL pública que te muestra, p. ej. `https://abcd1234.ngrok-free.app`
   - Añade en Spotify y en `config.yml`:
     ```
     https://abcd1234.ngrok-free.app/callback
     ```

> Asegúrate de que la `redirect_uri` en **Spotify** y en **config.yml** coinciden **al 100%**.

## ▶️ Uso

Con el entorno virtual activado y `config.yml` configurado:

```powershell
python sync_spotify_to_navidrome.py
```

- **Primera vez**: se abrirá el navegador para autorizar.  
  - Si usas **127.0.0.1**, el script escuchará el callback y seguirá solo.
  - Si usas **ngrok**, puede que te pida **pegar la URL** a la que fuiste redirigido. Pega la URL completa con `?code=...&state=...` desde la barra del navegador.

- El script creará (o usará) la playlist destino en Navidrome y añadirá solo los temas que falten.

## ⚙️ Parámetros de matching (config.yml)

```yaml
matching:
  min_title_score: 85       # fuzzy 0-100
  min_artist_score: 80
  max_duration_diff_ms: 5000  # ±5s
```
Sube/baja estos valores para ser más estricto o permisivo.

## 🧾 Salidas (logs CSV)

- `anadidos.csv`: match elegido para cada tema añadido (incluye bitrate y scores).
- `pendientes.csv`: temas de Spotify no encontrados en Navidrome.

## 🩺 Troubleshooting

- **INVALID_CLIENT / Invalid redirect URI**: la `redirect_uri` del Dashboard no coincide con la de `config.yml`. Corrige y borra cache:
  ```powershell
  del .cache*
  ```
- **invalid_grant / Authorization code expired**: tardaste demasiado o reutilizaste el `code`. Repite el login y pega la **URL completa** con `code` y `state`.
- **ERR_NGROK_8012**: ngrok no encuentra nada en `localhost:8888`. Si estás en modo “pegar URL”, **no pasa nada**; solo necesitas la URL con `code`. Si quieres callback automático, asegúrate de que el script está esperando en 8888 (loopback) y que el firewall permite el puerto.
- **No hay bitrate**: algunos archivos pueden no exponer `bitRate` (transcoding). El script sigue funcionando; prioriza por score y bitrate si está disponible.

## 🤝 Contribuir

1. Haz un fork y crea una rama: `feat/lo-que-sea`  
2. Ejecuta y prueba antes de abrir PR.  
3. Añade tests si metes lógica compleja de matching.

## 📄 Licencia

[MIT](./LICENSE)
