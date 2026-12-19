# DJ hub: guía de uso detallada

Complemento del [README](../README.md).

## La ventana

DJ hub tiene su propia ventana, con barra de título propia: arrastra desde el logo o el espacio vacío (también maximizada: se restaura y sigue al mouse, y funciona el ajuste a los bordes de Windows), doble clic en la barra maximiza o restaura, y los botones de la derecha minimizan, maximizan y cierran. El tamaño y la posición se recuerdan al reabrir (si cambiaste de monitor, vuelve centrada). Se puede redimensionar desde cualquier borde o esquina; el mínimo es 1040 × 700. Si cierras con canciones procesándose, pregunta: **Seguir aquí** o **Cerrar igual** (lo que quedó a medias sigue la próxima vez).

## La barra lateral

Las secciones (Descarga, Procesamiento, Biblioteca, Sharing y DJ huh?) están en la barra de la izquierda. El botón de arriba (o `Ctrl` + `B`) la cierra a solo iconos; con el mouse o el teclado sobre un icono ves su nombre. Se recuerda cómo la dejaste. Al abrir la app aparece primero el logo y luego entra todo junto.

Los avisos en rojo (errores) no se cierran solos: se quitan con la ✕ o con `Esc`. Los demás desaparecen en unos segundos.

## DJ huh?

La guía de mezcla de DJ hub (frases, Camelot, bass swap, cues y una rutina de práctica, con ejemplos que se oyen) vive en su propia pantalla de la barra lateral. Se actualiza sola cuando hay internet, sin esperar una versión nueva de la app, y sin internet funciona igual con la copia que ya tienes. Las casillas y la práctica que marques se guardan en este equipo.

## Procesar links

Pega uno o varios links (por línea, espacio o coma) y pulsa **Procesar**. Si la playlist se llama como un género o estilo (por ejemplo `psytrance` o `Industrial`), sus canciones van a esa carpeta.

Los interruptores bajo la barra permiten buscar en YouTube, el análisis (BPM, energía, key y subgénero), hot cues, catalogar por género, limpiar nombre y tags, y exportar. Sin catalogar, las canciones van a `Sin clasificar` (o a la carpeta de la playlist) y después se pueden catalogar desde Biblioteca.

**Componentes opcionales.** Analizar canciones nuevas (BPM, tonalidad, energía y hot cues; ~290 MB) y Detectar género (subgénero con IA; ~1 GB, necesita lo anterior) no vienen instalados de entrada: la biblioteca, Sharing, las descargas y exportar funcionan sin ellos, y lo que ya está analizado se sigue viendo y exportando. Cuando falta alguno, aparece **Instalar herramientas** bajo la barra de descarga (y también en **Ajustes → Equipo y registro**). Si activas **Análisis**, **Hot cues** o **Detectar género** sin tenerlo, DJ hub te pregunta con el tamaño aproximado y lo instala con barra de progreso, detalle plegable y opción **Seguir en segundo plano**. Si una descarga corre sin analizar, la nota de la cola ofrece el botón **Instalar**.

- **Luz de VPN** (arriba a la derecha): verde si estás conectado. Si está roja, DJ hub pregunta antes de descargar, porque muchas canciones no están disponibles en algunos países.
- **Carpeta destino:** junto a Procesar eliges a qué carpeta va todo, o «automática» por género.
- **Cola de playlists:** pega varias de una vez, o agrega más mientras una baja. Se procesan de a una. Solo aparecen las que pegas tú: un reintento (fallidas, YouTube, VPN) o lo que bajas desde Equivalentes y Faltantes no agrega filas, sino que deja la playlist de esas canciones «procesando» y muestra su estado y progreso en su lista. Cada canción en descarga (de SoundCloud o de YouTube) muestra una barra fina en su borde inferior, con porcentaje, velocidad y tiempo restante.
- **Botones de la cola:** están en la cabecera de la lista de canciones: «Detener restantes», «Reintentar fallidas» y ⋯ (quitar las que están en espera, quitar las terminadas e «Historial» de descargas).
- **Si algo falla:** ⓘ muestra el error exacto de yt-dlp, ↻ la reintenta y ✕ cancela una sola canción. «Reintentar fallidas» vuelve a intentar todas las fallidas y también las que esperan a YouTube.
- **Clic derecho en un campo de texto:** abre un menú con Deshacer, Cortar, Copiar, Pegar y Seleccionar todo.
- **Cancelar:** corta la playlist en curso. «Cancelar todo» vacía la cola. Lo ya organizado se queda.
- **Limpiar cola:** quita las canciones con error o pendientes. Los previews de 30 s van a `_papelera` y la canción espera la VPN (ver «Canciones bloqueadas en tu país»).

## Canciones bloqueadas en tu país

Si SoundCloud bloquea una canción por país (error «no disponible» o solo baja un preview de 30 s), casi siempre es porque la VPN está apagada. DJ hub no la manda a YouTube ni a Faltantes: queda en espera y en la Cola aparece una banda con **Reintentar**. Prende la VPN y pulsa Reintentar: si baja completa sigue el flujo normal; si vuelve a bloquearse, sigue en espera. El botón ⋯ de la banda ofrece **Buscar en YouTube** y **Pasar a Faltantes**. «Reintentar fallidas» no incluye estas canciones.

## Faltantes

Es lo último del flujo, y nada llega aquí sin que lo decidas o sin que YouTube no la tenga: lo que no bajó de SoundCloud y tampoco apareció en YouTube (o que descartaste en Equivalentes). Pega el link de YouTube de cada una y usa «Descargar elegidas»: se analizan y organizan como las demás. También puedes bajar la lista en TXT (una por playlist, «Artista - Título» por línea) y llevarla a TuneMyMusic con el botón de esa pestaña.

## Equivalentes

Cuando una canción no baja de SoundCloud, DJ hub la busca en YouTube Music y en YouTube. Si el resultado es exacto, se baja sola. Si YouTube no responde (pasa con algunas VPN) o falla la red, las canciones esperan en la Cola: apaga la VPN y dale **Reintentar fallidas**, o **Pasar a Faltantes** (botón en el cuadro de notas amarillo). Si no está seguro, la pestaña **Equivalentes** (junto a Cola y Faltantes, con el número de pendientes) te deja decidir. Cada canción muestra el candidato, su duración, la diferencia con el original y un ▶ que abre el candidato en un reproductor dentro de la fila (uno a la vez), con el enlace «Abrir en YouTube» como alternativa.

- **Por confirmar:** no se bajó nada todavía. **Sí** baja esta versión y **No** la descarta y manda la canción a Faltantes.
- **Bajadas con aviso:** ya están en tu biblioteca, pero pueden ser otra versión. Con ▶ escuchas 30 s del archivo. **Sí** conserva la canción y quita el aviso. **No** manda el archivo a la papelera y la canción pasa a Faltantes.

En Biblioteca, estas canciones llevan un triángulo de aviso junto al título («Equivalente de YouTube: puede ser otra versión»). Al hacer clic en él vas a la pestaña Equivalentes; el aviso desaparece cuando confirmas.

## Biblioteca

Muestra qué canciones ya tienen nombre limpio, análisis (BPM, energía, key y subgénero), hot cues y género, y cuáles no. Con ▶ escuchas 30 s desde el drop. Marca los pasos que quieres y dale **Procesar** a las que falten o a las que selecciones. Así también pasas a VirtualDJ o rekordbox lo que descargaste antes de configurarlos (paso «Exportar a mi programa DJ»).

- **Carátula y reproductor:** clic en la carátula o en el título abre el reproductor, con carátula grande, datos, tags y la onda con los hot cues. Clic en la onda para saltar. Espacio pausa, ← → saltan 16 compases, ↑ ↓ cambian de canción.
- **Tags:** ponle tags tuyos (warmup, vocal, peak…) desde el reproductor, el editor o «Editar seleccionadas». Se buscan con `#warmup`, se filtran con «Todos los tags» y van al comentario en rekordbox.
- **Listas:** una lista es un conjunto de canciones con nombre que cruza carpetas, para armar un set o un género sin mover archivos.
  - **Crear:** en el selector **Lista** de la barra de filtros elige «Nueva lista…», ponle nombre y marca las carpetas y los subgéneros que entran (abajo ves cuántas canciones suma). Las reglas son vivas: lo que llegue después a esas carpetas o subgéneros entra solo.
  - **Ver una lista:** elígela en el selector («Hard · 312» es su nombre y su total). La tabla muestra solo sus canciones, en el orden de la lista, y se combina con los demás filtros; el gráfico de géneros cuenta solo esa lista. Clic en una columna para ordenar distinto (otro clic invierte el orden y un tercero vuelve al orden de la lista; cambiar de lista también).
  - **Agregar y sacar:** clic derecho en una canción (o en la selección) > **Agregar a lista**, o **Sacar de la lista** si hay una abierta. Lo agregado y lo sacado a mano se ve en **Editar lista**, donde puedes quitarlo con ✕.
  - **Editar y borrar:** **Editar lista** cambia nombre, carpetas y subgéneros; el menú ⋯ borra la lista. Borrarla no toca la música.
  - **Dónde aparecen:** en VirtualDJ, en **My Lists** como «DJ hub - <lista>»; en rekordbox, en **DJ hub > Listas**; y como M3U en `_export/listas` dentro de tu carpeta de trabajo. Se actualizan cada vez que exportas.
  - **Paquete:** en Ajustes > Compartir, «Qué compartir» ofrece la lista que tengas abierta.
- **Editor:** ✎ (o doble clic en la fila) permite cambiar artista, título, carpeta, subgéneros como etiquetas (× para quitar, Enter para agregar), BPM, tonalidad, energía y los 8 hot cues (con ▶ para escuchar desde cada cue y «Aquí» para marcar dónde va la reproducción). Con varias canciones seleccionadas, «Editar seleccionadas» cambia carpeta, energía o artista y añade o quita etiquetas en todas. Lo editado a mano no lo pisa un reanálisis y se exporta a VirtualDJ y rekordbox.

## Procesamiento

A la izquierda eliges qué arreglar: limpiar nombres, analizar, hot cues, revisar carpeta de género, repetidas, exportar o toda la biblioteca. En el centro escuchas y seleccionas. Abajo eliges los pasos y das Procesar.

En «Revisar carpeta de género», cada canción tiene ▶, la carpeta a la que iría (la recomendada, que puedes cambiar en el desplegable), **Mover** y **Dejar aquí**; al usarlos la fila desaparece al instante (si algo falla, vuelve con un aviso). Solo aparecen las que tienen una carpeta recomendada. Lo que mueves desde la Biblioteca conserva sus cues e historial en VirtualDJ; si VirtualDJ está abierto, el cambio se guarda cuando lo cierras. Para exportar todo a tu programa: «Toda la biblioteca», selecciona todas y Procesar con «Exportar».

![Revisión al terminar](img/revision.jpg)

## Sharing

Una biblioteca en la nube para compartir tu música ya analizada (BPM, key, cues, energía y subgénero) con amigos. Tú pones el espacio: tu Google Drive (el de tu cuenta) o un espacio gratis de Cloudflare R2 (hasta 10 GB); ellos solo pegan un código. Con Drive nadie recibe tu cuenta: cada persona entra con la suya. Cada persona mantiene su propia organización de carpetas y puede adoptar la de otra con **Sincronizar con…**.

**Sin configurar.** La pestaña muestra **Crear biblioteca compartida** y **Unirme con un código**.

**Crear (3 pasos).** Primero eliges dónde guardar: **Google Drive** (recomendada) o **Cloudflare**. Si Google Drive no está disponible en tu versión, esa opción aparece desactivada.
1. *Conecta tu cuenta.* **Con Google Drive:** **Iniciar sesión con Google** abre el navegador; al terminar vuelves a DJ hub y ves «Conectado como <correo>» (**Cancelar** corta la espera, **Usar otra cuenta** repite el inicio). **Con Cloudflare:** **Abrir Cloudflare** lleva a la página del token. Pega el token: DJ hub lo verifica al instante («Token válido»). Si el enlace no marca los permisos, se muestra la lista para marcarlos a mano. Si falta activar R2, aparece el aviso con enlace. Con varias cuentas eliges una.
2. *Nombres.* El de la biblioteca y el tuyo.
3. *Primera subida.* Ves cuántas canciones y GB se subirían, si caben en el plan gratis (o cuánto costaría) y una estimación de tiempo. Eliges **Toda mi biblioteca** o **Solo lo nuevo desde hoy**, y desmarcas las carpetas que no quieras subir (`Propias` viene desmarcada). **Empezar** sube en segundo plano; con **Ahora no** puedes subir después desde el panel. Las carpetas que se suben se pueden cambiar cuando quieras con **Cambiar…** (abajo, junto a los interruptores): ves cuánto falta por subir de las carpetas elegidas y **Guardar y subir** lo sube en segundo plano. Quitar una carpeta no borra nada de la nube.

**Unirme.** Pega el código (se muestra la biblioteca y tu rol), escribe tu nombre (si el código es «Es para mí» se salta) y pulsa **Unirme**. Si el código es de Google Drive (empieza con `djhub2:`), antes inicias sesión con la cuenta de Google a la que te invitaron.

**Volver a iniciar sesión.** Con Google Drive la sesión puede caducar (en la versión de prueba, cada 7 días). Arriba del panel aparece «Tu sesión de Google caducó» con **Volver a iniciar sesión**: inicias sesión con la misma cuenta y todo sigue como estaba. Si te quitaron el acceso, ves «Ya no tienes acceso a esta biblioteca»; lo que ya bajaste sigue en tu PC.

**Panel.**
- Arriba: nombre, estado («Al día», «Subiendo…», «N para bajar»), dónde vive la biblioteca (Google Drive o Cloudflare), espacio usado (con Drive, solo los GB usados, sin límite de 10 GB), y **Miembros** e **Invitar** si eres Manager. **Desconectar este PC** deja de usar la biblioteca; la nube y tu música no se tocan.
- Tarjetas *En la nube*, *En los dos*, *Para bajar* y *Solo en tu PC*: cada una filtra la tabla. Debajo, el desglose por género. **Actualizar** vuelve a comparar con la nube.
- Tabla con casilla, artista y título, género, BPM, energía y quién la subió. **Bajar N** (botón principal) baja lo elegido a «Sin clasificar» y se exporta a tu programa DJ al terminar. Si otras personas ya compartieron su organización, junto al botón aparece **Van a**: elige «Organización de <nombre>» para que cada canción vaya a la carpeta que esa persona le dio. **Descartar** la oculta de «Para bajar» sin borrar nada. En *Solo en tu PC*, **Subir N**.
- Interruptores: **Compartir automáticamente** (lo que termina de analizarse se sube solo, y también lo que pasas de una carpeta que no subes a una que sí), **Bajar automáticamente lo nuevo** y **Ver ediciones de otros como sugerencia**. Con esta última, al editar una canción en Biblioteca aparece «Ediciones de otros» con **Usar la suya**. Si editaste a mano el BPM, la tonalidad o los cues antes de subir una canción, los demás la reciben con tus valores.

**Sincronizar con…** (arriba, cuando alguien compartió su organización). Ordena tu biblioteca como la de otra persona, una sola vez: con varias personas, primero eliges una. Antes de hacer nada ves un resumen («Se mueven 240 canciones», «Se bajan 35 (1,2 GB)», «60 se quedan como están») y, si quieres, el detalle por carpeta. Solo mueve lo que las dos tienen y está en otra carpeta; lo que ella tiene en «Sin clasificar», tus carpetas excluidas (como `Propias`) y lo que solo tienes tú no se tocan. No pisa archivos: si el nombre ya existe en la carpeta destino, esa canción se queda donde está. Cierra VirtualDJ antes: así las canciones movidas conservan sus cues e historial. Corre en segundo plano y se exporta una sola vez al terminar. Tu propia organización se comparte sola con los demás: incluye también las carpetas que no subes, menos `Propias`.

**Config. VirtualDJ** (arriba en Sharing). Permite compartir y aplicar **mappers**, **pads** y **ajustes** de VirtualDJ entre tus PCs o con tu grupo (cues y `database.xml` ya van con la biblioteca). Puedes subir directo desde tu VirtualDJ instalado o importar un respaldo `.zip`, marcando por separado qué incluir; tu cuenta de VirtualDJ, placas de audio y rutas locales se filtran automáticamente antes de subir. Cuando otra persona comparte la suya aparece un aviso para ver el detalle y pulsar **Aplicar** con VirtualDJ cerrado: DJ hub guarda un backup previo en `backups-djhub/` y fusiona los ajustes sin tocar tu cuenta ni tu interfaz de audio.

**Subida.** Con una subida activa, un indicador junto al engranaje («340 de 1.476») lleva al panel, donde puedes **Pausar** y **Reanudar**. Si cierras DJ hub, sigue la próxima vez donde quedó. Windows avisa al terminar.

**Invitar.** Elige *Es para mí* (otro PC tuyo) o *Para otra persona* con su rol: **Listener** baja, **Producer** baja y sube, **Manager** además invita, cambia roles y revoca. Al elegir Manager debes marcar «Entiendo». Copia el código y mándalo por chat privado, como una contraseña. Con Google Drive también escribes el **correo de Google** de la persona (entra con esa cuenta y solo ella puede usar la invitación) y los roles dicen «Solo escucha» (Listener) y «Sube música» (Producer); «Es para mí» no pide correo.

**Miembros.** Lista con rol y fecha de ingreso (con Drive, también el correo). Cambia el rol con el selector (con Cloudflare la persona lo recibe sola al conectarse y mientras tanto ves «Cambio de rol en curso»; con Drive es inmediato) o **Revocar** su acceso. El creador no se puede revocar.

**Avisos.** Sesión de Google caducada, token no válido, R2 sin activar, acceso revocado y sin conexión se muestran con su texto y una acción. Sin conexión, la tabla queda como estaba y las acciones se desactivan hasta que vuelva.

## Género aprendido

La carpeta se decide comparando cada canción con las que ya tienes organizadas, y con dónde tienes al mismo artista. Así respeta tu forma de ordenar (en una biblioteca de prueba pasó de cerca de 58 % a 85 % de acierto). Cada vez que mueves o corriges una canción, aprende. Se ajusta en Ajustes > Géneros.

Si una canción no se parece a nada de tu biblioteca, va a la carpeta de su género (reggaeton, hip hop, salsa, cumbia, pop, rock, house…) o queda en la revisión. Para enseñarle un género nuevo, baja una playlist que se llame como él o elige la **Carpeta destino**: con 3 canciones analizadas ya cuenta, y con unas 10 acierta mejor.

En reggaeton, hip hop y cumbia el BPM se busca en el rango propio del género. Las que analizaste antes aparecen como sin analizar: procésalas con «Analizar» y «Hot cues». Si el BPM es dudoso, a VirtualDJ solo se escribe la tonalidad.

## Tonalidad (Camelot)

Cada análisis detecta la tonalidad (8A, 5B…), con color según la rueda armónica. Para lo que ya tenías, en Biblioteca marca «Tonalidad» y dale «Procesar las que falten». Se edita a mano y va al XML de rekordbox y a los paquetes para compartir. La de VirtualDJ no se toca: si difiere, se ve un ≠.

## Ajustes

Están en el engranaje de arriba a la derecha o con `Ctrl` + `,`. Ahí también puedes excluir carpetas de la biblioteca (por ejemplo `Sounds` o `Propias`): no se analizan ni se mueven, no cuentan para repetidas y no salen en Biblioteca.

**Programa DJ.** En Ajustes > Programa DJ (y en el asistente inicial) eliges VirtualDJ, rekordbox o ninguno. VirtualDJ busca su `database.xml` solo (en el disco de tu música y en Documentos) y lo marca como «Detectado»; si no lo encuentra, usa **Examinar…** para elegirlo. rekordbox no se detecta: DJ hub genera un XML en la carpeta `_config` de tu carpeta de trabajo y ahí mismo ves los pasos para cargarlo en rekordbox, con un botón para copiar la ruta. Mientras no haya un programa elegido (o no se encuentre su archivo), los botones y pasos de exportar se ven grises: al darles clic te llevan a esta sección de Ajustes.

### rekordbox: las canciones entran sin análisis

Los pasos para importar están en el [README](../README.md#llevarlo-a-tu-programa-dj). Si algo no sale bien:

- **Entran sin hot cues ni energía.** Ya estaban en tu colección, y rekordbox no actualiza las que ya tiene. Quítalas desde **Colección** (clic derecho > **Eliminar de la colección**; el total tiene que bajar) e impórtalas de nuevo desde **rekordbox xml**. Borrarlas de una lista no basta. No se borra ningún archivo, pero sí se pierden los cues que hayas puesto en rekordbox. Haz lo mismo si cambias cues o reanalizas en DJ hub.
- **No aparece «rekordbox xml» en la barra lateral.** Márcalo en **Preferencias > Vista > Diseño**.
- **Dice que hay archivos sin importar.** El registro queda en `Documentos\rekordbox`. Si las rutas son de un disco o carpeta anterior, rekordbox está leyendo un XML viejo: elige el que muestra DJ hub en Ajustes. Los `.opus` y `.ogg` no van en el XML, porque rekordbox no admite esos formatos: al exportar, DJ hub te dice cuántas canciones quedaron fuera.
- **Falta la forma de onda.** No viaja en el XML: analiza las canciones en rekordbox con **BPM / Grid** y **Tonalidad** desmarcados para no reemplazar los de DJ hub. Mientras importas, deja apagado el análisis automático.

## Actualizar yt-dlp

Si yt-dlp está desactualizado, aparece un aviso pequeño con un botón para actualizarlo en segundo plano.
