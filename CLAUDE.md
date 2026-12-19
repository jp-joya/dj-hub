# DJ hub · guía para Claude Code

App local y gratis para DJs (Windows primero, para música electrónica: techno, hard techno, psytrance…). Descarga de SoundCloud y YouTube, limpia y clasifica por género, analiza BPM, tonalidad, energía y hot cues, y exporta a VirtualDJ y rekordbox. Nació de dos herramientas separadas (el organizador y djtag) que hoy viven juntas en el paquete `djhub`. Todo el texto de la app, los commits y la documentación va en **español**.

Datos personales del usuario (equipo, rutas, biblioteca): `CLAUDE.local.md`, que es local y está fuera de git.

## Cómo trabajar con el usuario

- Respuestas cortas y directas. Iterar rápido hacia algo que funcione.
- Gratis, local y con la menor IA posible: el trabajo mecánico lo hacen los scripts de Python; la IA solo resuelve lo dudoso (la cola corta de revisión), con un modelo ligero.
- La herramienta se comparte con otras personas: textos generales, sin datos personales, instalable sin conocimientos técnicos.

## Funciones nuevas: de la idea a la implementación

Toda función nueva pasa por un ida y vuelta con el usuario **antes** de escribir código:

1. **Idea.** El usuario la cuenta como le salga, aunque sea vaga.
2. **Propuesta.** Interpreta qué problema resuelve y para quién. Revisa qué existe ya en el código (con el `explorador`, si hace falta) y devuelve:
   - lo que entendiste, en una o dos líneas;
   - una o tres opciones con pros, contras y costo (dinero, trabajo, mantenimiento), y tu recomendación;
   - lo que se reutiliza del código actual;
   - **preguntas concretas** sobre lo que falta decidir: pocas, y las que más cambian el diseño primero.
   Todavía sin código.
3. **Refinamiento.** El usuario corrige y decide, y tú devuelves la propuesta ajustada. Cada ronda dice qué cambió, qué quedó decidido y qué falta. Se repite hasta que el usuario dé el diseño por cerrado.
4. **Destino.** El usuario elige:
   - **Roadmap:** se escribe o actualiza en `docs/ROADMAP.md` con las secciones *Para qué*, *Hoy*, *Decisiones*, *Cómo funcionaría*, *Por decidir*, *Etapas* y *Criterio de éxito*.
   - **Implementar:** sigue «Forma de trabajo». Al terminar, la idea sale del roadmap y se documenta donde corresponda.

**Reglas**
- No implementes sin un «sí» explícito al diseño.
- Si la idea ya está en el roadmap, cada ronda la **actualiza ahí mismo**: reemplaza lo que cambió y no agregues versiones al final.
- Para editar `docs/ROADMAP.md`, cambia solo la sección de la idea. No reescribas el archivo entero: otras sesiones pueden haber agregado secciones.
- Lo que el usuario descarta se borra de la propuesta; no se arrastra como alternativa.

## Arreglos, mejoras y deuda técnica

Lo que no es una función nueva (un bug, pulido de interfaz, integración, deuda técnica) va en `docs/MEJORAS.md`, no en el roadmap. **En la duda:** si necesita opciones de diseño, es una función y va al roadmap; si se resuelve con un cambio acotado, es una mejora.

- **Anotar:** cada entrada lleva *Hoy*, *Qué cambiar*, *Criterio de éxito* y un tamaño (chico o mediano). Para anotarla basta con describirla en una o dos líneas, sin ronda de opciones.
- **Implementar:** el plan se confirma en un solo mensaje y luego se sigue «Forma de trabajo». Al terminar, la entrada sale de `docs/MEJORAS.md`.
- **Lo que encuentres al trabajar:** un bug o deuda fuera del pedido actual no se arregla sin avisar. Se anota en `docs/MEJORAS.md` y se menciona al cerrar.
- Igual que con el roadmap, edita solo la entrada que corresponde, sin reescribir el archivo.

## Forma de trabajo: orquestador y workers

La sesión principal (Opus) **interpreta, planea, delega, verifica e integra**. La lectura de código y la implementación la hacen workers en Sonnet, definidos en `.claude/agents/`:

| Agente | Para qué | Puede editar |
|---|---|---|
| `explorador` | Responder una pregunta sobre el código: dónde está algo, cómo funciona, qué tocar | No |
| `implementador` | Hacer un cambio ya planeado: código, pruebas y documentación afectada | Sí, pero sin commit ni release |

**Flujo de cada pedido**
1. **Interpretar.** Reformula el pedido en una línea y decide qué significa «terminado». Pregunta solo si no hay una lectura más probable; si la hay, sigue y di qué supusiste.
2. **Explorar.** Si hace falta entender el código, manda al `explorador` con preguntas concretas. Varias preguntas independientes van en paralelo, en un mismo mensaje.
3. **Planear.** Divide en tareas pequeñas, con archivos y criterio de terminado. Si el cambio toca varios módulos, la interfaz o datos del usuario, muestra el plan antes de implementar.
4. **Delegar.** Cada tarea va al `implementador` con un brief completo, porque el worker **no ve esta conversación**:
   - el objetivo;
   - los archivos y funciones, con `archivo:línea`;
   - lo que ya se sabe;
   - el criterio de terminado;
   - lo que no debe tocar.
   Las tareas independientes van en paralelo, pero **nunca dos implementadores sobre los mismos archivos**.
5. **Verificar.** El reporte del worker no es prueba. Revisa `git diff --stat` y las partes clave del diff, y que las pruebas pasen. Si algo falla, devuélvelo al mismo worker (`SendMessage`) en vez de crear uno nuevo.
6. **Cerrar.** Revisa la documentación (ver «Documentación»), haz un commit por cambio y reporta en pocas líneas qué cambió y qué quedó sin verificar.

**Cuándo no delegar.** Lo que se resuelve con pocas llamadas (un grep puntual, un cambio de una línea, git, leer un archivo corto que ya sabes cuál es) hazlo tú directo: crear un worker cuesta más que eso.

**Ahorro de tokens**
- No leas archivos grandes enteros: `ui/static/index.html` (~3.300 líneas), `core/organizer.py` (~1.500) y `ui/server.py` (~1.100). Usa Grep y rangos.
- Nunca busques en `data/` (1,2 GB, incluye el perfil de WebView2 en `data/ventana/`), `.venv/`, `instalador/Output/` ni `__pycache__/`.
- Pide a los workers conclusiones con `archivo:línea`, no volcados de código.
- Una tarea grande terminada es buen momento para que el usuario abra una sesión nueva: `CLAUDE.md` lleva el contexto, no la conversación.

**Datos reales del usuario.** Nada de pruebas sobre la biblioteca real ni sobre `database.xml` de VirtualDJ sin confirmación. Usa `--dry-run`, `--no-escribir`, `--limite` o los fixtures de `tests/`. Lo mismo vale para cualquier acción hacia afuera: push, releases y mensajes. Un servidor de prueba (`python -m djhub.ui.server --solo-servidor`) lleva **`DJHUB_CONFIG` y `DJHUB_DATA`** apuntando a una carpeta de prueba: con solo la config comparte `data/` (análisis, estado de Sharing) con la app real.

## Estructura

- `djhub/`: el paquete. Entrada en `__main__.py`: `python -m djhub --app` abre la ventana, y `run`, `organize`, `analyze`, `hardware`, `export`, `import`, `recuperar` y `mover-rutas` funcionan por consola (ver el docstring).
  - `core/`: pipeline, cola, links, YouTube, organizador, catálogo, géneros, aprendizaje, faltantes, VPN, avisos, actualización de yt-dlp, `app_update.py` (autoactualización) y `huh.py` (guía DJ huh?).
  - `analyzer/`: audio, estructura (grid, secciones, cues), energía, tonalidad, género (MAEST), VirtualDJ, recuperación y reubicación.
  - `ui/server.py` (servidor en `127.0.0.1` con token por sesión) y `ui/static/index.html` (HTML, CSS y JS sin framework ni build).
  - `exporters.py` (rekordbox XML, paquetes), `share/` (scripts que van dentro de los paquetes), `hardware.py`.
- `config/config.example.json`: la única config que va en git. `config/*.json` y `data/` (análisis, calibración, `maest.onnx`, caché) son locales.
- `design-system/dj-hub/MASTER.md`: reglas visuales. Los tokens viven en `djhub/ui/static/tokens.css`. Léelo antes de tocar la interfaz (ver «Interfaz»).
- `instalador/`: `DJhub.iss` (Inno Setup 6), `instalar.ps1` (descarga Python con uv, librerías, ffmpeg y el modelo) y `launcher/DJhub.cs` (lanzador en C#).
- `skill/SKILL.md`: skill `organizador-musica-dj` para resolver las dudas del organizador.
- `docs/`: `TECHNICAL.md` (arquitectura y detalle por módulo), `USO.md`, `ROADMAP.md` (funciones nuevas), `MEJORAS.md` (arreglos y deuda técnica), `DESPLIEGUE.md` (versiones y releases).

## Cómo funciona (lo que no hay que romper)

**Organizador** (`core/organizer.py`)
- Solo van a `_papelera/` las copias exactas: mismo título, misma versión y duración a ±2 s (`dup_tolerance_s`). Las versiones distintas se conservan.
- Los previews de ~30 s no entran a la colección.
- `.webm` y `.opus` se convierten a m4a.
- El nombre queda como `Artista - Título`.
- **Género**: se decide por palabras clave, artistas y sellos de la config, más lo que aprende de cómo ordena el usuario (`core/learn.py`) y MAEST (cada estilo cuenta con su género padre de Discogs). Lo que no se parece a nada de su biblioteca no se manda a una carpeta cualquiera, y una familia clara sin carpeta propia va a revisión. Lo dudoso va a la cola de revisión.

**Analizador** (`analyzer/`)
- **Estructura** (`structure.py`): energía de graves (35–130 Hz) por compás, en dB.
  - Un compás es «full» si está a menos de 5 dB del nivel típico.
  - Break = 4 compases o más sin full.
  - «Stop» = el bajo cae más de 20 dB, aunque sea 1 compás.
  - Todo se alinea a compases y frases.
- **Grid**: se usa el de VirtualDJ si encaja con el audio. Si no, uno propio: barrido de 95 a 205 BPM, con preferencia por ~145 y por BPM enteros; duplica (medio tiempo) solo si el bombo también pega en los medios pulsos. Las familias lentas (reggaeton, hip hop, cumbia) tienen un rango de BPM dentro del cual se elige el tempo por repetición de compás; la electrónica no tiene rango y no se toca.
- **Energía** (1–10): combina BPM percibido, volumen, densidad de percusión, brillo, distorsión y proporción de kick. Se calibra contra la biblioteca para que dé una distribución en campana.
- **Género**: MAEST (`mtg-upf/discogs-maest-30s-pw-73e-ts`, 400 estilos de Discogs) sobre ventanas de 30 s en los drops. El extractor de espectrograma está replicado en `genre.py`, sin código remoto. Licencia CC BY-NC-SA: **uso no comercial**.
- **8 hot cues con nombre**, siempre en el mismo pad: 1 Intro, 2 Entrada, 3 Break 1, 4 Drop 1, 5 Break 2, 6 Drop 2, 7 Drop 3, 8 Outro (16 compases antes del final del kick).
- **GPU** (`hardware.py`): NVIDIA usa PyTorch con CUDA, Intel Arc usa XPU, y AMD (u otra GPU en Windows) usa ONNX Runtime con DirectML; para este último el modelo se exporta a `maest.onnx` la primera vez. PyTorch con ROCm no soporta RDNA2 en Windows.

**VirtualDJ** (`analyzer/vdj.py`)
- User 1 = subgénero, User 2 = energía `01`–`10`, hot cues en los pads 1–8.
- Las listas van a `MyLists` de la carpeta principal de VirtualDJ (registro `HomeFolder`), no junto a `database.xml`, que es solo la base de datos por disco. Con `DJHUB_DATA` (pruebas) no se escriben salvo que `analyzer.virtualdj_home` fije otra carpeta.
- VirtualDJ tiene que estar cerrado: si está abierto, pisa el archivo al salir. La herramienta lo detecta.
- Antes de escribir hace un backup en `backups-djhub/` junto a `database.xml` (guarda los últimos 10). Escribe a un `.tmp`, lo valida y recién ahí lo reemplaza. Usa saltos de línea CRLF.
- No pisa los cues manuales (salvo con `--forzar-cues`). BPM y tonalidad solo se sobrescriben si la config lo pide (`sobrescribir_bpm_key`); con `bpm_dudoso` (y BPM no manual) se escribe solo la tonalidad.
- Reconecta las canciones que el organizador movió de carpeta, para que no pierdan su historial. Lo que se mueve desde la Biblioteca o con «Sincronizar» cambia de ruta en `database.xml` (`vdj.registrar_movidas`); con VirtualDJ abierto queda pendiente en `data/vdj_rutas_pendientes.json` y se escribe al cerrarlo.

**Guía DJ huh?** (`core/huh.py`, `ui/static/huh.html`)
- Se sirve en su propio puerto (otro origen) y sin token: su HTML puede venir de internet y no debe poder leer el token ni llamar a la API de la app. No la sirvas desde `H`.
- Cada cambio de `huh.html` sube `djhuh-version`; si no, las apps no lo toman. Se publica en la rama `guia` (ver `docs/DESPLIEGUE.md`).

**Sharing** (`sharing/`)
- La nube nunca borra música local, y bajar nunca pisa un archivo: si el nombre choca, «(compartida)».
- Cada persona escribe solo en lo suyo (`usuarios/<nombre>/`, `miembros/<id>.json` lo escriben los *managers*): no hay un archivo central que dos puedan pisar.
- La organización de carpetas va por persona en `usuarios/<nombre>/organizacion.json`; lo bajado va por defecto a «Sin clasificar» y «Sincronizar» nunca mueve desde carpetas excluidas ni hacia «Sin clasificar».
- Las llaves van cifradas con DPAPI en `config/sharing.json`. Todo lo de la API de Cloudflare vive en `sharing/cloudflare.py` y lo de la API de Google Drive en `sharing/drive.py`.
- Las pruebas usan `sharing.backend: "local"` (una carpeta como nube), nunca Cloudflare real.

## Interfaz

- Todo cambio de interfaz o de experiencia de uso (pantallas, componentes, estilos, textos de pantalla, animaciones) pasa por la skill `ui-ux-pro-max`: se diseña o revisa con ella contra `design-system/dj-hub/MASTER.md` **antes** de implementarlo. En el brief al `implementador` van las reglas de la skill y de `MASTER.md` que aplican.
- Solo se usan los tokens de `tokens.css`: nada de colores, radios, espaciados ni duraciones escritos a mano. Si falta un valor, se agrega como token y se documenta en `MASTER.md`.
- Si un cambio deja `MASTER.md` desactualizado (un componente, patrón o token nuevo), se actualiza en el mismo commit.
- **Mensajes cortos y genéricos**, como en una app normal: estados, avisos y toasts dicen lo que le importa al usuario («Ya la tienes», «No disponible en tu país»), no cómo pasó por dentro (de qué fuente vino, qué archivo, qué paso). El detalle técnico va al panel de detalle o al log, no al texto visible.

## Desarrollo

- Entorno: `setup.bat` crea `.venv` e instala dependencias; `djhub.bat` abre la app.
- Lo pesado (librosa, soundfile, torch, onnxruntime, transformers) es opcional (`core/componentes.py`) y se importa solo dentro de la función que lo usa, nunca arriba de un módulo que cargan el servidor, el catálogo, Sharing o los exportadores. Si falta un componente, se avisa con `ComponenteFaltante` (o `{"falta": id}` hacia la UI); la lectura, Sharing y exportar no lo necesitan.
- Pruebas: `.venv\Scripts\python -m unittest discover -s tests` (con `PYTHONUTF8=1`). pytest no está instalado en el `.venv`. Una prueba que importe el servidor o Sharing pone `DJHUB_SIN_AVISOS=1` al inicio del archivo: si no, los trabajos terminados lanzan avisos reales de Windows.
- Si cambias el matching de YouTube, agrega el caso a `tests/fixtures/youtube_cases.json`.
- Para reemplazar un archivo (escritura atómica) usa `config.reemplazar(tmp, destino)`, no `os.replace`: en Windows el destino puede estar abierto un instante por otro hilo o el antivirus y falla con «Acceso denegado».
- Nada de rutas ni nombres personales en el código: lo configurable va en `config.example.json`.
- Nunca borrar música: lo descartado va a `_papelera/`. Lo editado a mano no lo pisa un reanálisis.
- Commits pequeños, en español, uno por cambio.
- Con `.git` presente, la autoactualización solo avisa (`is_dev()`), no instala.

## Documentación

Cada documento tiene un público y un contenido. Que no se pisen:

| Archivo | Para quién | Qué va |
|---|---|---|
| `README.md` | Quien descarga la app | Qué es, instalación, uso rápido, funciones, cómo llevarlo a VirtualDJ/rekordbox, compartir. Corto, sin detalles internos. |
| `docs/USO.md` | Quien usa la app | Uso detallado pantalla por pantalla. |
| `docs/TECHNICAL.md` | Quien programa | Arquitectura, flujo y detalle por módulo, configuración, seguridad. |
| `docs/DESPLIEGUE.md` | Quien publica | Versionado, compilación, releases, deshacer, errores. |
| `docs/ROADMAP.md` | Todos | Funciones nuevas que **no** están en desarrollo. Lo que se implementa sale de aquí. |
| `docs/MEJORAS.md` | Quien programa | Arreglos, pulido, integración y deuda técnica pendientes. Lo que se implementa sale de aquí. |
| `CLAUDE.md` | Claude | Reglas estables, forma de trabajo y lo que no hay que romper. Nada de bitácora ni de historia de cambios. |
| `CLAUDE.local.md` | Claude (local, fuera de git) | Equipo, rutas y biblioteca del usuario. |
| Notas del release (GitHub) | Usuarios | Qué cambió en cada versión. No hay CHANGELOG en el repo. |

**Al cerrar cada cambio, revisa:**
- ¿Hay una función nueva o cambió algo visible? Actualiza las Funciones o el Uso rápido del README y `docs/USO.md`. Si cambió una pantalla, también las imágenes de `docs/img/`.
- ¿Hay un módulo, flujo, opción de config o comando nuevo? Actualiza `docs/TECHNICAL.md` y `config/config.example.json`.
- ¿Cambió cómo se compila o publica? Actualiza `docs/DESPLIEGUE.md`.
- ¿Hay una regla o convención nueva, o algo que no se debe romper? Agrégalo a `CLAUDE.md`.
- ¿Se implementó una idea del roadmap o una mejora? Sácala de `docs/ROADMAP.md` o de `docs/MEJORAS.md`. ¿Se pospone algo, o apareció un bug o deuda fuera del pedido? Agrégalo al que corresponda.
- ¿Cambiaron el equipo, las rutas o la biblioteca del usuario? Actualiza `CLAUDE.local.md`.

**Reglas**
- La documentación se actualiza en el **mismo commit** que el cambio.
- Reemplaza lo que quedó viejo; no agregues notas al final. Si algo ya no es cierto, se borra.
- No dupliques: cada dato vive en un solo lugar y los demás enlazan.
- Corto y en español, escrito para quien lo va a leer. Sin rutas ni datos personales fuera de `CLAUDE.local.md`.
- Si `CLAUDE.md` crece mucho, resume; no lo uses como manual de cada módulo (eso es `docs/TECHNICAL.md`).

## Git: dos historiales

- **`main` local** es el historial de desarrollo completo. **No tiene upstream.**
- **`origin/main` (GitHub, público)** tiene **un solo commit por versión** ("DJ hub vX.Y.Z") con el mismo árbol que el commit de release local, y como padre la versión pública anterior. Los dos historiales no comparten ancestro.
- Nunca hagas `git push`, `git pull` ni `git merge` entre `main` y `origin/main`. Fallan o publican el historial privado.
- Los tags `vX.Y.Z` (locales y en GitHub) apuntan a los commits **públicos**. Nunca empujes un tag que apunte a un commit de desarrollo.
- Todo lo que esté en git se publica en la próxima versión. Lo personal va en archivos ignorados (`CLAUDE.local.md`, `config/*.json`, `data/`).
- Ramas: solo `main`, salvo `guia` en GitHub (huérfana, un solo archivo; nunca se mezcla con `main`). Una rama de trabajo se borra en cuanto esté integrada.

## Versionado

- Versión única en `djhub/__init__.py` (`__version__`). De ahí la leen el instalador, el lanzador (`X.Y.Z.0`) y la autoactualización.
- Patch (1.1.**1**) para arreglos, minor (1.**2**.0) para funciones o cambios visibles, major para cambios que rompen datos o la config.
- El commit de release local se llama `vX.Y.Z` y solo cambia la versión.

## Publicar una versión

El procedimiento completo, con comandos, verificación, cómo deshacer y errores frecuentes, está en [docs/DESPLIEGUE.md](docs/DESPLIEGUE.md). Síguelo al pie de la letra. Lo esencial:

- Publicar un release **actualiza a todos los usuarios**: la app consulta `releases/latest` y descarga el asset `DJhub-Setup.exe`. Pide confirmación antes del push a GitHub y del `gh release create`.
- Orden:
  1. Pruebas.
  2. Bump de versión y commit `vX.Y.Z`.
  3. `crear-instalador.bat` (desde Bash: `./crear-instalador.bat < /dev/null`).
  4. Commit público con `git commit-tree "main^{tree}" -p origin/main`.
  5. Tag.
  6. Release.
  7. Verificar el enlace `latest/download`.
- Notas del release en español, con `## Novedades` y `## Arreglos`, escritas para el usuario.
- Si cambias el proceso, actualiza `docs/DESPLIEGUE.md` en el mismo commit.

## Pendientes conocidos

- Funciones futuras: ver `docs/ROADMAP.md`. Arreglos y deuda técnica: ver `docs/MEJORAS.md`.
- **Google Drive en Sharing (implementado, sin probar con Google real).** Está hecho el backend (`sharing/drive.py`, `drive_login.py`), las invitaciones `djhub2:`, las rutas `/api/sharing/drive/*` y el asistente de la interfaz; funciona contra un Drive falso (`tests/fake_drive_cuentas.py`). Para continuar: (1) crear el proyecto de Google Cloud y poner `client_id` y `client_secret` en `sharing.drive` (guía en `docs/DESPLIEGUE.md`; sin ellos la opción Drive queda deshabilitada), (2) probar con dos cuentas reales (lista en `docs/MEJORAS.md`), (3) decidir si el `client_id` y el secreto van en `config.example.json` para los demás usuarios. Límites conocidos y diseño: `docs/TECHNICAL.md`, sección Sharing → Drive. No se hace push ni release de esto hasta probarlo.
