# Mejoras y deuda técnica

Arreglos, pulido de interfaz, integración y deuda técnica. Cambios acotados, sin diseño grande detrás, que se pueden hacer por separado. Las funciones nuevas van en [ROADMAP.md](ROADMAP.md).

Cada entrada lleva *Hoy*, *Qué cambiar*, *Criterio de éxito* y un tamaño (chico o mediano). Al implementarla, sale de aquí.

## Sharing con Drive: probar con Google real

**Hoy:** el backend de Google Drive (`sharing/drive.py`, `drive_login.py`, invitaciones `djhub2:`, asistente en la interfaz) está implementado y probado solo contra un Drive falso en memoria. Nunca se ha corrido contra Google. Cómo funciona: [TECHNICAL.md](TECHNICAL.md), sección Sharing → Drive.

**Qué cambiar** (mediano): crear el proyecto de Google Cloud (guía en [DESPLIEGUE.md](DESPLIEGUE.md)) y probar con **dos cuentas propias** (A crea, B se une; B en otra carpeta de datos con `DJHUB_CONFIG` y `DJHUB_DATA`). Comprobar, en este orden:
1. A inicia sesión (abre el navegador y vuelve a DJ hub), crea la biblioteca y aparece «DJ hub - nombre» en su «Mi unidad» (`parents: ["root"]`).
2. A comparte una canción pequeña y su análisis.
3. A invita el correo de B como *listener*: ¿`permissions.create` con `sendNotificationEmail=false` lo acepta? Probar también un correo sin cuenta de Google (el mensaje esperado es «Google no aceptó ese correo…»).
4. B pega el código `djhub2:`, inicia sesión con su cuenta y baja la canción. Con la cuenta equivocada debe decir que no tiene acceso.
5. A cambia a B a *producer*; B sube una canción. ¿Gasta la cuota de B o la de A? ¿Un editor puede compartir por defecto?
6. A revoca a B: B debe ver «Ya no tienes acceso a esta biblioteca». Mirar si `files.list` sobre la carpeta revocada devuelve vacío o 404 (ambos están cubiertos).
7. Subir y bajar un archivo de más de 8 MiB (subida reanudable por trozos) y comprobar que la descarga por `Range` (respuesta 206) llega íntegra, con el hash igual. Si Drive responde 200 completo ignorando el `Range`, la descarga sale corrupta: corregir en `DriveClient.descargar`.
8. Modo producción sin verificar: la pantalla «Google no ha verificado esta app» aparece una vez y el token no vence a los 7 días. Si Google lo rechaza, usar el modo de prueba (7 días, usuarios de prueba) y probar «Volver a iniciar sesión».
9. Cuota de subida diaria (750 GB) y errores 429: solo revisar que el mensaje sea corto y que reintente.

**Criterio de éxito:** el ciclo completo (crear, invitar, unirse, sincronizar, cambiar rol, revocar, volver a iniciar sesión) funciona con dos cuentas reales; lo que no se comporte como se supuso se corrige en `drive.py` y la prueba de ese caso se agrega a `tests/fake_drive_cuentas.py`. Al terminar, quitar de TECHNICAL.md el párrafo «Falta verificar con una cuenta real de Google Drive».

## Sharing con Drive: capturas y límites conocidos

**Hoy:** las capturas de `docs/img/` del asistente de Sharing (paso «Conecta Cloudflare», que ahora va después de elegir dónde guardar), del diálogo Invitar y de la cabecera del panel (ahora con el chip del backend) quedaron viejas. Además, tres cosas de la interfaz y el motor quedaron sin hacer:
- En «Unirme» con Drive, si la cuenta no tiene acceso (`codigo_invalido`) el mensaje sale en el paso del nombre y hay que dar «Atrás» para usar otra cuenta.
- La interfaz detecta la sesión caducada por `codigo:"drive_sesion_caducada"` y por el texto de `est.error`; ya existe `error_codigo` en `estado()` y debería usarlo en vez del texto.
- `resumen_subida` (`cabe_gratis`, `costo_mensual_usd`) sigue calculando con el límite de 10 GB de Cloudflare también con Drive.

**Qué cambiar** (chico): rehacer las capturas; usar `error_codigo` en la interfaz; ofrecer «Usar otra cuenta» en el mismo paso; que `resumen_subida` ignore el costo con Drive.

**Criterio de éxito:** las capturas coinciden con la pantalla, la interfaz no depende del texto de los errores y con Drive no aparece ningún aviso de 10 GB ni de costo.

## Sharing: invitación abierta, código corto o QR (sin registrar a cada persona desde el PC original)

**Hoy:** para invitar a alguien hay que abrir DJ hub en un PC con rol *manager* y escribir los datos de esa persona (nombre en Cloudflare, correo de Google en Drive), generando un código largo (`djhub1:` / `djhub2:`) ligado a esa invitación puntual. Si instalas DJ hub en otro PC y no tienes a mano el PC original, no puedes generar una invitación nueva y toca reutilizar un código viejo pensado para otra persona.

**Qué cambiar** (mediano):
- Permitir una **invitación abierta / reutilizable** por rol (sin tener que pre-registrar el nombre de cada persona antes de invitar) para que quien se una escriba su propio nombre al entrar y quede registrado en `miembros/`.
- Facilitar el intercambio con un **código más corto/recordable o código QR** escaneable en lugar de depender solo de una cadena larga (evaluando cómo resolver permisos en Drive —p. ej. enlace compartido de carpeta o acceso con cuenta propia— y un token reutilizable por rol en Cloudflare R2, con opción de rotar/desactivar el enlace cuando el *manager* quiera).
- Permitir también vincular un segundo PC propio sin necesitar el primer PC encendido (p. ej. iniciando sesión con la misma cuenta de Google en Drive y detectando la carpeta «DJ hub - …» existente).

**Criterio de éxito:** el *manager* puede compartir un código corto o QR abierto sin escribir el nombre de quien se une, cada persona se registra con su propio nombre al entrar, y el dueño puede conectar un segundo PC sin depender de tener el primero a la mano.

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

## Procesamiento: «Mover todas a la sugerida» y «Mover a…» masivo

**Hoy:** «Mover todas a la sugerida» corre `catalog.process`, que mueve archivos sin `vdj.registrar_movidas` (VirtualDJ pierde la ruta). La barra masiva «Mover a…» (`workMoveTo`) ignora `r.errors` y ofrece Deshacer aunque no se haya movido nada. Las acciones por fila ya usan `/api/library/bulk` y no tienen estos problemas.

**Qué cambiar** (chico): que el mover de `catalog.process` registre las rutas en VirtualDJ como la Biblioteca, y que `workMoveTo` muestre los errores y solo ofrezca Deshacer si algo se movió.

**Criterio de éxito:** tras mover en lote desde Procesamiento, VirtualDJ conserva cues e historial y los errores se ven.

## Análisis: tempo variable y energía en géneros no electrónicos

**Hoy:** el grid tiene un solo BPM por canción, así que se desfasa con bateristas en vivo (salsa, rock). La energía se mide contra toda la biblioteca: si es casi toda techno, el reggaeton o el hip hop quedan casi siempre en 1 o 2.

**Qué cambiar** (mediano):
- Marcar `bpm_dudoso` cuando el tempo cambia a lo largo de la canción.
- Calibrar la energía por familia de género cuando haya suficientes canciones de ella.

**Criterio de éxito:** en una carpeta de reggaeton la energía distingue las suaves de las fuertes, y una canción con tempo variable no reemplaza el grid de VirtualDJ.

## Instalación liviana: pruebas pendientes en máquina real

**Hoy:** el backend (`core/componentes.py`), el instalador y la interfaz de componentes opcionales (`ui/static/index.html`) están hechos (ver [TECHNICAL.md](TECHNICAL.md), «Componentes opcionales», y [DESPLIEGUE.md](DESPLIEGUE.md)). La base arranca sin librosa ni torch, el análisis (`analisis`, ~290 MB) y el género (`genero`, ~1 GB, depende de `analisis`) se instalan desde la propia app, y las pruebas automáticas (incluido HTTP y validación de tokens CSS) pasan.

**Qué cambiar** (mediano). Probar en máquina real:
- Instalador: compilar con `crear-instalador.bat` (ahora que existe `requirements-analisis.txt`) y probar solo base, base+análisis, completa y actualización sobre una carpeta existente. Anotar en DESPLIEGUE.md los tiempos reales; los actuales son estimaciones.
- Medidas reales en el `.venv` del desarrollador: torch 514 MB, librosa+scipy+llvmlite+numba+sklearn ~290 MB, transformers 102 MB, onnxruntime ~71 MB, modelo `maest.onnx` 332 MB, `imageio_ffmpeg` 100 MB (se quitó de la base: es solo un respaldo de ffmpeg).
- `uv pip install --index-url …` con los índices de torch (CUDA, XPU, CPU) no se probó; si uv resuelve distinto de pip, volver a `python -m pip` en `core/componentes.py`.
- Instalar `genero` desde la app (incluye descargar el modelo y exportar `maest.onnx` en AMD) no se corrió de verdad.
- Si `genero` falló en una instalación previa y no dejó `torch`, `onnxruntime` ni `maest.onnx`, una actualización no lo reintenta: se instala desde la app.
- Otros caminos que analizan (reintentar YouTube, VPN, Faltantes) pasan por `pipeline.run` y se degradan con una nota, sin devolver `falta` a la interfaz.

**Criterio de éxito:** en un PC nuevo, instalar con solo la base toma poco tiempo, abre Sharing y la Biblioteca con la música ya traída; al prender «analizar al descargar» la app avisa qué falta, lo instala y sigue.
