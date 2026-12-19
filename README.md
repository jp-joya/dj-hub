# DJ hub

Herramienta local y gratuita para DJs: descarga música de SoundCloud y YouTube, analiza BPM, tonalidad, energía y hot cues, la clasifica por género y la exporta a VirtualDJ o rekordbox.

**Windows · gratis · todo local · sin cuenta**

![DJ hub](docs/img/descarga.png)

## Instalación

**Windows**

1. [Descarga el instalador](https://github.com/jp-joya/dj-hub/releases/latest/download/DJhub-Setup.exe) (`DJhub-Setup.exe`) y ábrelo.
2. Elige la carpeta donde instalar.
3. Al terminar, abre el acceso directo **DJ hub** (escritorio o menú Inicio).

Notas:

- Pide permiso de administrador para instalar. La app se abre con tu usuario y guarda todo en tu cuenta.
- Lo básico (biblioteca, descargas, Sharing y exportar) se instala rápido. Analizar canciones nuevas (~290 MB) y detectar su género con IA (~1 GB) son opcionales: si no los necesitas (por ejemplo, en un portátil donde solo traes tu biblioteca por Sharing), no se instalan. Cuando los quieras, la app te avisa y los instala desde **Descargar canciones**.
- Si Windows muestra «Windows protegió tu PC», es porque el instalador no está firmado. Haz clic en **Más información > Ejecutar de todas formas**.

<details>
<summary>macOS / Linux o desde el código</summary>

**Desde el código en Windows**

1. Instala [Python 3.11 a 3.13](https://www.python.org/downloads/) con *Add to PATH*.
2. Doble clic en `setup.bat`.
3. Doble clic en `crear-acceso-directo.bat` para tener el acceso directo (o abre `djhub.bat`).

**macOS / Linux**

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-analisis.txt yt-dlp
# instala ffmpeg con tu gestor de paquetes
.venv/bin/python -m djhub hardware --install
.venv/bin/python -m djhub --app
```

**Crear el instalador de Windows**

```
winget install JRSoftware.InnoSetup
```

Luego doble clic en `crear-instalador.bat`. El resultado queda en `instalador\Output\DJhub-Setup.exe`.

</details>

## Uso rápido

1. Abre **DJ hub**. Se abre en su propia ventana, sin consola. Al cerrarla, la app se apaga; si hay canciones procesándose, te pregunta antes y lo que quedó a medias sigue la próxima vez.
2. La primera vez, elige la carpeta de tu música.
3. Pega uno o varios links de playlists o canciones de SoundCloud o YouTube.
4. Elige qué hacer con los interruptores bajo la barra de búsqueda.
5. Pulsa **Procesar**. La cola aparece debajo, con el progreso de cada canción.
6. Si algo queda dudoso, al final aparece una lista corta para resolverlo. Windows te avisa cuando termina.

Lo básico:

- **Interruptores:** análisis (BPM, energía, key y subgénero), hot cues, catalogar por género y exportar a VirtualDJ o rekordbox. Se recuerdan para la próxima vez.
  - Con **catalogar por género** activado, la carpeta es automática según el género.
  - Con la opción apagada, las canciones van a `Sin clasificar` o a la carpeta que elijas.
- **Barra lateral:** a la izquierda están Descarga, Procesamiento, Biblioteca y Sharing. El botón de arriba la abre o la cierra (`Ctrl` + `B`) y recuerda cómo la dejaste.
- **Procesamiento:** a la izquierda eliges la tarea (limpiar nombres, analizar, hot cues, revisar carpeta de género, repetidas, exportar) y abajo das Procesar.
- **Biblioteca:** filtros, tags, carátula y un reproductor grande con la onda de la canción. **Editar** convierte el reproductor en un editor: arrastras los hot cues sobre la onda y cambias BPM, tonalidad, energía, género y carpeta.
- **Equivalentes y Faltantes:** lo que no baja de SoundCloud (DRM o error) se busca solo en YouTube; lo bloqueado en tu país espera a que prendas la VPN y reintentes. Si está seguro, lo baja; si duda, te lo deja en Equivalentes para confirmar; y si no aparece, queda en Faltantes, donde puedes pegar el link de YouTube a mano.
- **Ajustes:** `Ctrl` + `,`.
- **Avisos:** si yt-dlp está desactualizado, aparece un aviso pequeño con un botón para actualizarlo en segundo plano.

Más detalle en [docs/USO.md](docs/USO.md).

## Funciones

![Procesamiento](docs/img/proceso.jpg)

![Editor dentro del reproductor](docs/img/editor.jpg)

- Descarga playlists y canciones de SoundCloud y YouTube, con cola, progreso, velocidad y reintentos.
- Busca en YouTube las canciones que SoundCloud no deja bajar (DRM) y te deja confirmar las que no son exactas en la pestaña Equivalentes. Lo bloqueado en tu país espera a que prendas la VPN y reintentes.
- Analiza BPM, grid, energía (1 a 10), tonalidad (Camelot) y subgénero.
- Pone 8 hot cues con nombre: Intro, Entrada, Break 1, Drop 1, Break 2, Drop 2, Drop 3 y Outro.
- Clasifica por género con un modelo de IA que corre en tu equipo.
- Aprende cómo organizas tú: compara cada canción con las que ya tienes y con dónde guardas al mismo artista.
- Limpia nombres y tags, agrega la carátula y detecta repetidas y previews de 30 s.
- DJ huh?: una guía de mezcla con ejemplos que se oyen, dentro de la app, que se actualiza sola.
- Biblioteca con filtros, tags propios (`#warmup`, `#peak`), reproductor con onda y editor manual.
- Edición por lote: cambia carpeta, energía, artista o etiquetas de varias canciones a la vez.
- Lo editado a mano no lo pisa un reanálisis.
- Exporta a VirtualDJ y rekordbox, y crea paquetes para compartir.
- Listas con nombre que cruzan carpetas (por carpetas, subgéneros o a mano): se exportan a VirtualDJ, rekordbox y M3U.
- Biblioteca compartida (sección Sharing): sube tu música ya analizada a tu Google Drive (o a tu espacio gratis de Cloudflare) y compártela con amigos mediante un código. Bajan lo que les falta con un clic, con roles de Listener, Producer y Manager, y pueden ordenar sus carpetas como las de otra persona.
- Aviso de VPN, para descargar con tranquilidad si tu país bloquea canciones.
- Se adapta a tu equipo: detecta CPU, RAM y GPU (NVIDIA, Intel Arc, AMD, Apple Silicon o solo CPU).

## Llevarlo a tu programa DJ

Elige el programa en el asistente o en **Ajustes > Programa DJ**. Al terminar cada proceso se exporta solo.

**VirtualDJ**

1. En ajustes, pon la ruta de `database.xml`. Suele estar en `Documentos\VirtualDJ\`. Si la música está en otro disco, en `<disco>:\VirtualDJ\`.
2. Cierra VirtualDJ antes de procesar. Si está abierto, pisa los cambios al salir.
3. En el navegador de VirtualDJ, clic derecho en los encabezados y agrega las columnas **User 1** (subgénero) y **User 2** (energía). Los hot cues quedan en los pads 1 a 8.
4. Tus listas aparecen en **My Lists**, como «DJ hub - <lista>».

**rekordbox**

1. DJ hub deja un XML en `<carpeta de trabajo>\_config\rekordbox.xml`. Puedes cambiar la ruta en ajustes o crearlo cuando quieras con **Exportar XML ahora**.
2. Solo la primera vez, en las **Preferencias** de rekordbox:
   - **Avanzado > Base de datos > rekordbox xml**: elige ese archivo.
   - **Vista > Diseño**: marca **rekordbox xml** para que aparezca en la barra lateral.
3. En la barra lateral abre **rekordbox xml > DJ hub**, clic derecho en la lista (o en la carpeta, para traer todo) e impórtala. Llegan BPM, grid, hot cues A a H con nombre, género y energía (en Comentarios y Agrupación: `E01` a `E10`). Tus listas quedan en **DJ hub > Listas**.

Importa siempre desde **rekordbox xml**, no arrastrando la carpeta de música: las canciones que ya están en tu colección no reciben el análisis. Si te pasó, mira [cómo arreglarlo](docs/USO.md#rekordbox-las-canciones-entran-sin-análisis).

## Compartir con amigos (Sharing)

1. Abre **Sharing** en la barra lateral y pulsa **Crear biblioteca compartida**. Elige **Google Drive** (recomendado: inicias sesión con Google desde DJ hub y usas el espacio de tu cuenta) o **Cloudflare** (necesitas una cuenta con R2 activado; el plan gratis alcanza para 10 GB).
2. Elige qué subir (toda tu biblioteca o solo lo nuevo, sin las carpetas que no quieras) y pulsa **Empezar**. La subida sigue en segundo plano.
3. **Invitar** crea un código para mandar por chat privado (con Google Drive pides el correo de Google de tu amigo: entra con esa cuenta). Tu amigo abre Sharing, pulsa **Unirme con un código**, lo pega y ve lo que puede bajar. Lo bajado llega a «Sin clasificar»; con **Sincronizar con…** puede ordenar su biblioteca como la tuya.

Más detalle en [docs/USO.md](docs/USO.md#sharing).

## Compartir paquetes

Un paquete lleva las canciones ya procesadas. Quien lo recibe no necesita instalar nada.

1. **Ajustes > Compartir**: elige qué compartir (lo último procesado, una carpeta o toda la biblioteca) y pulsa **Crear paquete**. Queda un `.zip` en `<carpeta de trabajo>\_export\`.
2. Envía el zip.
3. Quien lo recibe lo descomprime donde quiera guardar la música y da doble clic en:
   - `instalar-virtualdj.bat`: agrega las canciones a VirtualDJ con hot cues, energía y género (hace una copia de seguridad antes).
   - `instalar-rekordbox.bat`: crea `rekordbox-listo.xml`, que se importa con los pasos 2 y 3 de rekordbox.
   - Con otro programa (Serato, Traktor, Mixxx, Engine), basta con importar la carpeta `Musica`. Cada archivo trae en sus tags el BPM, el género, la energía y los hot cues en el comentario.

Si la otra persona también usa DJ hub, puede importar el paquete en **Ajustes > Compartir > Importar**. Si ya tiene las canciones, desactiva **Incluir las canciones** y solo viaja el análisis: DJ hub las encuentra por nombre.

## Detalles técnicos

- **Stack:** servidor local en Python que escucha solo en `127.0.0.1`, interfaz en HTML, CSS y JavaScript sin frameworks, [yt-dlp](https://github.com/yt-dlp/yt-dlp) para descargar, ffmpeg para el audio y el modelo de género [MAEST](https://huggingface.co/mtg-upf/discogs-maest-30s-pw-73e-ts).
- **Datos:** el estado vive en `_config` dentro de tu carpeta de trabajo. Nada se borra: las repetidas y los previews van a `_papelera`.
- **Seguridad:** el servidor revisa el `Host` y exige un token aleatorio por sesión. `database.xml` se valida antes de reemplazarlo y siempre queda un backup.
- **Documentación:** arquitectura, flujo, géneros, análisis y configuración en [docs/TECHNICAL.md](docs/TECHNICAL.md).
- **Roadmap:** funciones futuras (curva del set, más servicios para Sharing) en [docs/ROADMAP.md](docs/ROADMAP.md). Arreglos y mejoras pendientes en [docs/MEJORAS.md](docs/MEJORAS.md).
- **Pruebas:** `python -m unittest discover -s tests`

## Licencia y créditos

El modelo de género MAEST es de uso no comercial (CC BY-NC-SA 4.0). yt-dlp y ffmpeg son proyectos de terceros, con sus propias licencias. Algunas canciones pueden estar bloqueadas en tu país.
