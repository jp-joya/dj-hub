# Roadmap

Ideas para más adelante. No están en desarrollo.

## 1. Equivalentes de YouTube automáticos (estilo TuneMyMusic)

**Hoy:** lo que no baja de SoundCloud (DRM o bloqueado en tu país) queda en *Faltantes*. Ahí se pega a mano el link de YouTube o se exporta un TXT para armar la playlist en TuneMyMusic.

**Idea:** que DJ hub arme solo la playlist equivalente, sin salir de la app.

- TuneMyMusic hace esto: lee artista, título y duración de cada canción de origen, busca en el destino, puntúa los candidatos (título normalizado, artista, duración) y deja que el usuario revise los dudosos.
- DJ hub ya tiene casi todo: `core/youtube.py` busca y puntúa candidatos (versión, duración, artista) y `core/missing.py` guarda las faltantes. Lo que falta:
  - buscar en lote en segundo plano apenas una canción cae en Faltantes;
  - una vista de revisión rápida (escuchar 30 s del candidato, aceptar o elegir otro, todo con teclado);
  - aceptar en lote los matches seguros (misma versión y ±3 s);
  - opcional: buscar también en YouTube Music y Bandcamp, y exportar la lista como playlist de YouTube.
- Criterio de éxito: más del 80 % de las faltantes resueltas sin escribir nada.

## 2. Playlists y curva de energía del set

**Idea:** crear o importar playlists dentro de la app y ver cómo fluye el set.

- Crear playlists arrastrando canciones desde Biblioteca, e importar las de VirtualDJ, rekordbox o un M3U.
- Gráfico de la curva del set: energía (1–10), BPM y tonalidad de cada canción en orden, con avisos de saltos bruscos (BPM ±6, choque de tonalidad en la rueda Camelot, caída de energía).
- Sugerir la siguiente canción según energía objetivo, BPM y tonalidad compatible.
- Ordenar automáticamente para una curva elegida (subida progresiva, picos, warmup → peak → cierre).
- Exportar la playlist a VirtualDJ, rekordbox y M3U.

## Otros

- Soporte completo para Linux (instalador, selector de carpetas, notificaciones) y exportar a Mixxx.
- Instalador firmado para que Windows no muestre la advertencia de SmartScreen.
