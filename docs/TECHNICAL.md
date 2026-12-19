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
│  ├─ sharing/           biblioteca compartida en Cloudflare R2 o Google Drive (motor, invitaciones, ediciones)
│  ├─ core/
│  │  ├─ pipeline.py     flujo único y estado por canción
│  │  ├─ componentes.py  componentes opcionales (análisis, género): estado e instalación
│  │  ├─ organizer.py    descarga (yt-dlp), nombres, tags, duplicados, mover, revisión
│  │  ├─ youtube.py      búsqueda de equivalentes en YouTube
│  │  ├─ huh.py          guía «DJ huh?»: actualización desde GitHub y su servidor propio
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
│     ├─ server.py       servidor HTTP local (solo stdlib) y ventana de la app (pywebview)
│     └─ static/index.html
├─ config/config.example.json
├─ tests/                pruebas (unittest) y grabador de casos de YouTube
├─ skill/SKILL.md        skill opcional de Claude para resolver dudas por chat
├─ setup.bat · djhub.bat · gpu.bat
└─ data/                 (no va en git) caché de análisis, calibración, modelo ONNX
```

Sin frameworks: la UI es un HTML con JavaScript plano servido por `http.server`, y se muestra en una ventana de `pywebview` (WebView2). Las dependencias pesadas (librosa, soundfile, torch, onnxruntime, transformers) son opcionales y solo se usan en el analizador: ver «Componentes opcionales».

## Ventana (`ui/server.py`)

`--app` abre una ventana de pywebview (WebView2) **sin marco**: `run_window` corre en el hilo principal y el servidor HTTP en un hilo aparte. Cerrar la ventana apaga la app (`os._exit`).
- **Barra de título:** es el `<header>` de `index.html` (spec en `docs/diseno/titlebar.md`). Arrastra con el arrastre nativo de Windows: al mover más de 4 px con el botón apretado sobre el logo o el hueco, la página llama `arrastrar()` (`ReleaseCapture` + `WM_NCLBUTTONDOWN`/`HTCAPTION` en el hilo de la interfaz), así que maximizada se restaura y hay Aero Snap, y el doble clic sigue maximizando. La API de la ventana vive en `VentanaApi` (`window.pywebview.api.*`: minimizar, maximizar/restaurar, cerrar, redimensionar por bordes). Los 8 `.rz` del HTML llaman a `resize_start/step/end`, que leen el cursor con `GetCursorPos` y mueven la ventana con `SetWindowPos`. Sin `window.pywebview` (navegador normal) los botones de ventana se ocultan.
- **Maximizar:** una ventana sin marco taparía la barra de tareas, así que `_limitar_maximizada` fija `MaximizedBounds` al área de trabajo del monitor.
- **Cierre con trabajo en curso:** el evento `closing` se cancela si `A.busy` y la interfaz abre el diálogo (`window.preguntarCerrar`); «Cerrar igual» llama `cerrar_igual`. Si la interfaz no responde, se cierra igual.
- **Tamaño y posición:** `data/ventana.json` (`x`, `y`, `w`, `h`, `max`, en píxeles físicos). Al abrir, `ventana_valida` (función pura, probada en `tests/test_ventana.py`) comprueba que la barra de título cae dentro de algún monitor; si no, centra. Mínimo 1040 × 700.
- **Esquinas y sombra:** sombra de pywebview (`shadow`) y esquinas redondeadas de Windows 11 con `DwmSetWindowAttribute`.
- **Icono y barra de tareas:** `_fix_taskbar_icon` busca la ventana por su título («DJ hub»), le pone el AppUserModelID del acceso directo y `images.ico`. `_focus_window` usa el mismo título para traer al frente una ventana ya abierta.
- **Datos de WebView2:** `data/webview2/` (conserva `localStorage`).
- **Sin ventana:** si falta pywebview o WebView2, se abre el navegador (con `--auto-cerrar` la app se apaga al dejar de recibir latidos). `--solo-servidor` (desarrollo) levanta solo el servidor e imprime la URL, para abrirla en un navegador.
- El instalador comprueba WebView2 por registro y, si falta, instala el oficial en silencio.

## Cola de descargas (`ui/server.py`)

Cada link es un elemento de la cola. Un hilo de trabajo procesa las playlists de a una (`pipeline.run`); dentro de cada una, las canciones bajan en paralelo (`parallel_downloads`). yt-dlp corre con `--newline --progress-template "download:[djhub] bytes;total;estimado;velocidad;eta"`, de modo que se lee el progreso línea a línea. Se guardan las últimas 80 líneas de salida de cada canción (`Run.logs`) y el historial en `_config/historial.json`. Para cancelar una sola canción se mata su proceso (`organizer.cancel_url`). Reintentar agrega a la cola los links de las canciones fallidas, con su playlist y carpeta (trabajo `reintento`). La tarjeta de playlists de Descarga sale de `playlist_state()` (`state.playlists`): solo las de kind `descarga`; los trabajos de canciones que inicia la app (`reintento`, `reintentar`, `equivalentes`, `faltantes`) se funden en la playlist de sus canciones (por nombre de `playlist`), que figura «procesando» mientras corren, o crean una entrada por playlist si no hay original. `state.queue` (`queue_state()`) sigue trayendo todos los trabajos para Procesamiento. Para probar sin internet: `DJHUB_YTDLP=tests/fake_ytdlp.py`, con playlists como `.../sets/techno-n6-f2.5` (6 canciones, la 2 y la 5 fallan). Necesita `tests/fixtures/sample.m4a`, que no va en git.

## Flujo (`core/pipeline.py`)

```
link ──> listar (yt-dlp --flat-playlist + metadatos)
     ──> descargar de SoundCloud (N en paralelo)          estado: Descargando / Descargada
     ──> bloqueada por país / preview -> espera la VPN     estado: Omitida (lista `esperan_vpn.json`)
     ──> fallidas (DRM, error) -> buscar en YouTube -> descargar  estado: Encontrada / Sin equivalente (revisión)
     ──> por cada archivo en la bandeja:
           preview de 30 s?  -> _papelera y la canción espera la VPN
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

## Guía DJ huh? (`core/huh.py`)

La guía es un HTML autónomo (`ui/static/huh.html`) que la app muestra en un iframe de la vista `huh`. Declara su versión en `<meta name="djhuh-version" content="N">` (entero; mayor = más nueva).

- **Actualización.** `actual()` devuelve la de mayor versión entre la incluida y la descargada en `<datos>/huh.html` (empate: la incluida; una descargada ilegible o sin meta se ignora). `revisar(force=False)` baja `URL` (rama `guia` del repo público; `DJHUB_GUIA_URL` la cambia para pruebas) con timeout corto y `If-None-Match`, máximo una vez cada 4 minutos salvo `force`, con un lock. Solo guarda (a `.tmp` + `config.reemplazar`) si pesa ≤ 2 MB, es UTF-8, trae la meta y su versión supera la actual. Los errores de red se tragan; un 404 es normal. Con `DJHUB_NOUPDATE` no sale a internet.
- **Otro puerto, otro origen.** Como el HTML puede venir de internet, no se sirve desde el servidor de la app, donde su JavaScript podría leer el token de sesión. `servir()` levanta otro `ThreadingHTTPServer` en `127.0.0.1:8766` (si está ocupado, uno libre) que solo responde `GET /` con `actual()`, rechaza otro `Host` y manda CSP (`connect-src 'none'`, sin red salvo las fuentes de Google; `frame-ancestors` solo `127.0.0.1`). No importa `TOKEN` ni comparte el handler `H`. El puerto fijo importa: el progreso de la guía vive en el `localStorage` de ese origen.
- **API** (con token): `GET /api/huh` → `{url, version}` (inmediata, sin red; `url` vacía si el servidor de la guía no arrancó) y `POST /api/huh/revisar` → llama a `revisar()` y devuelve lo mismo.
- **Vista** (`index.html`): el iframe se crea al abrir la vista por primera vez, con `src = url?app=1&v=<versión>#<última vista>`, y se conserva al cambiar de vista. Al abrir pide `/api/huh`, muestra la guía y revisa en segundo plano; mientras la vista está abierta, repite cada 5 minutos. Si llega una versión mayor recarga el iframe (misma vista), pero espera si la guía está ocupada (`busy`).
- **Mensajes.** Con `?app=1` la guía manda al padre `{djhuh:1, playing, busy, view}` (al abrir, al cambiar de vista, al sonar o parar y con el temporizador); `busy` incluye el temporizador de práctica. El padre valida `source`, `origin` y la forma del dato (`view` solo `[a-z0-9-]{1,40}`). Le manda `{djhub:"stop"}` al salir de la vista o cuando suena el reproductor de la app; si la guía empieza a sonar, el padre pausa el suyo.
- Publicar una versión nueva de la guía: ver `DESPLIEGUE.md`.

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

**Lo que no baja de SoundCloud.** `download_stage` deja en la sesión lo que falló (DRM, bloqueo por país, error; lo cancelado no). Lo que ya tiene un equivalente de YouTube bajado antes (`descargadas_yt.txt`) no se vuelve a buscar y la fila dice «Ya la tienes», pero solo si ese equivalente sigue en la bandeja o en la biblioteca (`stage_failed`: misma canción y artista, cualquier versión); si lo borraste, se busca de nuevo. **Bloqueo por país.** El error geo sin DRM y el preview de ~30 s (`organize_stage`; el preview va a `_papelera/`) no pasan a YouTube ni a Faltantes: la canción espera en `_config/esperan_vpn.json` (`equivalentes.esperan_vpn`, mismo formato y operaciones que la lista de YouTube, con `stage: "vpn"` en la fila) y la interfaz muestra una banda con **Reintentar** y ⋯ (Buscar en YouTube, Pasar a Faltantes). `POST /api/vpn/reintentar` → `pipeline.reintentar_soundcloud` (olvida el id en `descargadas.txt`, vuelve a bajar por URL con su playlist y organiza; si vuelve a bloquearse, sigue en espera), `/api/vpn/youtube` → `buscar_en_youtube_vpn` (entra a `youtube_stage`) y `/api/vpn/a_faltantes`; `vpn_wait_count` en `/api/state`. Después de todas las descargas, `youtube_stage` lo busca en YouTube (4 en paralelo): lo seguro se baja y sigue el flujo en la misma corrida, lo dudoso queda como revisión `yt` (Equivalentes → Por confirmar), lo que falló por algo pasajero (YouTube no respondió, búsqueda o descarga fallida) espera en `_config/reintentar_youtube.json` (`equivalentes.reintentos`) con un aviso y el botón **Reintentar** en Descarga (`POST /api/youtube/reintentar` → `pipeline.reintentar_youtube`, que busca de nuevo y organiza lo que baje; «Pasar a Faltantes» = `/api/youtube/a_faltantes`), y solo lo que no está en YouTube va a Faltantes. Antes de buscar una tanda prueba una vez si YouTube responde (`youtube.alcanzable`, 5 s por dominio): con algunas VPN no responde, y entonces toda la tanda pasa a esperar Reintentar en vez de esperar canción por canción. Si una búsqueda falla a mitad de la tanda, las que faltan pasan a esperar Reintentar sin buscar, y dentro de una canción una fuente que falló no se vuelve a consultar. YouTube Music usa un cliente por hilo con tiempo límite propio y reintenta una vez si se corta la conexión; la búsqueda con yt-dlp se corta a los 30 s (`youtube.SEARCH_TIMEOUT_S`, vía `run_tracked(timeout=…)`). Con `--dry-run` va todo a Faltantes.

**Faltantes (`core/missing.py`).** Lo último del flujo, en `<base_dir>/_config/faltantes.json` (con su playlist y carpeta destino). Desde la pestaña Faltantes se busca (4 búsquedas en paralelo), se elige el candidato o se pega un link, y se descarga; lo descargado pasa por el flujo normal.

**Intentos progresivos:**

1. **Estricto:** lo de arriba.
2. **Sin versión ni artista exacto:** con el título completo y una duración a ±5 s basta (nivel `probable`, se descarga sola y se avisa).
3. **Abierto:** palabras parecidas (`tribe` ~ `tribu`) y búsqueda solo por título (nivel `aproximada`: va a revisión con el candidato preseleccionado).

Si nada sirve, la revisión muestra un mensaje listo para pedírselo a Claude. Cada búsqueda queda en `_config/youtube_log.json`: consultas, resultados y el motivo de cada descarte. Un error que venía de antes: el guion largo (`Astrix – Deep Jungle Walk`) no se reconocía como separador entre artista y título; ahora se normaliza.

**Fuentes.** Cada intento busca primero en YouTube Music (`ytmusic_search`, con `ytmusicapi`: canciones y, si no hay, videos) y, si no da un candidato que baje solo, también con yt-dlp (`ytsearch`). `yt_music: false` apaga YouTube Music. Si falla toda fuente que se intentó, `search` lanza `SearchError`: la canción queda en Faltantes con error, reintentable, y no cuenta como «no existe».

**Regla de bajada.** Niveles: `exacta`, `probable`, `otra_version`, `aproximada`, `dudosa` y `ninguna`. Se baja el mejor candidato si es `exacta` o `probable`, o si su puntaje llega a `yt_umbral` (config, 8.0 por defecto). Lo que no es `exacta` se baja **con marca**; debajo del umbral no se baja y va a la revisión (`type: "yt"`) con hasta 3 candidatos. Si SoundCloud no da la duración, un candidato de más de `yt_dur_max_s` (540 s) resta puntos y nunca baja solo: así no entra una versión de 10 minutos.

**Equivalentes (`core/equivalentes.py`).** La marca vive en `analisis.json`, en la entrada de la canción: `equivalente: {yt_id, sc_artist, sc_title, sc_dur, nivel, motivo, sc_id, sc_url, playlist}`. El reanálisis la conserva y `catalog.py` la expone en cada fila de la Biblioteca (insignia junto al título). La pestaña Procesamiento → Equivalentes tiene dos grupos: **Por confirmar** (revisiones `yt`, sin bajar) y **Bajadas con aviso** (archivos con marca). Acciones: `confirmar_pendiente` (baja el candidato, como trabajo de la cola), `rechazar_pendiente` (a Faltantes), `confirmar_bajada` (quita la marca) y `rechazar_bajada` (archivo a `_papelera/` y la canción a Faltantes).

**Endpoints.** `GET /api/equivalentes` -> `{por_confirmar, bajadas}`. `POST /api/equivalentes/<accion>` con `confirmar` y `rechazar` (cuerpo `{key, yt_id?}`; `confirmar` encola el trabajo «Equivalentes» y responde con la posición en la cola) o `confirmar_bajada` y `rechazar_bajada` (cuerpo `{path}`). `/api/state` trae `equiv_count` (por confirmar + bajadas con aviso) para la insignia de la pestaña. Las revisiones `yt` ya no aparecen en la Cola ni las borra «Limpiar cola».

El BPM no se usa en el matching porque haría falta bajar el audio de cada candidato.

**Pruebas.** `tests/test_youtube.py` corre los casos de `tests/fixtures/youtube_cases.json` y verifica dos cosas: que el matching nuevo acierta y que el viejo (`tests/legacy_matcher.py`) fallaba. Los casos actuales están **modelados** a partir de canciones reales de la carpeta de pruebas. Para agregar casos con resultados **reales** de YouTube:

```
python tests/record_youtube_cases.py "Artista - Título::245" "Otro - Tema"
python tests/record_youtube_cases.py --desde-revision
```

Revisa el campo `esperado` de los casos nuevos y vuelve a correr las pruebas.

## Géneros automáticos (`core/genres.py`)

MAEST devuelve probabilidades para 400 estilos de Discogs (top 5 por canción, promedio de 3 ventanas de 30 s en los drops). Cada estilo pertenece a una **familia** (`FAMILIES`): Hard Techno, Schranz, Techno, Trance, Psytrance, Hands Up, Eurodance, Hard House, Hardcore, Hardstyle, House, Speed Garage, Drum n Bass, Breaks, Dubstep y Ambient (una carpeta por género), más las no electrónicas Reggaeton, Hip Hop, Salsa, Cumbia, Pop y Rock. Un estilo cuenta con su padre de Discogs (`Electronic---Hardcore` no es `Rock---Hardcore`): las familias electrónicas solo suman con estilos del padre Electronic (o sin padre, en análisis viejos) y las otras se declaran como `Padre---Estilo` o `Padre---*` (`family_of_style`). Lo que pones en `genre.families` vale para ese estilo de cualquier padre.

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

## Listas (`core/listas.py`)

Una lista es un nombre más **reglas vivas** (carpetas de género y subgéneros) más canciones **agregadas** y **sacadas** a mano. Se guarda en `<carpeta de trabajo>/_config/listas.json` (`{"listas": [{id, nombre, carpetas, subgeneros, agregadas, sacadas, creada, actualizada}]}`), con escritura atómica y un candado.

- **Fila de canción:** `{path, folder, subgenero, name}`. La carpeta es la de primer nivel dentro de la biblioteca y el subgénero sale de `analyzer.track.genre_label` (el mismo que usa la exportación). `filas_desde_tracks` las arma desde la caché del análisis.
- **Resolución** (`canciones`): entra lo que cumple alguna regla (carpeta o subgénero) y no está en `sacadas`, ordenado por carpeta, artista y título; luego las agregadas a mano que existan, en el orden en que se agregaron. `sacar` recuerda en `sacadas` solo lo que entraba por regla, y `agregar` quita de `sacadas`.
- **Las rutas siguen a la canción:** `renombrar({vieja: nueva})` actualiza las rutas a mano de todas las listas, y `renombrar_prefijo` hace lo mismo al renombrar una carpeta de género. Se llaman desde `moved_cache` y `reclassify` (`organizer.py`), `catalog.edit`, `catalog.delete`, `catalog.undo` y `rename_genre` (`server.py`). Nunca lanzan: si falla, queda en el log.
- **Exportación** (`exporters.py`): `resolver_listas` las resuelve y las usan `rekordbox_xml` (carpeta `Listas` bajo `DJ hub`) y `exportar_listas`, que escribe `_export/listas/<lista>.m3u8` y, para VirtualDJ, `DJ hub - <lista>.vdjfolder` (XML nativo `VirtualFolder`, CRLF, UTF-8 sin BOM; `idx` desde 0) en `MyLists` de su carpeta principal, que resuelve `analyzer/vdj.py:vdj_home` (registro `HKCU\Software\VirtualDJ\HomeFolder`; respaldo `Documentos\VirtualDJ`; `analyzer.virtualdj_home` la fija a mano; con `DJHUB_DATA` y sin esa opción devuelve None, así una prueba nunca escribe en el VirtualDJ real; sin carpeta, no toca nada de VirtualDJ). `MyLists` se crea solo si hay listas. `_sincronizar` solo borra archivos que coinciden con esos patrones (`*.m3u8` en `_export/listas`, `DJ hub - *.vdjfolder` en `MyLists`) y que ya no corresponden a una lista; nunca toca el archivo `order`, las listas del usuario ni `database.xml`, así que va aunque VirtualDJ esté abierto (`pipeline.vdj_stage`, también con «Exportar» de la Biblioteca hacia VirtualDJ: corre siempre con destino VirtualDJ, antes de comprobar si hay canciones procesadas o `database.xml`). Además limpia lo que dejaba la versión anterior: `DJ hub - *.m3u` en `<carpeta de database.xml>/Playlists` y, si queda vacía, esa carpeta (sin borrar nada recursivo).
- **Endpoints** (`ui/server.py`, `listas_estado` y `listas_api`): `GET /api/listas` devuelve las listas con `total`, `rutas` resueltas y `no_encontradas`, las carpetas con su conteo y los subgéneros presentes con el suyo. `POST /api/listas/guardar|borrar|agregar|sacar` cambian solo `listas.json`; `vista` cuenta las canciones de unas reglas sin guardar. Un `ValueError` vuelve como `{ok: false, error}`. `POST /api/export` (paquete) acepta `lista` (id) y exporta solo sus canciones.
- **Interfaz** (Biblioteca): selector `Lista` en la barra de filtros (`listaSelectHtml`), diálogo Nueva/Editar (`listaDialog`) y «Agregar a lista» / «Sacar de la lista» en el menú contextual de la tabla. La lista activa se guarda en `localStorage` (`djhub.lib`).

## Tonalidad (`analyzer/key.py`)

Usa un cromagrama CQT (librosa, desde C1, 3 bins por semitono) promediado en los fragmentos con energía y lo correlaciona con los perfiles Krumhansl-Kessler en las 24 tonalidades, para luego pasarlo a notación Camelot. Se calcula con el mismo audio del análisis de estructura; para canciones antiguas existe el paso `tonalidad` en la Biblioteca. Validado con progresiones sintéticas en La menor y Do mayor. En 120 canciones de la biblioteca coincide con la key de VirtualDJ en el 34 % de los casos (56 % si se cuentan vecinas en la rueda). Se probaron alternativas que no mejoraron: separar la parte armónica (HPSS), analizar solo los breaks, los perfiles EDMA y Temperley y la votación entre variantes. Essentia y libkeyfinder no se pueden instalar en Windows con pip. Por eso se usa la votación con VirtualDJ: si las dos keys coinciden, sale ✓; si no son compatibles en la rueda (o la correlación es muy baja), queda marcada como «tonalidad dudosa» para escucharla y corregirla. Antes era así, aunque la de VirtualDJ también es una estimación y en hard techno saturado la tonalidad suele ser ambigua. Por eso se puede editar a mano y no se escribe encima de VirtualDJ.

## Género aprendido (`core/learn.py`)

Las familias fijas no saben cómo organizas tú. `learn.py` usa como ejemplos las canciones que ya están en tus carpetas. Busca los 9 vecinos más cercanos por similitud coseno sobre los estilos de MAEST, más una penalización por distancia en BPM, volumen, brillo, percusión, distorsión y proporción con kick. Cada vecino vota por su carpeta. El artista también cuenta: si ya tienes 2 o más canciones suyas (Funk Tribu, Marlon Hoffstadt, southstar…), la carpeta donde las tienes pesa un 40 % de la decisión (60 % con 3 o más), y si 3 o más están casi todas (≥ 80 %) en la misma carpeta, basta para decidir. Con eso el acierto pasó de 84 % a 87 % en una biblioteca real. La canción va sola a la carpeta ganadora si se lleva al menos `genre.learn_min_share` del voto (0,7 por defecto). Si no llega, la clasifica igual cuando coincide con la regla de estilos; si tampoco coincide, va a revisión con esa sugerencia. Si el 3.er vecino más parecido tiene un coseno de estilos menor que `SIM_MIN` (0,5), la canción no se parece a nada de tu biblioteca (reggaeton, hip hop…) y `predict` no responde, salvo que un artista con 3 o más canciones casi todas en una carpeta decida. Cuando sí responde pero la familia fija es clara y no tienes carpeta con ejemplos de ese género (ni artista fuerte), `route` no la manda a otra carpeta: la deja en revisión con esa familia como sugerencia. Los índices del modelo son `Género---Estilo`.

Medido en una biblioteca real (649 canciones, cada una dejada fuera y adivinada): las reglas fijas aciertan el 58 % y el modelo aprendido el 85 %. Con el umbral de 0,7 clasifica solo el 74 % de las canciones y acierta el 91 % de esas. Las carpetas con pocos ejemplos (Hands Up, Breaks) siguen costando.

El modelo se reconstruye cuando cambian la caché o las carpetas, así que aprende solo: mover una canción (a mano, en la revisión o en el editor) ya cuenta para la siguiente predicción. Orden de decisión: 1) artistas o palabras que enseñaste en la revisión; 2) lo aprendido; 3) las familias fijas. Se apaga con `genre.learn: false`.

## Analizador

- **Estructura** (`structure.py`): energía de graves (35–130 Hz) por compás. Break = 4 o más compases sin bajo; drop = vuelve. Grid propio (95–205 BPM) o el de VirtualDJ si encaja. La octava (medio tiempo) la decide el bombo: un tempo bajo (menos de 115) solo se duplica, y uno de 190 o más elegido por el prior (~145) solo se deja, si el flujo de graves también pega en los medios pulsos (cociente ≥ 0,5; ≥ 0,7 si el grid es de VirtualDJ). Así el reggaetón a 97 no sale a 194 y el hardcore a 100 sí sale a 200. **BPM según el género.** El grid prefiere ~145, así que reggaetón de 90 sale a 180, de 100 a 150 y hip hop de 85 a 170. Con la familia ya conocida, `analyze(y, grid, rango)` elige el BPM dentro del rango de `genres.RANGOS_BPM` (Reggaeton 78–130, Hip Hop 65–115, Cumbia 75–125) con `_bpm_por_compas`, siempre (el BPM de arriba puede estar dentro del rango y mal, p. ej. 4:3). Mide cuánto se repite el patrón: autocorrelación media del flujo de LOW, MID y HIGH, con puntaje ac(compás) + 0,5·ac(2 compases) + 0,5·ac(pulso), barriendo el rango de 0,25 en 0,25 BPM. Luego refina el grid (`_reajustar`, ±1,2 %, con preferencia por enteros); si el grid de VirtualDJ ya coincide (±1 %) se conserva con su anchor. Recalcula cues y features y devuelve `bpm_dudoso` (mejor puntaje < 0,3 o menos de 1,15 veces el segundo tempo). La electrónica no tiene rango y no cambia. La familia sale de la carpeta si es un género concreto (no «Sin clasificar») y, si no, de los estilos (suma de probabilidades ≥ `min_score`; el trap no cuenta). Como el género se sabe después de la estructura, `library.ajustar_tempo` (la usan `Analyzer.finish(path, r, carpeta)` y `library.main`) repite siempre la estructura con el rango (salvo BPM manual), conservando género y tonalidad, y guarda `tempo_revisado` (la familia) para no repetirlo; si falla, conserva el BPM, lo marca `bpm_dudoso` y no guarda `tempo_revisado`. Salsa y Ambient siempre llevan `bpm_dudoso`, y Pop y Rock desde 140 BPM: se marcan, no se corrigen. `genres.tempo_pendiente` (sin subir `ANALYSIS_VERSION`) hace que las ya analizadas de una familia con rango que aún no se revisó salgan como «sin analizar» en la Biblioteca y se recalculen con el botón normal; si hay BPM manual no se tocan, y un reanálisis (`catalog.process`) conserva lo manual, `carpeta_ok`, `tags` y `compartida` (`library.carry_over`). Hot cues: 1 Intro, 2 Entrada, 3 Break 1, 4 Drop 1, 5 Break 2, 6 Drop 2, 7 Drop 3, 8 Outro.
- **Energía** (`energy.py`): BPM, volumen, percusión, brillo, distorsión y proporción con kick, en z-scores contra tu biblioteca (`data/calibracion_energia.json`). Se calibra sola al haber 20 canciones analizadas.
- **Género** (`genre.py`): NVIDIA → PyTorch CUDA, Intel Arc → XPU, AMD/otras → ONNX Runtime + DirectML (se exporta `data/maest.onnx` la primera vez). `gpu.bat` instala el backend correcto.
- **Caché** (`data/analisis.json`): por ruta, tamaño y fecha. El flujo guarda el análisis con la ruta final, así `python -m djhub analyze` no repite trabajo.
- **VirtualDJ** (`vdj.py`): User 1 = subgénero, User 2 = energía, hot cues con nombre. Backup en `backups-djhub/` (últimos 10), escritura CRLF, no toca cues manuales, y BPM, key y grid solo con `sobrescribir_bpm_key`. Si la canción lleva `bpm_dudoso` (y el BPM no es manual) no escribe BPM ni grid, solo la tonalidad (`set_tempo_key(..., solo_key=True)`). Las canciones nuevas aparecen en `database.xml` cuando VirtualDJ las ve por primera vez: si faltan, abre VirtualDJ, deja que las cargue, ciérralo y vuelve a procesar. `database_for` busca el archivo en este orden: la ruta configurada si está en el disco de la música, `<disco>\VirtualDJ\database.xml`, la ruta configurada y `Documentos\VirtualDJ\database.xml` (carpeta real de Documentos vía `SHGetKnownFolderPath`). `/api/state` trae `dj: {target, ruta, estado}` (`detectado`, `no_encontrado` o `sin_configurar`) y `/api/djcheck` revisa una ruta suelta (también devuelve `invalido` si el archivo no es un `database.xml` de VirtualDJ). `/api/pickfile` acepta `title` y `filetypes`. Lo que DJ hub mueve (Biblioteca: editar, «Mover a…», deshacer; Sharing: sincronizar) cambia de ruta en `database.xml` con `vdj.registrar_movidas` (por ruta vieja, no por tamaño, porque al mover se reescriben los tags): con VirtualDJ abierto queda en `data/vdj_rutas_pendientes.json` (encadenando A→B→C como A→C) y se escribe en cuanto se cierra (`server._vdj_vigilar`, cada minuto) o en la próxima escritura del analizador.

## Componentes opcionales (`core/componentes.py`)

La app arranca y funciona (Biblioteca, Sharing, Descargar, organizar, exportar) sin librosa, soundfile, torch, onnxruntime ni transformers. Son dos componentes que se instalan después:

| id | Nombre | Paquetes | Tamaño aprox. |
|---|---|---|---|
| `analisis` | Analizar canciones nuevas | librosa, soundfile (y scipy, numba, scikit-learn) | 290 MB |
| `genero` | Detectar género (depende de `analisis`) | lo que decide `hardware.plan()` (torch, u onnxruntime-directml/onnx/onnxscript en AMD), transformers y el modelo MAEST | 1 GB |

- **Requisitos.** `requirements.txt` es solo la base (mutagen, numpy, pyrekordbox, ytmusicapi, boto3, pywebview; yt-dlp y ffmpeg van aparte). `requirements-analisis.txt` es el componente `analisis` (igual a `PAQUETES_ANALISIS`); el de `genero` lo instala `hardware.install(plan)`. `setup.bat` (desarrollo) instala todo. `imageio-ffmpeg` ya no se instala: `audio.ffmpeg_exe` y `organizer.ffmpeg_exe` usan el `ffmpeg` del PATH o de `<app>/bin`, y solo prueban imageio si está.
- **Importaciones.** Lo pesado se importa dentro de la función que lo usa (`structure` y `key` con librosa; `genre` con torch y transformers). Importar el servidor, el catálogo, el pipeline, Sharing o los exportadores no los carga (lo comprueba `tests/test_componentes.py` en un subproceso con esos módulos bloqueados).
- **Estado.** `estado()` -> lista de `{id, nombre, descripcion, tamano_mb, instalado, depende_de}`; `instalado` se detecta con `importlib.util.find_spec`, sin archivos marcadores. `exigir(id)` levanta `ComponenteFaltante(id)` («Necesita Analizar canciones nuevas») y `faltante(*ids)` devuelve el primer id que falta.
- **Instalación.** `instalar(id, log)` usa `<app>/bin/uv.exe` (`uv pip install --python <python>`) y, si no está, `python -m pip`. `genero` instala antes `analisis`, corre `hardware.install` y descarga/exporta el modelo en un subproceso (`genre.load_model`, que crea `data/maest.onnx` en AMD). `iniciar(id)` lo corre en un hilo e `instalacion()` da el avance: `{id, estado, lineas, ultima, error}`, con `estado` en `""`, `instalando`, `listo` o `error`. Una instalación a la vez; no hay «quitar».
- **Sin el componente.** `Analyzer` y `library.main` exigen `analisis`; sin `genero` analizan sin subgénero. El pipeline descarga y organiza igual (sin analizar, con una nota); `catalog.process` solo lee lo ya analizado. `start_run` y `start_library` responden `{"ok": false, "falta": "analisis", "error": "Necesita Analizar canciones nuevas"}` si el usuario pidió analizar. Leer lo analizado, Sharing y exportar a VirtualDJ/rekordbox no los necesitan.
- **Endpoints** (con el token de sesión): `GET /api/componentes` -> `{componentes: estado(), instalacion: instalacion()}`; `POST /api/componentes/instalar {id}` -> `{ok, id}` (con `ya: true` si ya estaba) o `{ok: false, error}`. El avance se consulta con `GET /api/componentes`.
- **Interfaz** (`ui/static/index.html`): carga `GET /api/componentes` al abrir (y al abrir Ajustes), muestra «Instalar herramientas» bajo la barra de Descarga cuando falta alguno y la fila `#s_comprow` en Ajustes → Equipo y registro. El modal en `#confirm` lista casillas con dependencias (`genero` marca `analisis`), consulta cada 800 ms mientras instala actualizando solo el texto de estado y el log plegable sin repintar el diálogo, y muestra `#compn` al seguir en segundo plano. Al activar Análisis, Hot cues, Detectar género (`#s_genre`) o recibir `{falta}`, pide confirmación e instala antes de continuar; mientras `genero` no está instalado, guardar Ajustes conserva el valor previo de `analyzer.genero`. Las notas de descargas sin analizar ofrecen el botón **Instalar**.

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

Además ajusta los procesos de análisis a los núcleos y la RAM. `setup.bat` corre `python -m djhub hardware --install`, que instala el backend (más transformers) y guarda el resultado en la config; la app usa el mismo plan para instalar el componente `genero`. La app muestra lo detectado en el asistente y en ajustes.

## Exportar y compartir (`exporters.py`)

**rekordbox XML.** Formato `DJ_PLAYLISTS`. Cada `TRACK` lleva `Location` (`file://localhost/` más la ruta codificada), `AverageBpm`, `TEMPO` (primer compás ≥ 0, `Battito=1`, para que el grid quede en el "1"), 8 hot cues `POSITION_MARK Num=0..7` con nombre y color y sus memory cues (`Num=-1`), `Genre` = carpeta, `Comments` = energía + subgénero y `Grouping` = `E01`–`E10`. Las listas van por carpeta, bajo `DJ hub`. Los formatos que rekordbox no admite (`.opus`, `.ogg`, `.wma`…) quedan fuera (`admite_rekordbox`) y se avisa cuántos son; los nombres van al registro.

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

## Sharing (`sharing/`)

Biblioteca compartida entre varias personas sobre un bucket de Cloudflare R2 propio (el plan gratis alcanza para ~10 GB) o sobre una carpeta de Google Drive de quien la crea (el espacio de su cuenta). Gratis, sin servidor nuestro y sin cuentas de DJ hub: la persona que crea la biblioteca pone el almacenamiento; las demás entran con un código. Los dos backends conviven (`backend` de la conexión: `r2`, `drive` o `local`).

**Módulos**
- `storage.py`: `Storage` (`list`, `put_file`, `put_json`, `get_file`, `get_json`, `delete`, `exists`), `R2Storage` (boto3 con pool de 16 conexiones y SHA-256 al vuelo en `get_file_sha256`) y `LocalStorage` (una carpeta, para pruebas). `AccesoDenegado` = acceso revocado o sin permiso.
- `cloudflare.py`: toda la API REST de Cloudflare (verificar token, cuentas, bucket, tokens por bucket) y el enlace prellenado del token.
- `drive.py`: toda la API de Google Drive v3 (cliente con HTTP keep-alive por hilo vía `http.client`, reintentos respetando `Retry-After` y señal de límites, subida en una petición `multipart`/`media` hasta 5 MB y reanudable en trozos de 16 MiB con avance por socket de 512 KiB, descarga directa en streaming de 1 MiB con reanudación y SHA-256 al vuelo, permisos y `DriveStorage` con caché de carpetas e IDs) y el OAuth de escritorio. `drive_login.py`: la sesión de inicio de sesión con Google que consulta la interfaz.
- `secrets.py`: llaves cifradas con DPAPI en `config/sharing.json` (fuera de Windows, base64 con aviso) y el cifrado simple de las credenciales al cambiar un rol.
- `index.py`: hashes SHA-256 de las canciones locales (`data/sharing_index.json`).
- `sync.py`: el motor (`instancia()` es único por proceso): comparar (catálogo en hasta 12 hilos), subir (cola persistente en `data/sharing_estado.json` con guardado espaciado, pausa y concurrencia adaptable: 6→8 hilos en Drive frenando hasta 2 ante `429`, 8 en R2), bajar (hasta 10 descargas en paralelo, progreso en bytes, SHA-256 al vuelo, `cache.merge` por lotes y precarga de IDs en Drive), descartar, publicar mi organización, sincronizar con otra persona y el vigilante.
- `invites.py`: invitar (código `djhub1:` de Cloudflare o `djhub2:` de Drive), unirse, miembros, cambiar rol y revocar. `edits.py`: ediciones manuales compartidas y sugerencias. Lo editado a mano antes de subir viaja también como base en `analisis/<hash>.json` (la edición pisa al valor automático, no queda otro).
- `vdj_config.py`: exportar, filtrar e importar la configuración de VirtualDJ (`Mappers/*.xml`, `Pads/*.xml` y ajustes seguros de `settings.xml`, excluyendo `audioConfig`, `internet`, `broadcast`, `record`, rutas locales, ventanas y claves de cuenta/máquina) desde la carpeta de VirtualDJ (`vdj.vdj_home()`, que incluye `%LOCALAPPDATA%\VirtualDJ` y `Documentos\VirtualDJ`) o desde un respaldo `.zip`. Al aplicar exige VirtualDJ cerrado, guarda respaldo en `backups-djhub/config-YYYYMMDD-HHMMSS/`, avisa si cambia el `lastUsedBuild` y fusiona `ajustes` sobre el `settings.xml` local sin pisar cuenta ni audio.

**Nube** (claves del bucket): `biblioteca.json`, `miembros/<id>.json`, `canciones/<hash>.<ext>`, `analisis/<hash>.json`, `usuarios/<nombre>/ediciones.json`, `usuarios/<nombre>/descartadas.json`, `usuarios/<nombre>/organizacion.json` y `usuarios/<nombre>/configuracion/virtualdj/paquete.json`. Roles: listener (solo lee), producer (sube) y manager (además invita, cambia roles y revoca; lleva el token del creador). Cambiar un rol crea un acceso nuevo y la otra persona lo adopta sola al sincronizar.

**Comparación.** Local contra nube por hash y, si no coincide (escribir tags lo cambia), por copia exacta (título, versión y duración ±`dup_tolerance_s`). «¿Ya la tengo?» mira toda la biblioteca, también las carpetas de `sharing.excluir`: excluir es no subir, no hacer como que no la tienes. Por eso lo que está en una carpeta excluida cuenta como «En los dos» y no se baja repetido, pero no entra en «Solo en tu PC». Bajar nunca borra ni pisa nada local; las canciones entran a la caché con su análisis, sin reanalizar.

**Organización por persona.** El audio va junto en la nube (por hash); cómo lo ordena cada quien va aparte, en `usuarios/<nombre>/organizacion.json` = `{actualizado, canciones: {hash: {carpeta, artista, titulo, duracion}}}`. Solo lo escribe su dueño. Incluye toda la biblioteca analizada, también lo de `sharing.excluir` (no se sube, pero el otro puede ordenar como tú lo que ya tiene), menos `sharing.privadas` y las carpetas técnicas. `publicar_organizacion()` corre en cada vuelta del vigilante y al terminar una subida, y solo escribe si cambió (firma SHA-256 en `data/sharing_estado.json`, `org_firma`). Un rol sin permiso de escribir la omite, como las ediciones. Lo que viene de la nube no es de fiar: la carpeta pasa por `_carpeta_segura` (sin separadores ni carpetas técnicas).

**Destino al bajar.** `bajar(hashes, destino=None)`: `None` o `"sin_clasificar"` lo deja en «Sin clasificar» (también con `auto_bajar`); con el nombre de un miembro va a la carpeta que esa persona le dio (por hash o por copia exacta) y, si no la tiene o es «Sin clasificar», a «Sin clasificar».

**Sincronizar con una persona** (una sola vez, con vista previa). `plan_sincronizar(miembro)` empareja mis canciones con su organización (hash o copia exacta) y devuelve `{mover, bajar, no_en_nube, quedan, sin_cambio, bytes_bajar}`. Mueve solo si su carpeta difiere de la mía y no es «Sin clasificar»; nunca mueve canciones mías de carpetas excluidas; baja lo suyo que no tengo y está en la nube (sin lo que descarté); lo que solo tengo yo se queda. `sincronizar(miembro)` primero mueve con `catalog.edit(ruta, {folder})`, la misma vía que «Mover a…» de la Biblioteca (renombra, reescribe tags, marca la carpeta como manual y actualiza la caché de análisis; si el nombre ya existe en el destino no la pisa y lo informa), luego baja con `destino=miembro`, cambia la ruta de lo movido en `database.xml` de VirtualDJ (`VdjDatabase.mover`, con backup; con VirtualDJ abierto no empieza, porque lo pisaría al cerrarse), exporta una sola vez y vuelve a publicar la organización. `resumen_plan` es la versión liviana para la interfaz.

**Servidor** (`ui/server.py`, `sharing_api`). Todo con `X-Token` y después de `config_ok`. Errores: `{ok:false, error, codigo?, url?}` con `codigo` en `token_invalido`, `r2_no_activado` (con `url`), `revocado`, `sin_internet`, `nombre_en_uso` o `codigo_invalido`.
- `get_state.sharing`: resumen ligero, sin red (configurado, biblioteca, rol, permisos, error, `subida`, `bajada`, `sincronia`, contadores de la última comparación, `para_bajar_n`, `sugerencias`, `backend`).
- GET: `/api/sharing` (estado completo y última comparación en caché), `token_url`, `resumen_subida?excluir=A,B` (con `&faltan=1` cuenta solo lo que no está en la nube ni en la cola), `carpetas`, `miembros`, `sugerencias?ruta=`, `organizaciones` (quién publicó la suya, sin contarte a ti), `sincronizar_plan?miembro=` (conteos, resumen por carpeta destino y unas filas de muestra) y `vdj` (resumen del VirtualDJ local y configuraciones compartidas).
- POST: `comparar` (con red), `verificar_token`, `crear`, `decodificar`, `unirse`, `primera_subida`, `carpetas_subida` (cambia `sharing.excluir` y encola lo que falta de las carpetas elegidas con `Sharing.cambiar_carpetas`; no borra nada de la nube), `subida` (pausar, reanudar, reintentar), `subir`, `bajar` (acepta `destino`), `sincronizar`, `descartar`, `ajuste`, `invitar`, `rol`, `revocar`, `usar_la_suya`, `vdj/publicar` (`{items?, zip_path?}`), `vdj/aplicar` (`{miembro, items?}`), `salir`.
- `bajar` entra a la cola de trabajos (tipo `sharing`, una fila por canción) y exporta una sola vez al terminar. `sincronizar` también entra a la cola y muestra «Moviendo N de M» y «Bajando N de M» en la fase del trabajo.
- `salir` desconecta este PC: detiene vigilante y subida y borra `config/sharing.json` y `data/sharing_*.json`. No toca la nube (ni siquiera si eres el creador) ni la música; sirve, por ejemplo, para pasar de la nube local de pruebas a Cloudflare.
- Crear o unirse relee la conexión (`recargar()`) y arranca el vigilante; no se puede crear ni unirse si ya hay una biblioteca.

**Drive.** Cada biblioteca es una carpeta «DJ hub - <nombre>» en el Drive de quien la crea; las claves del almacenamiento son subcarpetas y archivos dentro de ella (`DriveStorage`). Necesita `sharing.drive.client_id` y `sharing.drive.client_secret` (un cliente OAuth de tipo «aplicación de escritorio», con el alcance `drive`) en `config.json`; sin `client_id` falla con «Falta configurar Google Drive en DJ hub». `ajustes()` nunca los devuelve.
- *Login:* `POST drive/iniciar` abre el navegador del sistema en Google (OAuth con PKCE y `state`; un servidor local en `127.0.0.1` recibe el código), un hilo lo cambia por tokens y la interfaz consulta `GET drive/estado`. El refresh token queda cifrado con DPAPI en `config/sharing.json` junto con el correo; con la app de Google en modo de prueba caduca a los 7 días y se vuelve a entrar con `drive/reconectar` (`SesionCaducada`).
- *Invitar:* el manager escribe el correo de Google y el rol. DJ hub comparte la carpeta con ese correo (`listener` es lector; `producer` y `manager`, editor, sin correo de aviso de Google) y guarda `permission_id`, correo y rol en `miembros/<id>.json`. El código `djhub2:` (base64url de `{v, root_id, nombre_biblioteca, rol, id_invitacion}`, y `es_para_mi`/`nombre` para tu otro PC) no lleva llaves ni secretos: el acceso lo da el permiso de Drive de la cuenta invitada. Se valida estrictamente (tipos, longitudes, id de Drive y de invitación).
- *Unirse:* la persona entra con su propia cuenta de Google; DJ hub comprueba con `files.get` sobre la carpeta que esa cuenta tiene acceso (si no: «Esta cuenta de Google no tiene acceso a la biblioteca…») y toma el rol de `miembros/<id>.json`. `files.list` sobre una carpeta sin acceso devuelve una lista vacía y no un error, por eso `DriveStorage` comprueba la raíz (`verificar_raiz`) cuando algo sale vacío o ausente: sin acceso, `AccesoDenegado` «Ya no tienes acceso a esta biblioteca».
- *Roles y revocar:* cambiar un rol actualiza el permiso (solo si pasa de lectura a escritura o al revés) y `miembros/<id>.json`; revocar elimina el permiso y el miembro. Es **inmediato**: no hay período de gracia ni `ack` (`gracia_rol_dias` y las llaves nuevas solo aplican a Cloudflare). La otra persona toma el rol nuevo al sincronizar (`adoptar`).
- *Límites:* quien administra roles de verdad es quien creó la biblioteca (dueño de la carpeta). Un manager invitado solo puede invitar o revocar si Drive le deja compartir (los editores pueden por defecto en «Mi unidad»); si lo niega, «Solo quien creó la biblioteca puede invitar». El correo de cada miembro queda en `miembros/<id>.json`, que leen todos los miembros. Lo que sube cada persona gasta el espacio de su cuenta, y los editores pueden borrar archivos de la carpeta.
- *Rutas* `POST /api/sharing/drive/`: `iniciar` ({abrir?}), `cancelar`, `crear` ({nombre_bib, mi_nombre}), `unirse` ({codigo, mi_nombre?}), `reconectar`, `invitar` ({correo, rol, es_para_mi?, nombre?}) y `revocar` ({id}); `GET drive/estado` → `{ok, configurado, estado: inactivo|esperando|listo|error, correo, error?}`. `crear`, `unirse` y `reconectar` usan el login ya «listo» y lo consumen al terminar bien. `decodificar` acepta los dos tipos de código (`backend`); `rol` y `miembros` sirven igual para Drive. Códigos de error nuevos: `drive_sin_configurar` y `drive_sesion_caducada`.

**Hilos.** Subida (arranca al encolar o al abrir la app con `retomar()`), vigilante (revisa la nube al abrir y cada `sharing.cada_min`; baja solo con `auto_bajar`, si no avisa) y subida de ediciones (un hilo corto tras editar una canción a mano).

**Ganchos.** Al terminar el análisis de una canción (`pipeline.organize_stage`) y de un lote de la Biblioteca con análisis (`catalog.process`), `pipeline.compartir_auto` la encola si hay biblioteca y `auto_compartir` está activo. Al mover una canción (`organizer.moved_cache` o `catalog.edit` → `pipeline.compartir_al_mover` → `Sharing.al_mover`) de una carpeta que no se sube a una que sí, también se encola; entre dos carpetas que ya se suben no hace nada. Al editar a mano (`/api/library/edit` y `/bulk`), `sharing_subir_ediciones`.

**Config `sharing.*`:** `drive.client_id` y `drive.client_secret` (Google Drive), `backend` (`r2`; `local` es un modo oculto de pruebas: la nube es una carpeta y aparece `/api/sharing/crear_local`), `excluir` (carpetas que no se suben), `privadas` (carpetas que tampoco salen en tu organización publicada; por defecto `Propias`), `auto_compartir`, `auto_bajar`, `cada_min`, `ver_sugerencias`, `gracia_rol_dias`. La conexión y las llaves van en `config/sharing.json`, no en `config.json`.

**Pruebas:** `tests/test_sharing.py`, `test_sharing_invites.py`, `test_sharing_organizacion.py` (motor, contra carpetas), `test_sharing_server.py` (endpoints por HTTP con varios «PCs» temporales), `test_sharing_drive.py` (cliente y almacenamiento de Drive), `test_sharing_drive_flow.py` (invitar, unirse, roles, revocar y rutas, con `fake_drive_cuentas.py`, un Drive falso con varias cuentas y permisos) y `test_sharing_vdj_config.py` (exportación, filtrado, respaldo zip, fusión segura y rutas de configuración de VirtualDJ). Nada toca la nube real ni el VirtualDJ real.

**Falta verificar con una cuenta real de Google Drive:** todo el backend se probó solo contra un Drive falso; la lista de comprobaciones está en [MEJORAS.md](MEJORAS.md) («Sharing con Drive: probar con Google real»). Cómo crear el cliente OAuth: [DESPLIEGUE.md](DESPLIEGUE.md).

**Falta verificar con una cuenta real de Cloudflare:** las claves del enlace prellenado del token (`TOKEN_PERMISSION_KEYS`; si no sirven, el asistente muestra la lista de permisos), el nombre de los grupos de permisos de R2, el tiempo que tarda un token nuevo en funcionar, y la subida y bajada multipart con `R2Storage` real.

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
| `analyzer.virtualdj_home` | carpeta principal de VirtualDJ (vacío = la del registro); ahí van las listas, en `MyLists` |
| `analyzer.agregar_nuevas` | crear en VirtualDJ las canciones que todavía no vio (por defecto sí) |
| `analyzer.genero`, `analyzer.escribir_cues`, `analyzer.procesos` | modelo de género, hot cues, procesos de CPU |
| `yt_umbral`, `yt_music` | puntaje mínimo para bajar solo un equivalente que no es exacto; usar YouTube Music como primera fuente |
| `yt_duration_tolerance_s`, `yt_max_diff_s`, `yt_candidates`, `yt_dur_max_s` | tolerancias de la búsqueda; duración máxima de un equivalente cuando SoundCloud no da la suya |
| `parallel_downloads` | descargas a la vez |
| `aliases`, `omit_artists`, `strip_labels`, `strip_patterns` | limpieza de nombres |
| `min_duration_s`, `dup_tolerance_s` | previews y copias exactas |
| `sharing.*` | ver Sharing |

El estado de cada biblioteca vive en `<base_dir>/_config/`: `meta.json` (metadatos de lo descargado), `descargadas*.txt` (para no repetir descargas), `review.json` (cola de revisión) e `index.json` (caché de duraciones).

## Consola

```
python -m djhub                     app en el navegador (127.0.0.1:8765, con token)
python -m djhub --app               app en su propia ventana (pywebview)
python -m djhub --solo-servidor     desarrollo: solo el servidor, imprime la URL (sin ventana)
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
- La guía DJ huh? puede venir de internet: va en su propio puerto (otro origen), sin token y con CSP restrictiva, para que su JavaScript no pueda llamar a la API de la app. Ver «Guía DJ huh?».
- Nada se borra: las repetidas van a `_papelera/<fecha>/`.
- `database.xml` se valida antes de reemplazarlo y siempre queda un backup.

## Contribuir

1. `python -m venv .venv` y `pip install -r requirements.txt -r requirements-analisis.txt` (o `setup.bat`, que además instala el género).
2. Pruebas: `python -m unittest discover -s tests -v`.
3. Mantén el código sin rutas ni nombres personales: todo lo configurable va en `config.example.json`.
4. Commits pequeños, uno por cambio.
5. Para cambios en el matching de YouTube, agrega el caso a `tests/fixtures/youtube_cases.json` (mejor si es grabado).
