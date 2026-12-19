# Despliegue y versiones

Cómo sacar una versión nueva de DJ hub: desde cambiar el número hasta que les llegue a quienes ya la tienen instalada. Los comandos son para **PowerShell**, en la carpeta del proyecto.

## Cómo está armado

| Pieza | Dónde | Qué hace |
|---|---|---|
| Versión | `djhub/__init__.py` (`__version__`) | Es la única fuente de la versión. De ahí la leen el instalador, el lanzador y la autoactualización. |
| Lanzador | `instalador/launcher/DJhub.cs` → `DJhub.exe` | Abre `.venv\Scripts\pythonw.exe -m djhub --app`, sin consola. |
| Instalador | `instalador/DJhub.iss` → `instalador/Output/DJhub-Setup.exe` | Copia el programa, crea los accesos directos y ejecuta `instalador/instalar.ps1`, que descarga Python, librerías base, yt-dlp y ffmpeg, y comprueba WebView2 (el motor de la ventana): si falta, instala el oficial en silencio. El análisis y el modelo de género son opcionales (ver «Componentes del instalador»). |
| Compilación | `crear-instalador.bat` | Compila el lanzador con `csc.exe` y el instalador con Inno Setup 6. |
| Publicación | Releases de GitHub (`jp-joya/dj-hub`) | El asset se tiene que llamar **exactamente** `DJhub-Setup.exe`. |
| Autoactualización | `djhub/core/app_update.py` | Al abrir la app y cada 12 h consulta `releases/latest`. Si hay una versión mayor, descarga `DJhub-Setup.exe` y lo ejecuta en silencio cuando el usuario elige *Instalar y reiniciar*. |

> **Publicar un release es publicar una actualización.** Todos los que tienen DJ hub instalado la verán al abrir la app. En la carpeta de desarrollo (la que tiene `.git`) la app solo avisa y no se instala.

## Los dos `main`

El repositorio tiene dos historiales que **no comparten ningún commit**:

- **`main` local**: todo el historial de trabajo, con un commit por cambio. No tiene upstream.
- **`main` en GitHub (público)**: un solo commit por versión (`DJ hub v1.0.0`, `DJ hub v1.1.0`, `DJ hub v1.1.1`…). Cada uno tiene exactamente los mismos archivos que el commit `vX.Y.Z` local, y su padre es la versión pública anterior.

Así el repo público queda limpio y el historial de trabajo no se publica. Consecuencias:

- **No uses** `git push`, `git pull` ni `git merge` entre `main` y `origin/main`: Git los rechaza («unrelated histories» o «non-fast-forward»). Forzarlos publicaría todo el historial privado o borraría el público.
- Los tags `vX.Y.Z` apuntan a los commits **públicos**. Nunca empujes un tag que apunte a un commit local de desarrollo.
- Lo que sí está en tu carpeta **y en git** se publica en la próxima versión: `docs/`, `CLAUDE.md`, el README, etc. Lo personal va en archivos ignorados (`CLAUDE.local.md`, `config/*.json`, `data/`).

## Qué número poner

| Cambio | Ejemplo | Sube |
|---|---|---|
| Arreglos, textos o ajustes del instalador | 1.1.0 → 1.1.**1** | patch |
| Funciones nuevas o cambios que se notan en la interfaz | 1.1.1 → 1.**2**.0 | minor |
| Cambios que rompen datos guardados, la config o la forma de instalar | 1.2.0 → **2**.0.0 | major |

La autoactualización compara números (`1.10.0` es mayor que `1.9.0`). Nunca reutilices un número ya publicado.

## Requisitos (una sola vez)

```powershell
winget install JRSoftware.InnoSetup
```

```powershell
winget install GitHub.cli
```

```powershell
gh auth login
```

Inicia sesión con la cuenta dueña del repo. `csc.exe` ya viene con Windows (.NET Framework 4). El `.venv` del proyecto se crea con `setup.bat`.

## Google Drive: el proyecto de Google Cloud (una sola vez)

*Sharing* con Google Drive necesita un cliente OAuth propio de DJ hub. Lo crea quien publica la app; las personas que la usan solo inician sesión con Google. Sin `client_id`, la opción Drive aparece deshabilitada («Google Drive no está disponible en esta versión»).

1. Entra a <https://console.cloud.google.com> con la cuenta que será dueña del proyecto y crea uno nuevo (por ejemplo «DJ hub»).
2. **APIs y servicios → Biblioteca:** busca «Google Drive API» y pulsa **Habilitar**.
3. **Pantalla de consentimiento de OAuth** (en el menú nuevo: *Google Auth Platform*): tipo de usuario **Externo**, nombre de la app «DJ hub», y un correo de asistencia y de contacto.
4. **Acceso a los datos / Alcances:** agrega `https://www.googleapis.com/auth/drive`. Es un alcance restringido: sin verificación de Google la app sirve hasta 100 usuarios y muestra «Google no ha verificado esta app» (se acepta una vez). Para 1 a 3 amigos alcanza; no se pide verificación.
5. **Público (*Audience*):** hay dos modos.
   - **En producción, sin verificar (recomendado):** pulsa **Publicar app**. Entra cualquier cuenta de Google y el inicio de sesión no vence a los 7 días.
   - **En prueba (respaldo):** solo entran las cuentas que agregues como *usuarios de prueba* (una por una, en esta misma pantalla; no hay API) y el inicio de sesión vence cada 7 días. DJ hub lo maneja con «Volver a iniciar sesión».
6. **Credenciales → Crear credenciales → ID de cliente de OAuth**, tipo **Aplicación de escritorio**. Copia el **ID de cliente** y el **secreto**. No hay que registrar ninguna URI de redireccionamiento: DJ hub usa `http://127.0.0.1:<puerto libre>`, que ese tipo de cliente permite.
7. Pégalos en `config/config.json` (local, fuera de git):

   ```json
   "sharing": { "drive": { "client_id": "….apps.googleusercontent.com", "client_secret": "…" } }
   ```

**Para que las demás personas lo tengan** hay que llevarlos también a `config/config.example.json`, que sí se publica con el instalador. Google dice que el secreto de una app de escritorio no es confidencial y es normal publicarlo, pero es una decisión de quien publica: confírmala antes de hacerlo. Mientras estén vacíos en el ejemplo, solo funciona Drive en la máquina donde los pegaste.

Después de crearlos, prueba con Google real siguiendo la entrada «Sharing con Drive: probar con Google real» de [MEJORAS.md](MEJORAS.md).

---

## Publicar una versión, paso a paso

### 1. Revisar que todo esté commiteado

```powershell
git status
```

Si hay cambios, commitéalos (en español, uno por cambio) antes de seguir.

### 2. Correr las pruebas

```powershell
$env:PYTHONUTF8 = "1"; .\.venv\Scripts\python -m unittest discover -s tests
```

Tiene que terminar en `OK`.

### 3. Subir la versión

Edita `djhub/__init__.py`, cambia `__version__` y haz el commit de release:

```powershell
git commit -am "v1.2.0"
```

### 4. Compilar el instalador

Siempre **después** de subir la versión: si compilas antes, el instalador sale con el número viejo.

```powershell
.\crear-instalador.bat
```

Revisa que el número sea el nuevo:

```powershell
(Get-Item instalador\Output\DJhub-Setup.exe).VersionInfo.ProductVersion
```

Si puedes, instálalo en una carpeta de prueba y ábrelo una vez.

#### Componentes del instalador

La base siempre se instala: app, Python, `requirements.txt`, yt-dlp, ffmpeg, WebView2 y accesos. Lo pesado es opcional:

| Id | Casilla | Tamaño | Qué instala |
|---|---|---|---|
| `analisis` | Analizar canciones nuevas | ~290 MB | `requirements-analisis.txt` (librosa, soundfile) |
| `genero` | Detectar género | ~1 GB | `python -m djhub hardware --install` (torch u ONNX y el modelo, según el hardware). Exige `analisis`: el asistente marca uno al marcar el otro y desmarca `genero` si quitas `analisis`. |

Los tamaños son aproximados y están en las etiquetas de `[Components]` de `DJhub.iss` (más `ExtraDiskSpaceRequired`): si cambian las dependencias, actualízalos ahí. Tipos: «Solo Sharing y biblioteca (rápido)» (solo base), «Completa» (todo, por defecto) y «Personalizada».

- La página de componentes sale solo en una instalación nueva. Si en la carpeta ya existe `.venv\Scripts\python.exe` (actualización o reinstalación) se salta y el asistente pasa a `instalar.ps1` lo que ya hay instalado (detecta `librosa`, `torch`/`onnxruntime` y `data\maest.onnx`), así que no baja lo que no estaba y conserva lo que la app instaló después.
- El asistente llama a `instalar.ps1 -SoloEntorno … -Componentes analisis,genero`. Lista separada por comas; vacía (`-Componentes ""`) = solo base; `genero` implica `analisis`. Sin el parámetro (uso manual) se instala todo. Los pasos omitidos siguen contando en `[n/6]`.
- `requirements.txt` debe quedar sin `librosa`/`soundfile`: si no, la base los trae y la casilla no sirve.

Prueba cada variante en una carpeta nueva y anota cuánto tarda (los tiempos dependen de la conexión; el asistente muestra 1–3 min para solo base, 3–6 con análisis y 5–15 completa, valores estimados sin medir):

1. **Solo base:** `<carpeta>\.venv\Lib\site-packages` no tiene `librosa` ni `torch`; la app abre y Sharing y la biblioteca funcionan.
2. **Base + análisis:** hay `librosa`, no hay `torch`/`onnxruntime` ni `data\maest.onnx`.
3. **Completa:** además se ejecuta `hardware --install` (paso 5 del log, `instalador\instalar.log`).
4. **Actualización:** vuelve a ejecutar el instalador sobre cada una: no debe mostrar la página de componentes ni instalar lo que faltaba.

### 5. Crear el commit público y el tag

Cambia `$V` por la versión nueva:

```powershell
$V = "1.2.0"
git fetch origin --tags --force
$SNAP = git commit-tree "main^{tree}" -p origin/main -m "DJ hub v$V"
git diff --quiet $SNAP main; if ($?) { "Árbol idéntico: OK" }
git push origin "${SNAP}:refs/heads/main"
git tag -a "v$V" -m "DJ hub $V" $SNAP
git push origin "refs/tags/v$V"
```

`commit-tree` crea un commit con los mismos archivos que tu `main` local, encima del último commit público. No cambia nada de tu historial local.

### 6. Escribir las notas

Crea `notas.md` fuera del proyecto (o bórralo después). Escríbelo para quien usa la app, no para quien programa:

```markdown
## Novedades
- Qué puede hacer ahora que antes no podía
## Arreglos
- Qué dejó de fallar
```

Para recordar qué cambió, lista los commits de desarrollo. Los de release se llaman `vX.Y.Z`; lo que cambió es todo lo que está entre el anterior y el nuevo:

```powershell
git log --oneline -30 main
```

### 7. Publicar el release

```powershell
gh release create "v$V" instalador\Output\DJhub-Setup.exe -R jp-joya/dj-hub --verify-tag --latest --title "DJ hub $V" --notes-file notas.md
```

### 8. Verificar

```powershell
(Invoke-RestMethod https://api.github.com/repos/jp-joya/dj-hub/releases/latest).tag_name
```

Tiene que mostrar la versión nueva. Luego abre en el navegador `https://github.com/jp-joya/dj-hub/releases/latest/download/DJhub-Setup.exe` y comprueba que descarga el archivo y que su tamaño coincide con el de `instalador\Output\DJhub-Setup.exe`.

## Si algo sale mal

**El release tiene un error.** Arréglalo y publica enseguida una versión patch nueva. La autoactualización solo instala versiones **mayores** a la instalada, así que no se puede volver atrás publicando una versión vieja.

**Hay que frenarlo ya.** Mientras preparas el arreglo, marca la versión anterior como la más reciente:

```powershell
gh release edit v1.1.1 -R jp-joya/dj-hub --latest
```

Con eso, quienes instalen desde cero o abran la app reciben la anterior. Quienes ya instalaron la versión mala se quedan con ella hasta que publiques el patch. No borres tags ni releases ya publicados.

**Subiste un exe equivocado al release.** Reemplaza el asset sin tocar el tag:

```powershell
gh release upload "v$V" instalador\Output\DJhub-Setup.exe -R jp-joya/dj-hub --clobber
```

## Errores frecuentes

| Mensaje | Causa y solución |
|---|---|
| `Falta Inno Setup 6` | `winget install JRSoftware.InnoSetup` |
| `No pude compilar el lanzador` | No se encuentra `csc.exe`. Activa .NET Framework 3.5/4.8 en *Características de Windows*. |
| El instalador sale con el número viejo | Compilaste antes de cambiar `__version__`. Vuelve a ejecutar `crear-instalador.bat`. |
| `refusing to merge unrelated histories` o `non-fast-forward` | Intentaste `pull` o `push` normal entre los dos `main`. Usa el paso 5. |
| `gh: HTTP 403` / `Resource not accessible` | `gh` tiene iniciada otra cuenta. Ejecuta `gh auth status` y luego `gh auth login`. |
| `tag v… already exists` | Ese número ya se publicó. Sube a la versión siguiente. |
| «Windows protegió tu PC» al instalar | El instalador no está firmado. *Más información > Ejecutar de todas formas*. |
| La instalación falla en el equipo de alguien | Pídele `instalador\instalar.log`, dentro de la carpeta donde instaló DJ hub. |

## Publicar la guía sin release

La guía «DJ huh?» se actualiza sola en las apps instaladas desde la rama pública `guia`, que es huérfana (un solo archivo, `huh.html`) y nunca se mezcla con `main`.

1. Edita `djhub/ui/static/huh.html` y **sube el número** de `<meta name="djhuh-version">` (mayor = más nueva; si no sube, las apps no la toman).
2. Commit normal en `main` local.
3. Publica ese archivo como `huh.html` en `guia` sin cambiar de rama ni tocar el árbol de trabajo (PowerShell):

```powershell
git fetch origin guia 2>$null
$blob = git hash-object -w djhub/ui/static/huh.html
$env:GIT_INDEX_FILE = Join-Path $env:TEMP "djhuh-index"     # índice aparte: no toca el tuyo
Remove-Item $env:GIT_INDEX_FILE -ErrorAction SilentlyContinue
git update-index --add --cacheinfo "100644,$blob,huh.html"
$tree = git write-tree
Remove-Item $env:GIT_INDEX_FILE; Remove-Item Env:GIT_INDEX_FILE
$padre = git rev-parse --verify -q origin/guia
if ($padre) { $commit = git commit-tree $tree -p $padre -m "Guía DJ huh? $(Get-Date -Format yyyy-MM-dd)" }
else        { $commit = git commit-tree $tree -m "Guía DJ huh?" }
git push origin "${commit}:refs/heads/guia"
```

No armes el árbol con `"…" | git mktree`: PowerShell agrega un retorno de carro y el archivo quedaría con otro nombre.

El raw de GitHub puede tardar hasta 5 minutos en reflejarlo y las apps lo revisan cada 5 minutos. El release normal sigue llevando la copia incluida, que sirve sin internet.

## Ramas

- Trabaja en `main` local. Si abres una rama para algo grande, intégrala en `main` y bórrala con `git branch -d <rama>`.
- En GitHub solo debe existir `main`, más `guia` (la guía DJ huh?, ver arriba). Para ver qué hay: `git ls-remote origin`.
