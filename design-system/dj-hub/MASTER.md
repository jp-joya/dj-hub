# DJ hub · Design System Master

> **Fuente de los tokens:** `djhub/ui/static/tokens.css`. El servidor la sirve en `/tokens.css` y `index.html` la enlaza: no hay otra copia. Si falta un valor, se agrega ahí y se documenta aquí.
> Sigue este archivo al pie de la letra.

**Proyecto:** DJ hub (descargar, analizar y catalogar música para mezclar)
**Para quién:** uso personal y amigos que empiezan a ser DJ. Se usa de noche, al lado de VirtualDJ/rekordbox.
**Generado:** 2026-12-02 con ui-ux-pro-max (`"music DJ tool dark minimal fluid" --design-system`), curado a mano.
**Diales:** Variance **4**/10 (equilibrado, centrado) · Motion **6**/10 (estándar, fluido) · Density **6**/10 (estándar; tablas algo más compactas)
**Stack:** HTML + CSS + JS sin framework ni dependencias (servidor Python local). Movimiento solo con CSS (sin GSAP) para que funcione offline y sin build.
**Implementación de referencia:** `djhub/ui/static/index.html` (bloque `:root` "DJ hub DS v2" y sección "DJ hub DS v2 · tipografía, superficies y movimiento").

---

## 1. Estilo

**Dark Mode (OLED) · Midnight + verde play.** Fondo azul medianoche casi negro, superficies indigo apagado, un solo acento verde (la acción y "sonando/listo"). Limpio: sin degradados de fondo, sin glassmorphism, sombras suaves solo para elevar.

- Un acento por pantalla: el verde es para **la acción principal, el progreso y lo que suena**. Nada más.
- Indigo (`--brand`) solo para **selección** (fila elegida, pestaña de filtro activa, playlist abierta).
- Estados con color + texto/ícono, nunca solo color.

## 2. Color (tokens)

| Rol | Token | Valor |
|---|---|---|
| Fondo | `--bg` | `#0D0D1F` |
| Superficie (cards) | `--surface` | `#15152B` |
| Superficie 2 (inputs, hover) | `--surface-2` | `#1C1C36` |
| Superficie 3 (chips, activo) | `--surface-3` | `#26264A` |
| Borde | `--border` / `--border-2` | `#2A2A4A` / `#3B3B66` |
| Texto | `--text` | `#F1F5F9` |
| Fondo profundo (log, prompt, velos) | `--bg-deep` | `#0A0A18` |
| Blanco / negro puros (texto sobre fondo oscuro, sombras, velos) | `--white` / `--black` | `#FFFFFF` / `#000000` |
| Texto secundario | `--muted` | `#A3AEC2` |
| Texto terciario (≥4.5:1 sobre fondo) | `--faint` | `#7A869C` |
| Acento / CTA | `--accent` / `--accent-2` | `#22C55E` / `#4ADE80` |
| Texto sobre acento | `--accent-ink` | `#052E16` |
| Acento suave (fondos) | `--accent-soft` | `rgba(34,197,94,.14)` |
| Selección | `--brand` / `--brand-soft` | `#6366F1` / `rgba(99,102,241,.16)` |
| OK · Aviso · Error · Info | `--ok` `--warn` `--bad` `--info` | `#4ADE80` `#FBBF24` `#F87171` `#A5B4FC` |

Cada estado tiene su `*-soft` para fondos de chip/banner. `--bad-line` es el borde de un banner o aviso de error. Nunca hex ni `rgba()` sueltos en componentes: siempre `var(--token)`. Para una transparencia, `color-mix(in srgb, var(--token) 30%, transparent)`.

## 3. Tipografía

| Uso | Fuente | Detalle |
|---|---|---|
| Títulos, marca, KPIs | **Outfit** 600–700 | tracking −0.02/−0.03em |
| Texto e interfaz | **Inter** 400–600 | base 14px (app densa de escritorio), line-height 1.5 |
| Números y datos (BPM, key, %, velocidad, cues) | **Fira Code** 400–500 | `tabular-nums` |

Fallback: Segoe UI / system-ui (si no hay internet se ve bien igual).
```html
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Fira+Code:wght@400;500&family=Inter:wght@400;500;600;700&family=Outfit:wght@500;600;700&display=swap">
```
Escala: hero 30 · h1 vista 20 · h2 modal 20 · card 15.5 · cuerpo 14 · secundario 12.5–13 · etiqueta 11.5 (mínimo 11, solo mayúsculas/etiquetas).

## 4. Espaciado, radios y sombras

- Espaciado (density 6): `--s1 4` `--s2 8` `--s3 12` `--s4 16` `--s5 24` `--s6 32`. Filas de tabla 8px vertical; filas de canción 12px.
- Radios: `--radius-xs 4` (barras, marcas pequeñas) · `--radius-sm 8` (botones, inputs) · `--radius 12` (cards) · `--radius-lg 16` (modales, campo de links) · `--radius-pill 999` (chips, toggles). Círculos: `50%`. Radios en `em` solo en el logo, porque escalan con su tamaño.
- Sombras: `--shadow-md 0 6px 20px -10px rgba(0,0,0,.6)` cards · `--shadow-lg 0 18px 48px -18px rgba(0,0,0,.75)` modales, menús, toasts.
- Ventana propia (sin marco): `--titlebar-h 44` (alto de la barra de título y de los botones de ventana) · `--wc-w 46` (ancho de cada botón de ventana) · `--grip 6` (grosor de las franjas invisibles de redimensión en bordes y esquinas).
- Capas (`z-index`), de abajo hacia arriba: `--z-sticky 10` · `--z-float 50` (widgets fijos: reproductor, avisos, progreso) · `--z-menu 60` (desplegables) · `--z-header 100` (barra de título) · `--z-drawer 200` (Ajustes y su velo) · `--z-modal 300` · `--z-overlay 350` (editor de cues) · `--z-confirm 400` · `--z-popover 450` (menú contextual, zona de soltar) · `--z-toast 500` · `--z-resize 1000` (franjas `.rz` y borde de la ventana) · `--z-intro 1100` (intro al abrir). Nunca un número suelto; solo los `z-index` locales 0 a 4 dentro de un componente.
- Barra lateral: `--sidebar-w 200` (abierta) · `--sidebar-w-min 56` (solo iconos) · `--nav-item-h 40` (alto de cada ítem y del botón ☰). Intro: `--intro-min 700ms` (tiempo mínimo) · `--intro-max 8000ms` (espera máxima).
- Ancho: 980px en Descarga; hasta 1680px en Biblioteca/Procesamiento. Gutter móvil 16px.

## 5. Movimiento (Motion 6)

| Token | Valor | Uso |
|---|---|---|
| `--dur-fast` | 150ms | color, borde, hover |
| `--dur` | 220ms | menús, modales (opacidad), presión |
| `--dur-slow` | 320ms | entrada de vistas, panel lateral, indicador y ancho de la barra lateral, barras de progreso |
| `--dur-hero` | 420ms | colapso del hero de Procesamiento |
| `--ease-out` | `cubic-bezier(.22,1,.36,1)` | entradas y desplazamientos |
| `--ease-spring` | `cubic-bezier(.34,1.56,.64,1)` | modales, toasts, botón al presionar |

Patrones implementados:
- **Barra lateral:** el indicador (`.nav-ind`) se desliza al ítem activo; abrir/cerrar anima el ancho (`--dur-slow`) y la opacidad de las etiquetas.
- **Vistas:** al mostrarse entran con fade + 8px hacia arriba (`viewIn`).
- **Modales:** escala .97→1 con resorte; fondo con blur 4px. Panel lateral desliza con `ease-out`.
- **Botón primario:** se eleva 1px con halo verde al hover; todos los botones `scale(.96)` al presionar.
- **Progreso:** barra con brillo que recorre mientras descarga.
- **Logo:** las barras del ecualizador se mueven mientras hay canciones procesándose (`body:has(.dot.trabajando)`).
- **Reproductor:** sube con resorte al empezar a sonar; el botón ▶ activo brilla en verde. «Editar» convierte la misma tarjeta en editor (cues arrastrables sobre la onda, pads 1–8).
- **Descarga:** la barra de links está centrada cuando no pasa nada; al haber cola se compacta hacia arriba (`#view-proc.compact`, 420ms `ease-out`). Los pasos viven pegados a la barra (`.drop-opts`), planos.
- **Actualizar:** `.btn-refresh` se llena de verde según el tiempo de la última actualización, la flecha gira al hover y termina en «Listo».
- **Biblioteca/Procesamiento (escritorio):** cabecera, barra lateral y barras fijas; solo la lista hace scroll (`body.app-fixed`).
- **Avisos pequeños** (yt-dlp desactualizado): tarjeta abajo a la izquierda, no bloquea.

Reglas:
- No animar filas que se repintan con cada sondeo (listas de canciones, tabla): solo contenedores que aparecen una vez.
- Sin rebote (`spring`) en tablas o datos densos.
- Solo `transform` y `opacity` (el ancho de la barra lateral anima `width` y `max-width` de las etiquetas, aceptado por ser un elemento pequeño).
- `prefers-reduced-motion: reduce` → todo instantáneo y sin brillo.

## 6. Componentes

- **Botón primario** `.btn-primary`: verde, texto `--accent-ink`, 36px (44px en el campo de links), radio 8–10.
- **Botón secundario** `.btn-ghost`: transparente con borde `--border`; hover `--surface-2`.
- **Peligro** `.btn-danger`: texto `--bad`, fondo `--bad-soft` al hover.
- **Card** `.card`: `--surface`, borde `--border`, radio 12, `--shadow-md`.
- **Input/Select** `.field`: `--surface-2`, foco con borde verde + halo `--accent-soft` 3px.
- **Chips de estado** `.chip.ok|warn|bad|info`: pill con fondo `*-soft`.
- **Desplegable en chip** `select.dest-chip`: `<select>` con forma de pill (texto `--accent-2` sobre `--accent-soft`, 24px) para elegir sin un formulario pesado; con `aria-label`, foco visible y borde `--border-2` al hover. Se usa en Procesamiento → «Revisar carpeta de género» como carpeta destino (la recomendada va por defecto) junto a **Mover** y **Dejar aquí**.
- **Etiquetas de datos** `.tag`: Fira Code, `--surface-3`; género en verde suave.
- **Energía** `.energy`: 10 barras, encendidas con verde → verde claro.
- **Toggles** `.tgl`: pill; encendido con borde `--accent-line` y fondo `--accent-soft`.
- **Selección** de fila/filtro/playlist: `--brand-soft`.
- **Foco visible** siempre: `outline 2px var(--accent)` con offset 2px.
- **Sharing** (spec en `docs/diseno/sharing.md`): tarjetas-filtro `button.kpi` con `aria-pressed`; avisos `.banner.sh-banner` (borde `--bad-line` en errores); asistente en `#shmodal` (`.modal`, `.steps`, `.opt`); indicador de subida `#sh-ind` junto al engranaje; progreso con `.bar` (`.paused` sin brillo). El verde queda para Bajar, Empezar, Sincronizar y progreso. Destino al bajar: `.dest-wrap` con `select.dest` («Van a») en la barra de acciones `.sh-bar`, solo si hay organizaciones publicadas. Vista previa de una acción de una sola vez en `#shmodal`: lista `.sh-plan` (sin líneas en cero, números en Fira Code), detalle plegable `.sh-plan-det` por carpeta, `aria-busy` mientras carga y foco en el botón principal. «Carpetas que se suben» (`#shmodal`, `shRenderCarpetas`): fila `.sh-carp` en el panel («N de M» en Fira Code y `Cambiar…` `.btn-ghost`); el diálogo reutiliza `.sh-folders` y `.sh-box`, resumen con `aria-live="polite"` y `aria-busy`, y botón verde «Guardar y subir N» (o «Guardar»). **Conexión con Google Drive** (`#shmodal`): primer paso con dos `.opt` en `.sh-opts` («Google Drive», recomendada, y «Cloudflare»); una `.opt` con el `input` deshabilitado baja a opacidad .4 con `cursor: not-allowed` (`.opt:has(input:disabled)`). El inicio de sesión vive en `#sh-drv` (`shDrvUi`): botón `.btn-ghost .btn-sm` «Iniciar sesión con Google» (el verde queda para «Siguiente»/«Crear»), `.chip.info` «Termina de iniciar sesión en el navegador» con «Cancelar», `.chip.ok` «Conectado como <correo>» y el error como `.chip.bad` en un `.sh-chk` con `role="alert"` justo encima del botón. La sesión caducada es un `.banner.sh-banner.warn` con «Volver a iniciar sesión»; el backend se muestra como `.chip` junto al estado (con Drive, «Google Drive · correo» y solo los GB usados, sin barra).
- **Listas** (Biblioteca): selector `select.field.lf-sel` con `aria-label="Lista"` junto al de carpeta («Todas las canciones», «Nombre · total», «Nueva lista…»). Con una lista abierta el select usa `--brand-soft` y `--brand` (selección) y aparecen «Editar lista» `.btn-ghost .btn-sm` y un ⋯ (`aria-haspopup="menu"`, `aria-label="Más opciones"`, `ctxShow`) con «Borrar lista» (`.bad`, pide `askConfirm` con `peligro`). Diálogo Nueva/Editar en `dlgOpen` (un solo diálogo, foco al nombre): campo Nombre con etiqueta y error `.ls-err` junto al campo (`aria-invalid`, ícono y texto), secciones `fieldset.ls-sec` con casillas `.ls-chk` y conteos en Fira Code (`.ls-n`, `tabular-nums`; `.ls-scroll` con alto máximo y filtro `.ls-q` si hay más de 12), listas compactas `.ls-li` con ✕ `.ls-x` y chip `.chip.warn` «No encontrada», y pie `.ls-foot` con la vista previa `role="status"` y «Cancelar» / botón verde. En el menú contextual de la tabla, «Agregar a lista» (submenú con las listas y «Nueva lista…») y «Sacar de la lista».
- **Barra de título** (`header`, ventana pywebview sin marco; spec en `docs/diseno/titlebar.md`): la barra es el propio `header`, a todo el ancho y pegada arriba (`--titlebar-h`). Arrastran el logo y el hueco (arrastre nativo de Windows, también maximizada); el engranaje y los botones no. Controles de ventana `.wc-btn` (minimizar, maximizar/restaurar, cerrar): `--wc-w` × `--titlebar-h`, sin radio, pegados al borde derecho; hover `--surface-2`, cerrar con `--bad-soft`/`--bad` (nunca rojo sólido), foco hacia adentro. Sin foco la ventana baja el logo a `--faint` (`body.win-blur`). Maximizada: sin borde exterior ni franjas `.rz`. Fuera de la ventana propia (navegador) los botones de ventana se ocultan.

- **Barra lateral** (`nav.nav`, bajo el header, sticky, alto completo): botón ☰ (`.nav-toggle`, `aria-expanded`) y los 5 ítems `.nav-item` (`#tab-proc|work|lib|share|huh`, icono SVG 20px + `.nav-label`; `aria-current="page"` en el activo), de `--nav-item-h` de alto. Abierta `--sidebar-w`; cerrada `--sidebar-w-min` (solo iconos, con el nombre como tooltip `data-tip` al hover y al foco de teclado). Activo: indicador `.nav-ind` (`--surface-3` con franja `--accent` a la izquierda) que se desliza entre ítems. Estado en `localStorage` (`djhub.nav`), abierta la primera vez; `Ctrl + B` la alterna. Capa `--z-menu`.
- **DJ huh?** (`#view-huh`, quinto ítem, ícono de signo de pregunta en círculo): un `iframe#huh-frame` que llena todo el espacio a la derecha de la barra lateral y bajo el header (sin padding ni `max-width`; `body.huh-view`), en cualquier ancho; solo se desplaza el iframe. Sin estado vacío propio más que `.empty-state` («No se pudo abrir la guía. Reinicia DJ hub.»). La tarjeta flotante `.nowplaying` se oculta en esta vista.
- **Logo grande** (Descarga e intro): el «hub» lleva detrás una luz redonda (`::before` con `radial-gradient` en `--accent`), no un `box-shadow`, que se veía como un rectángulo cortado. Respira solo mientras se procesa (en la intro, siempre).
- **Intro** (`.intro`, capa `--z-intro`): al abrir, fondo `--bg` con el logo y un brillo suave en `--accent`; la app queda oculta (`body.booting`) hasta el primer estado y un mínimo de `--intro-min` (se quita igual a los `--intro-max`). Luego entran, escalonados y con desplazamiento de `--s2`, el header, la barra lateral y el contenido (`body.entering`). Con `prefers-reduced-motion`, solo un fundido corto.
- **Diálogos**: nunca los nativos del navegador (`confirm`, `prompt`, `alert`). Se usan `askConfirm(mensaje, {titulo, ok, cancelar, peligro})` y `askText(etiqueta, {titulo, placeholder, ok})`, que devuelven una Promise sobre `#confirm`. Título corto en forma de pregunta, mensaje de apoyo y botones con verbo concreto; `peligro` usa `.btn-danger` y deja el foco en Cancelar. Esc o clic en el fondo cancelan, el foco vuelve a donde estaba y no se apilan.
- **Botones de la cola**: viven en la cabecera de la lista de canciones (`.run-head .chips`, `queueBar()`): «Detener restantes», «Reintentar fallidas (N)» (SoundCloud + las que esperan a YouTube) y ⋯ (menú `ctxShow`: Quitar en espera, Quitar terminadas, Historial). La tarjeta de playlists solo lleva título, contador y filas. Sin playlist en curso pero con cola o canciones esperando a YouTube, la misma cabecera aparece sola. El aviso con «Pasar a Faltantes» es un botón `.btn-ghost` al final del cuadro de notas `.notes`.
- **Banda con acción principal y ⋯** (`vpnNotes()`, un `.notes` aparte): texto de una línea que envuelve (`.notes-t`, `min-width: 0`), un solo botón visible `.btn-ghost .btn-sm` con ícono («Reintentar») y un ⋯ (`aria-haspopup="menu"`, `aria-label="Más opciones"`) que abre `ctxShow` con las alternativas; lo destructivo pide `askConfirm`. Se usa para las canciones bloqueadas en tu país y solo aparece si hay alguna.
- **Progreso por canción** (`.tprog > i`, `role="progressbar"` con `aria-label` y `aria-valuenow`): línea de 2px superpuesta en el borde inferior de la fila (`.track` es `position: relative`), así no mueve el layout. Sale mientras el estado es «Descargando…» (SoundCloud o YouTube) y desaparece al terminar. Sin porcentaje (`.ind`) es indeterminada: ancho completo atenuado con el brillo recorriendo. El texto «% · velocidad · tiempo» va en la línea del estado, con `.tspeed`.
- **Menú de campos de texto**: clic derecho en input de texto, búsqueda, url, número, textarea o contenteditable abre `ctxShow` con Deshacer, Cortar, Copiar, Pegar y Seleccionar todo, y deshabilita lo que no aplica (sin selección, solo lectura, contraseña). Devuelve foco y selección al campo antes de actuar. Pegar usa `navigator.clipboard` y, si falla, `leer_portapapeles` de la ventana. Los atajos de teclado no se tocan.
- **Aviso de error** (`.toast.bad.persist`, `role="alert"`): no se cierra solo; lleva un botón ✕ (`.toast-x`, `aria-label="Cerrar aviso"`) y también se quita con Esc o al llegar otro aviso. Los avisos normales siguen cerrándose solos.
- **Fila que se resuelve de a una** (`.wrow.leaving`): sale al instante con un desvanecido de `--dur-fast` (sin animación con `prefers-reduced-motion`); el foco pasa a la fila siguiente (o a la anterior si era la última). Si el servidor falla, la fila vuelve y sale un aviso corto.
- **Componentes opcionales** (`#comp-bar`, `#s_comprow`, `#compn` y modal en `#confirm`): bajo el formulario de Descarga aparece «Instalar herramientas» solo si falta algún componente; en Ajustes → Equipo y registro, la fila `.set-kv` `#s_comprow` muestra el estado y abre el modal. El modal usa tarjetas `.comp-item` con casilla, nombre, descripción y tamaño en Fira Code (`tabular-nums`), barra `.bar.comp-bar` indeterminada al instalar, detalle técnico plegable `.comp-det` y opción «Seguir en segundo plano». Al seguir en segundo plano aparece la tarjeta flotante `#compn` (estilo `.ytn`). Si un paso se activa sin su componente, el aviso confirma e instala antes de dejarlo prendido.

## 7. Prohibido

- ❌ Emojis como íconos (usar los SVG de `IC`, trazo 1.8, 16px).
- ❌ Más de un color de acción por pantalla; degradados de fondo; glow fuerte.
- ❌ Texto < 11px o con contraste < 4.5:1.
- ❌ Cambios de estado instantáneos (mínimo 150ms) o hovers que muevan el layout.
- ❌ Quitar el foco visible.
- ❌ Scroll horizontal en móvil (probar 390px).

## 8. Checklist antes de entregar una pantalla

- [ ] Solo tokens `var(--…)`, sin hex, `rgba()` ni radios y duraciones en px/s (las animaciones en bucle, como `spin` o `shimmer`, son la excepción)
- [ ] Títulos en Outfit, números en Fira Code
- [ ] Hover 150–300ms, `cursor: pointer` en todo lo clicable
- [ ] Foco visible con teclado
- [ ] `prefers-reduced-motion` respetado
- [ ] 390 · 768 · 1024 · 1440 px sin scroll horizontal
- [ ] Estados con texto/ícono además del color
