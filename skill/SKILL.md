---
name: organizador-musica-dj
description: Descarga y organiza música electrónica nueva: baja playlists de SoundCloud, busca equivalentes en YouTube si hay DRM, borra copias, limpia nombres/tags y clasifica por género según una config.
---

# Organizador de música DJ (con script)

Una sola petición ("descarga esta playlist: <link>") dispara todo el flujo, sin pausas intermedias: correr el script, resolver las dudas que deje y dar el informe. Si la petición es «resuelve las dudas pendientes» (viene de la interfaz gráfica, paso 5), salta directo a la sección 3: no descargues ni proceses nada nuevo. El trabajo mecánico lo hace `python -m djhub organize`; tú solo lo lanzas y resuelves la cola de revisión, que es corta. Basta un modelo ligero (Sonnet). No leas el log completo ni archivos de música uno por uno.

## 1. Preparar

- La herramienta es la carpeta de DJ hub (`djhub/` y `config/config.json`). Si no sabes dónde está, pregúntalo una vez.
- Primera vez: `python -m djhub organize doctor`. Sin `config.json`: `python -m djhub organize init --root "<carpeta de música>"`. Con una colección nueva, haz primero un simulacro con `run "<url>" --dry-run`.

## 2. Ejecutar y esperar

- Link de playlist: `python -m djhub organize go run "<url>"`. Música ya en la carpeta de descargas: `python -m djhub organize go process`.
- `go` usa el watcher de la persona si está activo, o corre directo si esta shell tiene red. Imprime el avance y al final el código del trabajo.
- Si termina con `SIGUE CORRIENDO` (código 124), llama `python -m djhub organize wait <id>` hasta que termine. No preguntes ni avises entre llamadas.
- Si dice que no hay red ni watcher: pídele a la persona, una sola vez, que deje corriendo `python -m djhub organize watch` en su PC, y detente ahí.
- No muevas, renombres ni borres archivos a mano. Nada se borra: las copias van a `_papelera`.

## 3. Resolver las dudas (sin preguntar)

Al terminar, lee solo `<base_dir>/_config/review.json` y `<base_dir>/_config/audit.json` (`base_dir` está en `config/config.json`; si está vacío, usa `music_root`). Cada caso lleva una `key`.

- `artist`: falta el artista. Confírmalo con una búsqueda web rápida; si no lo confirmas, no respondas ese caso. No inventes.
- `genre`: género dudoso. Elige una de las `options` solo si estás seguro.
- `yt`: sin equivalente claro. Elige el `yt_id` de un candidato que sea la misma canción o `null`. Si el candidato lleva `otra_version: true` (típico: el Extended está protegido y solo existe el video oficial, más corto), acéptalo cuando artista y canción coincidan y la diferencia sea razonable: el script quitará «Extended» del título y lo avisará en el informe. No aceptes remixes, sped up ni homónimos de otro género.
- `audit.json`: revisa `por_defecto` y la `muestra`. Si algo es claramente de otro género o está mal nombrado, corrígelo.

Escribe `<base_dir>/_config/decisiones.json` y aplícalo con `python -m djhub organize go apply`:

```json
{"answers": [
  {"key": "3ced72", "artist": "Nombre Artista"},
  {"key": "01c54e", "folder": "Psytrance"},
  {"key": "e6902d", "yt_id": "abc123XYZ_0"}
 ],
 "config_add": {
  "genre_artists": {"Psytrance": ["Artista que faltaba en la config"]},
  "aliases": {"Nombre largo aka X": "X"}
 }}
```

`config_add` hace que el script lo resuelva solo la próxima vez: úsalo siempre que descubras un artista, sello o alias nuevo. Si `apply` descarga un equivalente y deja casos nuevos, repite este paso una vez más.

## Reglas que ya aplica el script (no las repitas a mano)

- Versiones distintas de una misma canción (otra mezcla, VIP, Dub, Extended vs Original) se conservan todas. Solo se mueven a `_papelera` las copias exactas: mismo título, versión y duración (±2 s), y artista compatible.
- Radio Edit o «(Mixed)» junto a otra versión: se conservan y se listan como «posible sobra».
- Previews de ~30 s no entran a la colección: se dejan en la carpeta de descargas para volver a bajarlas.
- `.webm` y `.opus` se convierten a m4a. Nombre `Artista - Título.ext`, tags artist/title/genre, carátula de SoundCloud cuando existe. Nunca sobrescribe y no calcula BPM ni tonalidad.
- Género: por las palabras clave, artistas y sellos de `config.json`; lo que no encaja va a la carpeta por defecto, y los empates a la cola de revisión.

## 4. Informe final

Resume en pocas líneas (incluye las canciones que quedaron con otra duración que la de SoundCloud, sección «Version de YouTube con otra duracion»): cuántas canciones se movieron, repetidas a `_papelera`, previews a re-descargar, posibles sobras, qué dudas resolviste y qué queda pendiente. Lo que no tenga equivalente se entrega con su link de SoundCloud (sugerir comprarlo o buscar el FREE DL).
