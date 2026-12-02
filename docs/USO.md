# DJ hub: guía de uso detallada

Complemento del [README](../README.md).

## Procesar links

Pega uno o varios links (por línea, espacio o coma) y pulsa **Procesar**. Si la playlist se llama como un género o estilo (por ejemplo `psytrance` o `Industrial`), sus canciones van a esa carpeta.

Los interruptores bajo la barra permiten buscar en YouTube, analizar BPM, energía y hot cues, catalogar por género, limpiar nombre y tags, y exportar. Sin catalogar, las canciones van a `Sin clasificar` (o a la carpeta de la playlist) y después se pueden catalogar desde Biblioteca.

- **Luz de VPN** (arriba a la derecha): verde si estás conectado. Si está roja, DJ hub pregunta antes de descargar, porque muchas canciones no están disponibles en algunos países.
- **Carpeta destino:** junto a Procesar eliges a qué carpeta va todo, o «automática» por género.
- **Cola de playlists:** pega varias de una vez, o agrega más mientras una baja. Se procesan de a una. Cada canción muestra progreso, velocidad y tiempo restante.
- **Si algo falla:** ⓘ muestra el error exacto de yt-dlp, ↻ la reintenta (también «Reintentar fallidas» por playlist) y ✕ cancela una sola canción. «Historial» guarda todo lo descargado con sus errores.
- **Cancelar:** corta la playlist en curso. «Cancelar todo» vacía la cola. Lo ya organizado se queda.
- **Limpiar cola:** quita las canciones con error o pendientes. Los previews de 30 s van a `_papelera`.

## Faltantes

Lo que no baja de SoundCloud (DRM o bloqueado en tu país) se guarda en la pestaña Faltantes y la playlist sigue sin esperar. Pega el link de YouTube de cada una y usa «Descargar elegidas»: se analizan y organizan como las demás. También puedes bajar la lista en TXT (una por playlist, «Artista - Título» por línea) y llevarla a TuneMyMusic con el botón de esa pestaña.

## Biblioteca

Muestra qué canciones ya tienen nombre limpio, BPM, energía, hot cues y género, y cuáles no. Con ▶ escuchas 30 s desde el drop. Marca los pasos que quieres y dale **Procesar** a las que falten o a las que selecciones. Así también pasas a VirtualDJ o rekordbox lo que descargaste antes de configurarlos (paso «Exportar a mi programa DJ»).

- **Carátula y reproductor:** clic en la carátula o en el título abre el reproductor, con carátula grande, datos, tags y la onda con los hot cues. Clic en la onda para saltar. Espacio pausa, ← → saltan 16 compases, ↑ ↓ cambian de canción.
- **Tags:** ponle tags tuyos (warmup, vocal, peak…) desde el reproductor, el editor o «Editar seleccionadas». Se buscan con `#warmup`, se filtran con «Todos los tags» y van al comentario en rekordbox.
- **Editor:** ✎ (o doble clic en la fila) permite cambiar artista, título, carpeta, subgéneros como etiquetas (× para quitar, Enter para agregar), BPM, tonalidad, energía y los 8 hot cues (con ▶ para escuchar desde cada cue y «Aquí» para marcar dónde va la reproducción). Con varias canciones seleccionadas, «Editar seleccionadas» cambia carpeta, energía o artista y añade o quita etiquetas en todas. Lo editado a mano no lo pisa un reanálisis y se exporta a VirtualDJ y rekordbox.

## Procesamiento

A la izquierda eliges qué arreglar: limpiar nombres, analizar, hot cues, revisar carpeta de género, repetidas, exportar o toda la biblioteca. En el centro escuchas y seleccionas. Abajo eliges los pasos y das Procesar.

En «Revisar carpeta de género», cada canción tiene ▶, **Mover** y **Dejar aquí**. Para exportar todo a tu programa: «Toda la biblioteca», selecciona todas y Procesar con «Exportar».

![Revisión al terminar](img/revision.jpg)

## Género aprendido

La carpeta se decide comparando cada canción con las que ya tienes organizadas, y con dónde tienes al mismo artista. Así respeta tu forma de ordenar (en una biblioteca de prueba pasó de cerca de 58 % a 85 % de acierto). Cada vez que mueves o corriges una canción, aprende. Se ajusta en Ajustes > Géneros.

## Tonalidad (Camelot)

Cada análisis detecta la tonalidad (8A, 5B…), con color según la rueda armónica. Para lo que ya tenías, en Biblioteca marca «Tonalidad» y dale «Procesar las que falten». Se edita a mano y va al XML de rekordbox y a los paquetes para compartir. La de VirtualDJ no se toca: si difiere, se ve un ≠.

## Ajustes

Están en el engranaje de arriba a la derecha o con `Ctrl` + `,`. Ahí también puedes excluir carpetas de la biblioteca (por ejemplo `Sounds` o `Propias`): no se analizan ni se mueven, no cuentan para repetidas y no salen en Biblioteca.

## Actualizar yt-dlp

Si yt-dlp está desactualizado, aparece un aviso pequeño con un botón para actualizarlo en segundo plano.
