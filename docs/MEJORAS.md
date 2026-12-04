# Mejoras y deuda técnica

Arreglos, pulido de interfaz, integración y deuda técnica. Cambios acotados, sin diseño grande detrás, que se pueden hacer por separado. Las funciones nuevas van en [ROADMAP.md](ROADMAP.md).

Cada entrada lleva *Hoy*, *Qué cambiar*, *Criterio de éxito* y un tamaño (chico o mediano). Al implementarla, sale de aquí.

## Equivalentes: calibrar el umbral y elegir otro candidato

**Hoy:** el umbral para bajar solo un equivalente (`yt_umbral`) sigue en 8. La medición con 34 canciones de schranz (`tests/fixtures/equivalentes_schranz.json`) salió entera «exacta», así que no tuvo casos en la zona difícil (8–10 puntos). En **Procesamiento → Equivalentes** cada fila muestra solo el mejor candidato, y para escuchar el de «Por confirmar» hay un reproductor de YouTube embebido.

**Qué cambiar** (mediano):
- Medir con una playlist que tenga casos dudosos (`tests/medir_equivalentes.py`), revisar los resultados con el usuario y fijar `yt_umbral`. Guardar la prueba en `tests/fixtures/`.
- Elegir otro candidato de la lista (el backend ya acepta `yt_id` en `confirmar_pendiente`) y atajos de teclado en la pestaña.

**Criterio de éxito:** más del 85 % de la playlist de prueba resuelta sin escribir nada, sin canciones equivocadas que no lleven la marca.

## Sharing: borrar de la nube y reintentar por canción

**Hoy:** un *manager* no puede borrar canciones de la biblioteca en la nube desde la app (el roadmap lo decidía como acción solo para *managers*). Si una subida falla, la interfaz solo muestra «N con error» y un Reintentar general.

**Qué cambiar** (mediano):
- Endpoint y acción **Borrar de la nube** para *managers* (audio y análisis del hash), con confirmación.
- `estado()` devuelve qué canciones fallaron y por qué; la interfaz las lista con Reintentar por canción.
- En el estado «acceso revocado», mostrar también «Desconectar este PC».

**Criterio de éxito:** un *manager* limpia la nube sin salir de DJ hub, y quien sube sabe qué canción falló.

## Sharing: organización con dos PCs del mismo nombre

**Hoy:** `usuarios/<nombre>/organizacion.json` lo escribe entero cada PC. Si una persona usa dos PCs con el mismo nombre, gana el último que publicó.

**Qué cambiar** (chico): publicar por PC (`usuarios/<nombre>/organizacion-<pc>.json`) y que «Sincronizar con…» junte las de esa persona, o avisar al conectar un segundo PC.

**Criterio de éxito:** con dos PCs, la organización publicada incluye las canciones de los dos.

## Sharing: el foco no siempre vuelve a «Cambiar…»

**Hoy:** al cerrar el diálogo «Carpetas que se suben», el foco vuelve al botón **Cambiar…** que lo abrió. Si el panel se repintó mientras el diálogo estaba abierto (el vigilante refresca Sharing), ese botón ya no existe y el foco cae al inicio de la vista.

**Qué cambiar** (chico): al cerrar, si el botón guardado ya no está en el documento, buscar el nuevo **Cambiar…** por su id o clase y enfocarlo.

**Criterio de éxito:** con teclado, tras cerrar el diálogo el foco siempre queda en **Cambiar…**.
