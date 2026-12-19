# Roadmap

Funciones nuevas para más adelante. No están en desarrollo. Los arreglos, el pulido y la deuda técnica van en [MEJORAS.md](MEJORAS.md).

## 1. Sharing: otros servicios y compartir una parte

*Sharing* con Cloudflare R2 o Google Drive ya está en la app (ver [USO.md](USO.md) y [TECHNICAL.md](TECHNICAL.md)). Queda para más adelante:

- **Otros servicios de almacenamiento:** OneDrive, MEGA y Backblaze B2. La interfaz `Storage` ya deja agregar uno escribiendo una pieza nueva (ver `sharing/drive.py` como molde); lo que cuesta es el inicio de sesión y los permisos por persona de cada servicio. MEGA, además, limita la transferencia diaria en la cuenta gratis.
- Compartir solo una parte (una playlist o una carpeta) con alguien. En R2 eso sería otro bucket.
- Compartir listas y sets (ver idea 4).

## 4. Listas: importar, curva del set y recomendaciones

### Para qué
Sobre las listas que ya se arman en la Biblioteca (por carpetas, subgéneros y a mano, exportadas a VirtualDJ, rekordbox y M3U), traer listas hechas en otros programas, ver cómo fluye un set y recibir recomendaciones.

### Hoy
- Las listas existen y se exportan (ver `docs/USO.md` y `docs/TECHNICAL.md`). Las de regla van por carpeta y artista; las agregadas a mano, en el orden en que se agregaron. No se pueden reordenar.
- No se importan listas de otros programas ni hay listas anidadas.

### Decisiones
- Reordenar arrastrando llega con la curva del set, no antes.

### Por decidir
- **Listas anidadas** (carpetas de listas, por ejemplo «Sets 2026 / Hard»): ¿hacen falta?
- **Sharing:** compartir una lista (sus reglas o su contenido) con los demás miembros. Va con la idea 1.

### Etapas
1. **Importar** listas de VirtualDJ, rekordbox o un M3U como listas a mano.
2. **Curva del set:** reordenar arrastrando; gráfico con energía (1–10), BPM y tonalidad de cada canción en orden, con avisos de saltos bruscos (BPM ±6, choque de tonalidad en la rueda Camelot, caída de energía).
3. **Recomendaciones:** ventana que sugiere la siguiente canción según energía objetivo, BPM y tonalidad compatible, y ordenar automáticamente para una curva (subida progresiva, picos, warmup → peak → cierre).
4. **Compartir listas y sets** con *Sharing* (idea 1).

### Criterio de éxito
Importar una playlist de VirtualDJ como lista, reordenarla arrastrando y ver en la curva dónde hay un salto brusco de BPM o tonalidad.

## 5. Configuración de programas DJ por Sharing (Rekordbox pendiente)

### Para qué
Llevar a otra máquina (el portátil, o la persona con la que se comparte) los mappers, pads y ajustes del programa DJ, sin pasos por fuera de DJ hub.

### Hoy
- **VirtualDJ ya está implementado** (`sharing/vdj_config.py`, rutas `/api/sharing/vdj*` y diálogo **Config. VirtualDJ** en Sharing): exporta mappers, pads y ajustes filtrando cuenta, audio y rutas (desde la carpeta local de VirtualDJ o desde un respaldo `.zip`), sube a `usuarios/<nombre>/configuracion/virtualdj/paquete.json`, avisa cuando otra persona comparte la suya y aplica fusionando sobre `settings.xml` con backup previo en `backups-djhub/` y VirtualDJ cerrado.
- **Rekordbox** todavía no existe; queda pendiente cuando se decida qué archivos equivalentes compartir.

### Criterio de éxito (pendiente)
Extender el mismo flujo de exportar, filtrar datos personales, respaldar y aplicar con un botón a Rekordbox.

## 6. DJ huh? conectada con tu biblioteca

### Para qué
Que la guía use tu música y no solo ejemplos: pasar de una canción o una lista al tema que le sirve.

### Hoy
- DJ huh? ya es una vista de la app y se actualiza sola (ver [USO.md](USO.md) y [TECHNICAL.md](TECHNICAL.md)), pero no sabe qué canciones tienes.
- Corre aislada, en su propio puerto y sin token. La app y la guía solo se hablan con mensajes.

### Decisiones
- La guía no llama a la API de la app: la app le manda por mensaje solo el dato que necesita (una key, una lista de energías).

### Por decidir
- Si vale la pena antes o después de la curva del set (idea 4), que cubre parte de lo mismo.

### Etapas
1. Desde una canción, «Ver qué pega» abre la rueda en su key.
2. Desde una lista, la curva del set con su energía real.

### Criterio de éxito
Clic derecho en una canción en 8A, «Ver qué pega», y la rueda aparece con 8A sonando.

## Otros

- Soporte completo para Linux (instalador, selector de carpetas, notificaciones) y exportar a Mixxx.
