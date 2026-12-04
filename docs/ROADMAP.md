# Roadmap

Funciones nuevas para más adelante. No están en desarrollo. Los arreglos, el pulido y la deuda técnica van en [MEJORAS.md](MEJORAS.md).

## 1. Sharing: otros servicios y compartir una parte

*Sharing* con Cloudflare R2 ya está en la app (ver [USO.md](USO.md) y [TECHNICAL.md](TECHNICAL.md)). Queda para más adelante:

- **Otros servicios de almacenamiento:** Google Drive, OneDrive, MEGA y Backblaze B2. El código de la nube debe quedar detrás de una capa con unas pocas operaciones (listar, subir, bajar, borrar, invitar y revocar), para que agregar otro servicio sea escribir una pieza nueva y no rehacer *Sharing*.

  Lo que cambia con cada servicio:

  | | Cloudflare R2 | Google Drive / OneDrive | MEGA |
  |---|---|---|---|
  | Gratis | 10 GB | 15 GB / 5 GB, compartidos con el correo | 20 GB |
  | Bajar | Gratis y sin límite | Drive limita cuántas veces al día se baja un mismo archivo compartido | Cuota de transferencia en la cuenta gratis: bajar muchos GB de una vez se corta por horas |
  | Quien se une | Pega un código y listo, sin cuenta | Necesita cuenta de Google o Microsoft y aceptar la carpeta compartida | Necesita cuenta de MEGA |
  | Roles | Un acceso por persona, creado y revocado desde DJ hub | Lector o editor, que se asignan en la web del servicio o por correo | Solo lectura o lectura y escritura, desde MEGA |
  | Cómo se conecta DJ hub | Directo a su API, con las llaves | Con rclone e inicio de sesión en el navegador, o con la carpeta del cliente de escritorio | Con rclone o MEGAcmd |
  | Quién paga el espacio | El dueño, en una sola cuenta | Cada uno, en su cuota, lo que sube | Cada uno, en su cuota |
  | Lo malo | Cloudflare pide un método de pago aunque sea gratis, y crearlo es más técnico | Las apps que usan su API necesitan verificación de Google; sin ella, la sesión vence cada pocos días | Los límites de transferencia |

  **Lo que aporta R2:** que el invitado no necesita nada (ni cuenta ni programa), que los roles y la revocación se manejan desde DJ hub, y que bajar no tiene límites. Con Drive u OneDrive, la parte de subir, bajar y comparar sería igual, pero invitar y dar roles se haría fuera de la app, y cada miembro tendría que conectar su cuenta. La vía más razonable para agregarlos es **rclone**, que ya resuelve el inicio de sesión de cada servicio.
- Compartir solo una parte (una playlist o una carpeta) con alguien. En R2 eso sería otro bucket.
- Compartir playlists y sets (ver idea 4).

## 2. Seguimiento automático de novedades

**Hoy:** hay que pegar cada link a mano.

**Idea:** seguir playlists, artistas o sellos de SoundCloud y YouTube, y que DJ hub revise solo cada cierto tiempo y procese lo nuevo (descargar, analizar, clasificar y exportar), sin IA y en segundo plano.

- Lista de fuentes seguidas en **Ajustes**, cada una con su carpeta destino opcional y sus interruptores (analizar, hot cues, exportar).
- Revisión al abrir la app y cada pocas horas, mientras está abierta. Un aviso de Windows dice «5 canciones nuevas de <playlist>».
- Recordar lo ya visto para no volver a bajarlo, aunque se haya mandado a la papelera.
- Con *Sharing* (idea 1), si **uno** sigue la fuente y comparte lo que sale, a los demás les llega sin seguirla.

**Criterio de éxito:** agregar una playlist seguida y no volver a pegar sus links nunca más.

## 4. Playlists y curva de energía del set

**Idea:** crear o importar playlists dentro de la app y ver cómo fluye el set.

- Crear playlists arrastrando canciones desde Biblioteca, e importar las de VirtualDJ, rekordbox o un M3U.
- Gráfico de la curva del set: energía (1–10), BPM y tonalidad de cada canción en orden, con avisos de saltos bruscos (BPM ±6, choque de tonalidad en la rueda Camelot, caída de energía).
- Sugerir la siguiente canción según energía objetivo, BPM y tonalidad compatible.
- Ordenar automáticamente para una curva elegida (subida progresiva, picos, warmup → peak → cierre).
- Exportar la playlist a VirtualDJ, rekordbox y M3U.
- Con *Sharing* (idea 1), poder compartir también playlists y sets.

## Otros

- Soporte completo para Linux (instalador, selector de carpetas, notificaciones) y exportar a Mixxx.
