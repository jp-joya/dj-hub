# DJ hub · Design System Master

> **Lógica:** al construir una pantalla, mira primero `design-system/dj-hub/pages/<pantalla>.md`.
> Si existe, sus reglas **mandan** sobre este archivo. Si no, sigue este archivo al pie de la letra.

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
| Texto secundario | `--muted` | `#A3AEC2` |
| Texto terciario (≥4.5:1 sobre fondo) | `--faint` | `#7A869C` |
| Acento / CTA | `--accent` / `--accent-2` | `#22C55E` / `#4ADE80` |
| Texto sobre acento | `--accent-ink` | `#052E16` |
| Acento suave (fondos) | `--accent-soft` | `rgba(34,197,94,.14)` |
| Selección | `--brand` / `--brand-soft` | `#6366F1` / `rgba(99,102,241,.16)` |
| OK · Aviso · Error · Info | `--ok` `--warn` `--bad` `--info` | `#4ADE80` `#FBBF24` `#F87171` `#A5B4FC` |

Cada estado tiene su `*-soft` para fondos de chip/banner. Nunca hex sueltos en componentes: siempre `var(--token)`.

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
- Radios: `--radius-sm 8` (botones, inputs) · `--radius 12` (cards) · `--radius-lg 16` (modales, campo de links) · pill 99 (chips, toggles).
- Sombras: `--shadow-md 0 6px 20px -10px rgba(0,0,0,.6)` cards · `--shadow-lg 0 18px 48px -18px rgba(0,0,0,.75)` modales, menús, toasts.
- Ancho: 980px en Descarga; hasta 1680px en Biblioteca/Procesamiento. Gutter móvil 16px.

## 5. Movimiento (Motion 6)

| Token | Valor | Uso |
|---|---|---|
| `--dur-fast` | 150ms | color, borde, hover |
| `--dur` | 220ms | menús, modales (opacidad), presión |
| `--dur-slow` | 320ms | entrada de vistas, panel lateral, indicador de pestañas |
| `--ease-out` | `cubic-bezier(.22,1,.36,1)` | entradas y desplazamientos |
| `--ease-spring` | `cubic-bezier(.34,1.56,.64,1)` | modales, toasts, botón al presionar |

Patrones implementados:
- **Pestañas:** indicador (`.tab-ind`) que se desliza a la pestaña activa.
- **Vistas:** al mostrarse entran con fade + 8px hacia arriba (`viewIn`).
- **Modales:** escala .97→1 con resorte; fondo con blur 4px. Panel lateral desliza con `ease-out`.
- **Botón primario:** se eleva 1px con halo verde al hover; todos los botones `scale(.96)` al presionar.
- **Progreso:** barra con brillo que recorre mientras descarga.
- **Logo:** las barras del ecualizador se mueven mientras hay canciones procesándose (`body:has(.dot.trabajando)`).
- **Reproductor:** sube con resorte al empezar a sonar; el botón ▶ activo brilla en verde. «Editar» convierte la misma tarjeta en editor (cues arrastrables sobre la onda, pads 1–8).
- **Descarga:** la barra de links está centrada cuando no pasa nada; al haber cola se compacta hacia arriba (`#view-proc.compact`, 420ms `ease-out`). Los pasos viven pegados a la barra (`.drop-opts`), planos.
- **Actualizar:** `.btn-refresh` se llena de verde según el tiempo de la última actualización, la flecha gira al hover y termina en «Listo».
- **Biblioteca/Procesamiento (escritorio):** cabecera, pestañas y barras fijas; solo la lista hace scroll (`body.app-fixed`).
- **Avisos pequeños** (yt-dlp desactualizado): tarjeta abajo a la izquierda, no bloquea.

Reglas:
- No animar filas que se repintan con cada sondeo (listas de canciones, tabla): solo contenedores que aparecen una vez.
- Sin rebote (`spring`) en tablas o datos densos.
- Solo `transform` y `opacity` (el indicador de pestañas anima `width`, aceptado por ser un elemento pequeño).
- `prefers-reduced-motion: reduce` → todo instantáneo y sin brillo.

## 6. Componentes

- **Botón primario** `.btn-primary`: verde, texto `--accent-ink`, 36px (44px en el campo de links), radio 8–10.
- **Botón secundario** `.btn-ghost`: transparente con borde `--border`; hover `--surface-2`.
- **Peligro** `.btn-danger`: texto `--bad`, fondo `--bad-soft` al hover.
- **Card** `.card`: `--surface`, borde `--border`, radio 12, `--shadow-md`.
- **Input/Select** `.field`: `--surface-2`, foco con borde verde + halo `--accent-soft` 3px.
- **Chips de estado** `.chip.ok|warn|bad|info`: pill con fondo `*-soft`.
- **Etiquetas de datos** `.tag`: Fira Code, `--surface-3`; género en verde suave.
- **Energía** `.energy`: 10 barras, encendidas con verde → verde claro.
- **Toggles** `.tgl`: pill; encendido con borde `--accent-line` y fondo `--accent-soft`.
- **Selección** de fila/filtro/playlist: `--brand-soft`.
- **Foco visible** siempre: `outline 2px var(--accent)` con offset 2px.

## 7. Prohibido

- ❌ Emojis como íconos (usar los SVG de `IC`, trazo 1.8, 16px).
- ❌ Más de un color de acción por pantalla; degradados de fondo; glow fuerte.
- ❌ Texto < 11px o con contraste < 4.5:1.
- ❌ Cambios de estado instantáneos (mínimo 150ms) o hovers que muevan el layout.
- ❌ Quitar el foco visible.
- ❌ Scroll horizontal en móvil (probar 390px).

## 8. Checklist antes de entregar una pantalla

- [ ] Solo tokens `var(--…)`, sin hex sueltos
- [ ] Títulos en Outfit, números en Fira Code
- [ ] Hover 150–300ms, `cursor: pointer` en todo lo clicable
- [ ] Foco visible con teclado
- [ ] `prefers-reduced-motion` respetado
- [ ] 390 · 768 · 1024 · 1440 px sin scroll horizontal
- [ ] Estados con texto/ícono además del color
