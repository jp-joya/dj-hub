# DJ hub: documentación técnica

## Arquitectura

```
dj-hub/
├─ djhub/
│  ├─ __main__.py        entrada: app (por defecto), run, organize, analyze, export, import, hardware
│  ├─ config.py          rutas y configuración compartida
│  ├─ hardware.py        detección de CPU/RAM/GPU y plan de instalación
│  ├─ exporters.py       rekordbox XML, paquete para compartir, importar
│  ├─ share/             instaladores que viajan dentro del paquete (sin DJ hub)
│  ├─ core/
│  │  ├─ pipeline.py     flujo único y estado por canción
│  │  ├─ organizer.py    descarga (yt-dlp), nombres, tags, duplicados, mover, revisión
│  │  ├─ youtube.py      búsqueda de equivalentes en YouTube
│  │  └─ genres.py       estilos de MAEST -> familias -> carpetas
│  ├─ analyzer/
│  │  ├─ track.py        análisis de una canción para el flujo
│  │  ├─ library.py      análisis de toda la biblioteca + escritura en VirtualDJ
│  │  ├─ structure.py    grid, secciones (breaks/drops) y hot cues
│  │  ├─ energy.py       energía 1-10 calibrada con tu biblioteca
│  │  ├─ genre.py        MAEST (PyTorch o ONNX Runtime con DirectML)
│  │  ├─ audio.py        decodificación con ffmpeg
│  │  └─ vdj.py          lectura/escritura de database.xml de VirtualDJ
│  └─ ui/
│     ├─ server.py       servidor HTTP local (solo stdlib)
│     └─ static/index.html
├─ config/config.example.json
├─ tests/                pruebas (unittest) y grabador de casos de YouTube
├─ skill/SKILL.md        skill opcional de Claude para resolver dudas por chat
├─ setup.bat · djhub.bat · gpu.bat
└─ data/                 (no va en git) caché de análisis, calibración, modelo ONNX
```

Sin frameworks: la UI es un HTML con JavaScript plano servido por `http.server`. Las dependencias pesadas (numpy, librosa, torch, transformers) solo se usan en el analizador.

## Cola de descargas (`ui/server.py`)

Cada link es un elemento de la cola. Un hilo de trabajo procesa las playlists de a una (`pipeline.run`); dentro de cada una, las canciones bajan en paralelo (`parallel_downloads`). yt-dlp corre con `--newline --progress-template "download:[djhub] bytes;total;estimado;velocidad;eta"`, de modo que se lee el progreso línea a línea. Se guardan las últimas 80 líneas de salida de cada canción (`Run.logs`) y el historial en `_config/historial.json`. Para cancelar una sola canción se mata su proceso (`organizer.cancel_url`). Reintentar agrega a la cola los links de las canciones fallidas, con su playlist y carpeta. Para probar sin internet: `DJHUB_YTDLP=tests/fake_ytdlp.py`, con playlists como `.../sets/techno-n6-f2.5` (6 canciones, la 2 y la 5 fallan). Necesita `tests/fixtures/sample.m4a`, que no va en git.

## Flujo (`core/pipeline.py`)

```
link ──> listar (yt-dlp --flat-playlist + metadatos)
     ──> descargar de SoundCloud (N en paralelo)          estado: Descargando / Descargada
     ──> fallidas (DRM) -> buscar en YouTube -> descargar  estado: Encontrada / Sin equivalente (revisión)
     ──> por cada archivo en la bandeja:
           preview de 30 s?  -> error, queda en la bandeja
           repetida?         -> _papelera
           análisis de estructura (procesos en paralelo, CPU)
           género (MAEST, GPU, uno a la vez) + energía
           decidir carpeta (core/genres.py)  -> poca confianza: revisión
           limpiar nombre y tags, carátula, convertir webm/opus a m4a
           mover a <biblioteca>/<carpeta>, guardar análisis con la ruta final
     ──> exportar al programa elegido (export.target):
           virtualdj  -> database.xml (si VirtualDJ está cerrado); agrega las canciones que aún no vio
           rekordbox  -> XML con toda la biblioteca analizada
```

`Run` guarda el estado de cada canción (`pendiente`, `trabajando`, `listo`, `omitida`, `revisar`, `error`) con el paso actual y los datos del análisis. La UI lo consulta en `/api/state` cada 0,7 s mientras corre.

Sin link, "Procesar" organiza lo que ya esté en la bandeja (`Nuevas`).

## Links y playlists (`core/links.py`)

- `clean_url`: quita `?si=`, `utm_*` y `#…`. En YouTube conserva solo `v` y `list`. `split_links` acepta varios links pegados (por línea, espacio o coma) y quita los repetidos.
- Género desde la playlist: si el nombre (o el slug `/sets/<nombre>`) coincide con una carpeta, familia o palabra clave, las canciones de esa playlist van ahí sin pasar por la revisión. El análisis solo deja una nota si sugería otra cosa.
- Cada canción guarda su playlist (`meta.json`), y la UI agrupa la descarga y la revisión por playlist.

## VPN (`core/vpn.py`)

Busca un adaptador de VPN conectado (OpenVPN TAP/Wintun/DCO, WireGuard…). Ignora Tailscale, ZeroTier y las redes virtuales, que no cambian el país. Opcional: `vpn.check_country` + `vpn.home_country` consulta el país de la IP en ipinfo.io (apagado por defecto). La UI muestra la luz y `/api/run` pide confirmación si está apagada.

## Búsqueda en YouTube (`core/youtube.py`)

**Diagnóstico del bug anterior.** El matching viejo descartaba resultados correctos por tres motivos:

1. **Normalización y comparación.** El título de SoundCloud se usaba sin limpiar y se exigía como subcadena exacta del título de YouTube. Fallaba con `Ø`/`ø` (no se descompone en NFKD), con `x` contra `&` entre artistas, con códigos de catálogo `{RFD004}` y con canales "Topic", cuyo título no trae el artista.
2. **Artista equivocado.** En las canciones protegidas, el "artista" suele ser quien la subió (un sello o un canal de reposts). Como no aparecía en YouTube, el mejor resultado quedaba como "dudoso".
3. **Sin duración.** Las protegidas casi nunca traen duración en el listado, y sin duración no había forma de llegar a "exacta".

**Matching nuevo.**
- Todo se compara por palabras normalizadas (`fold()` + `words()`).
- El artista sale del propio título cuando viene como `Artista - Título`. El publicado por SoundCloud cuenta si es metadato real, y el canal `- Topic` cuenta como artista.
- El título base debe estar completo en el resultado (80 % si tiene más de 3 palabras).
- La versión importa. Si YouTube agrega `remix`, `live`, `sped up` y SoundCloud no, se descarta. Si SoundCloud pide `(X Remix)` o `(Trance Edit)`, el resultado debe tenerlo. `Extended` o `Radio` no descartan: dan "otra versión".
- La duración suma (±3 s = exacta) pero no es obligatoria cuando título, versión y artista coinciden.
- Primero busca `artista + título` y, si no hay match exacto, solo el título.

**Faltantes (`core/missing.py`).** La descarga de una playlist no espera a YouTube: lo que falla se guarda en `<base_dir>/_config/faltantes.json` (con su playlist y carpeta destino). Desde la pestaña Faltantes se busca (4 búsquedas en paralelo), se elige el candidato o se pega un link, y se descarga; lo descargado pasa por el flujo normal.

**Intentos progresivos:**

1. **Estricto:** lo de arriba.
2. **Sin versión ni artista exacto:** con el título completo y una duración a ±5 s basta (nivel `probable`, se descarga sola y se avisa).
3. **Abierto:** palabras parecidas (`tribe` ~ `tribu`) y búsqueda solo por título (nivel `aproximada`: va a revisión con el candidato preseleccionado).

Si nada sirve, la revisión muestra un mensaje listo para pedírselo a Claude. Cada búsqueda queda en `_config/youtube_log.json`: consultas, resultados y el motivo de cada descarte. Un error que venía de antes: el guion largo (`Astrix – Deep Jungle Walk`) no se reconocía como separador entre artista y título; ahora se normaliza.

Niveles: `exacta` (se descarga sola), `otra_version` (se descarga si en ajustes aceptas otra versión), `dudosa` y `ninguna` (van a la revisión con hasta 3 candidatos).

El BPM no se usa en el matching porque haría falta bajar el audio de cada candidato.

**Pruebas.** `tests/test_youtube.py` corre los casos de `tests/fixtures/youtube_cases.json` y verifica dos cosas: que el matching nuevo acierta y que el viejo (`tests/legacy_matcher.py`) fallaba. Los casos actuales están **modelados** a partir de canciones reales de la carpeta de pruebas. Para agregar casos con resultados **reales** de YouTube:

```
python tests/record_youtube_cases.py "Artista - Título::245" "Otro - Tema"
python tests/record_youtube_cases.py --desde-revision
```

Revisa el campo `esperado` de los casos nuevos y vuelve a correr las pruebas.

## Géneros automáticos (`core/genres.py`)

MAEST devuelve probabilidades para 400 estilos de Discogs (top 5 por canción, promedio de 3 ventanas de 30 s en los drops). Cada estilo pertenece a una **familia** (`FAMILIES`): Hard Techno, Schranz, Techno, Trance, Psytrance, Hands Up, Eurodance, Hard House, Hardcore, Hardstyle, House, Speed Garage, Drum n Bass, Breaks y Dubstep (una carpeta por género).

- Puntaje de una familia: suma de las probabilidades de sus estilos, más `keyword_bonus` si el título, el artista o el sello contienen sus palabras clave. El tag de género que ya trae el archivo no cuenta.
- Es confiable si `puntaje ≥ min_score` (0,25) y `puntaje ≥ min_margin × segunda` (1,25). En la biblioteca de prueba (568 canciones) eso clasifica solo alrededor del 73 % y el resto va a revisión.
- Carpeta = nombre de la familia, salvo que `genre.folders` la renombre o la fusione. Si no existe, se crea.
- Al resolver una duda de género, el artista se agrega a `genre.keywords[carpeta]`, así que la próxima vez se clasifica solo.
- Renombrar o fusionar desde ajustes mueve los archivos, actualiza `genre.folders` y corrige las rutas en la caché del analizador.

## Biblioteca (`core/catalog.py`)

`scan()` recorre las carpetas de la biblioteca y, para cada canción, dice si tiene el nombre limpio (`Artista - Título`, sin basura ni `[id]`), si está analizada (por ruta, tamaño y versión de la caché), su BPM, energía, cues y género, la carpeta sugerida por el análisis y, si hay VirtualDJ, si ya tiene la energía escrita ahí. `process(paths, steps)` corre solo los pasos elegidos: `nombre`, `analisis`, `genero` (mueve a la carpeta del género o manda a revisión) y `exportar`.

## Cola y notificaciones

- `pipeline.clear_queue`: quita de la cola las canciones con error o pendientes. También borra su duda de YouTube y manda a `_papelera` los previews que se quedaron en la bandeja.
- `pipeline.notify_done`: notificación del sistema al terminar (globo de Windows, `osascript` en macOS, `notify-send` en Linux). Se apaga con `"notifications": false`.

## Tonalidad (`analyzer/key.py`)

Usa un cromagrama CQT (librosa, desde C1, 3 bins por semitono) promediado en los fragmentos con energía y lo correlaciona con los perfiles Krumhansl-Kessler en las 24 tonalidades, para luego pasarlo a notación Camelot. Se calcula con el mismo audio del análisis de estructura; para canciones antiguas existe el paso `tonalidad` en la Biblioteca. Validado con progresiones sintéticas en La menor y Do mayor. En 120 canciones de la biblioteca coincide con la key de VirtualDJ en el 34 % de los casos (56 % si se cuentan vecinas en la rueda). Se probaron alternativas que no mejoraron: separar la parte armónica (HPSS), analizar solo los breaks, los perfiles EDMA y Temperley y la votación entre variantes. Essentia y libkeyfinder no se pueden instalar en Windows con pip. Por eso se usa la votación con VirtualDJ: si las dos keys coinciden, sale ✓; si no son compatibles en la rueda (o la correlación es muy baja), queda marcada como «tonalidad dudosa» para escucharla y corregirla. Antes era así, aunque la de VirtualDJ también es una estimación y en hard techno saturado la tonalidad suele ser ambigua. Por eso se puede editar a mano y no se escribe encima de VirtualDJ.

## Género aprendido (`core/learn.py`)

Las familias fijas no saben cómo organizas tú. `learn.py` usa como ejemplos las canciones que ya están en tus carpetas. Busca los 9 vecinos más cercanos por similitud coseno sobre los estilos de MAEST, más una penalización por distancia en BPM, volumen, brillo, percusión, distorsión y proporción con kick. Cada vecino vota por su carpeta. El artista también cuenta: si ya tienes 2 o más canciones suyas (Funk Tribu, Marlon Hoffstadt, southstar…), la carpeta donde las tienes pesa un 40 % de la decisión (60 % con 3 o más), y si 3 o más están casi todas (≥ 80 %) en la misma carpeta, basta para decidir. Con eso el acierto pasó de 84 % a 87 % en una biblioteca real. La canción va sola a la carpeta ganadora si se lleva al menos `genre.learn_min_share` del voto (0,7 por defecto). Si no llega, la clasifica igual cuando coincide con la regla de estilos; si tampoco coincide, va a revisión con esa sugerencia.

Medido en una biblioteca real (649 canciones, cada una dejada fuera y adivinada): las reglas fijas aciertan el 58 % y el modelo aprendido el 85 %. Con el umbral de 0,7 clasifica solo el 74 % de las canciones y acierta el 91 % de esas. Las carpetas con pocos ejemplos (Hands Up, Breaks) siguen costando.

El modelo se reconstruye cuando cambian la caché o las carpetas, así que aprende solo: mover una canción (a mano, en la revisión o en el editor) ya cuenta para la siguiente predicción. Orden de decisión: 1) artistas o palabras que enseñaste en la revisión; 2) lo aprendido; 3) las familias fijas. Se apaga con `genre.learn: false`.

## Analizador

- **Estructura** (`structure.py`): energía de graves (35–130 Hz) por compás. Break = 4 o más compases sin bajo; drop = vuelve. Grid propio (95–205 BPM) o el de VirtualDJ si encaja. Hot cues: 1 Intro, 2 Entrada, 3 Break 1, 4 Drop 1, 5 Break 2, 6 Drop 2, 7 Drop 3, 8 Outro.
- **Energía** (`energy.py`): BPM, volumen, percusión, brillo, distorsión y proporción con kick, en z-scores contra tu biblioteca (`data/calibracion_energia.json`). Se calibra sola al haber 20 canciones analizadas.
- **Género** (`genre.py`): NVIDIA → PyTorch CUDA, Intel Arc → XPU, AMD/otras → ONNX Runtime + DirectML (se exporta `data/maest.onnx` la primera vez). `gpu.bat` instala el backend correcto.
- **Caché** (`data/analisis.json`): por ruta, tamaño y fecha. El flujo guarda el análisis con la ruta final, así `python -m djhub analyze` no repite trabajo.
- **VirtualDJ** (`vdj.py`): User 1 = subgénero, User 2 = energía, hot cues con nombre. Backup en `backups-djhub/` (últimos 10), escritura CRLF, no toca BPM, key, grid ni cues manuales. Las canciones nuevas aparecen en `database.xml` cuando VirtualDJ las ve por primera vez: si faltan, abre VirtualDJ, deja que las cargue, ciérralo y vuelve a procesar.

## Hardware (`hardware.py`)

Solo usa la librería estándar, así que corre antes de instalar nada. Detecta el SO, los núcleos, la RAM (con `GlobalMemoryStatusEx`, `sysctl` o `/proc/meminfo`) y la GPU (con `Win32_VideoController`, `system_profiler`, `nvidia-smi` o `lspci`). Con eso arma un plan:

| Equipo | Backend del modelo de género |
|---|---|
| NVIDIA | PyTorch CUDA |
| Intel Arc | PyTorch XPU |
| Apple Silicon | PyTorch MPS |
| AMD u otra GPU en Windows | ONNX Runtime + DirectML |
| Sin GPU compatible | PyTorch CPU |
| Menos de 6 GB de RAM | modelo de género desactivado |

Además ajusta los procesos de análisis a los núcleos y la RAM. `setup.bat` corre `python -m djhub hardware --install`, que instala el backend y guarda el resultado en la config. La app muestra lo detectado en el asistente y en ajustes.

## Exportar y compartir (`exporters.py`)

**rekordbox XML.** Formato `DJ_PLAYLISTS`. Cada `TRACK` lleva `Location` (`file://localhost/` más la ruta codificada), `AverageBpm`, `TEMPO` (primer compás ≥ 0, `Battito=1`, para que el grid quede en el "1"), 8 hot cues `POSITION_MARK Num=0..7` con nombre y color y sus memory cues (`Num=-1`), `Genre` = carpeta, `Comments` = energía + subgénero y `Grouping` = `E01`–`E10`. Las listas van por carpeta, bajo `DJ hub`.

**Paquete para compartir.** Un zip sin comprimir (el audio ya viene comprimido) con:

```
Musica/<carpeta>/<canción>     copia con BPM, género, energía y cues escritos en los tags
rekordbox.xml                  rutas con la plantilla __CARPETA__
virtualdj.xml                  entradas <Song> (Tags, User1/User2, Poi de cues) con __CARPETA__
instalar-virtualdj.bat · instalar-rekordbox.bat · instalar.ps1 · LEEME.txt
manifest.json                  formato djhub-pack v1 con todo el análisis (para importar con DJ hub)
```

`instalar.ps1` usa solo PowerShell de Windows:
- **rekordbox:** reemplaza la plantilla por la carpeta donde se descomprimió (codificada como URL) y escribe `rekordbox-listo.xml`.
- **VirtualDJ:** elige la base de datos correcta. VirtualDJ guarda una por disco: `<disco>\VirtualDJ\database.xml`, o la de Documentos para el disco del sistema. Después hace un backup, reemplaza las entradas con la misma ruta y guarda en UTF-8 con CRLF. Exige que VirtualDJ esté cerrado.

**Importar con DJ hub** (`import_pack`). Copia el audio a la biblioteca, o lo busca por nombre si el paquete no trae audio, y agrega el análisis a la caché con la ruta, tamaño y fecha locales, así no se vuelve a analizar. Después exporta al programa elegido.

## Configuración

Un solo archivo: `config/config.json` (no va en git). Se crea con el asistente de la primera vez, a partir de `config/config.example.json`. Variables de entorno: `DJHUB_CONFIG` (otra ruta de config) y `DJHUB_DATA` (otra carpeta de datos).

| Clave | Para qué |
|---|---|
| `music_root` | carpeta de la biblioteca (solo canciones: bandeja y carpetas de género) |
| `base_dir` | carpeta de trabajo donde van `_config`, `_descargas`, `_papelera` y `_export` (vacío = `music_root`) |
| `inbox`, `work_dir`, `trash_dir`, `config_dir` | bandeja (`Nuevas`, dentro de `music_root`); temporales, `_papelera`, `_config` (dentro de `base_dir`) |
| `exclude` | carpetas de la biblioteca que nunca se tocan ni cuentan como género |
| `genre.*` | ver Géneros automáticos |
| `export.target` | `virtualdj`, `rekordbox` o `ninguno` |
| `export.rekordbox_xml` | dónde escribir el XML (vacío = `<base_dir>/_config/rekordbox.xml`) |
| `analyzer.virtualdj_db` | ruta de `database.xml` |
| `analyzer.agregar_nuevas` | crear en VirtualDJ las canciones que todavía no vio (por defecto sí) |
| `analyzer.genero`, `analyzer.escribir_cues`, `analyzer.procesos` | modelo de género, hot cues, procesos de CPU |
| `yt_other_version` | `accept` o `review`: qué hacer si YouTube solo tiene otra duración |
| `yt_duration_tolerance_s`, `yt_max_diff_s`, `yt_candidates` | tolerancias de la búsqueda |
| `parallel_downloads` | descargas a la vez |
| `aliases`, `omit_artists`, `strip_labels`, `strip_patterns` | limpieza de nombres |
| `min_duration_s`, `dup_tolerance_s` | previews y copias exactas |

El estado de cada biblioteca vive en `<base_dir>/_config/`: `meta.json` (metadatos de lo descargado), `descargadas*.txt` (para no repetir descargas), `review.json` (cola de revisión) e `index.json` (caché de duraciones).

## Consola

```
python -m djhub                     app en el navegador (127.0.0.1:8765, con token)
python -m djhub run [link]          flujo completo con progreso en consola
python -m djhub organize doctor     revisa herramientas
python -m djhub organize process    organizar la bandeja sin análisis
python -m djhub analyze             analizar toda la biblioteca y escribir en VirtualDJ
python -m djhub hardware [--install] detectar el equipo e instalar el backend
python -m djhub export rekordbox    XML para rekordbox
python -m djhub export paquete [--carpeta X] [--sin-audio]   zip para compartir
python -m djhub import <paquete.zip>
```

## Seguridad

- El servidor escucha solo en `127.0.0.1`, revisa el `Host` y exige un token aleatorio por sesión en cada llamada.
- Nada se borra: las repetidas van a `_papelera/<fecha>/`.
- `database.xml` se valida antes de reemplazarlo y siempre queda un backup.

## Contribuir

1. `python -m venv .venv` y `pip install -r requirements.txt`.
2. Pruebas: `python -m unittest discover -s tests -v`.
3. Mantén el código sin rutas ni nombres personales: todo lo configurable va en `config.example.json`.
4. Commits pequeños, uno por cambio.
5. Para cambios en el matching de YouTube, agrega el caso a `tests/fixtures/youtube_cases.json` (mejor si es grabado).
