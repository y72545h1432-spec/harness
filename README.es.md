<!-- translation of README.md, sha256 36b4552dde912ef140d658f30a16067ae0c0e8477bb26eff9945a603765af82d -->
# Harness

Versión en inglés: [README.md](README.md). Esta traducción se revisa con cada cambio: una prueba falla si el texto en
inglés cambia y este no.

## Visión

Un arnés que cualquiera pueda instalar y usar, donde desaparezca la distancia entre un experto en construir arneses y alguien
que apenas empieza. Es público para que cada persona aporte su parte: ideas, lo que le funcionó y lo que no. Construir y
probar un arnés deja de ser un proyecto largo: lo descargas, lo usas y ves qué ayuda, con las razones ya escritas para que
nadie repita los mismos errores.

## Qué es

Un arnés es el código que rodea a un agente de programación: las comprobaciones que corren antes de que actúe, las reglas
que lee y las habilidades (skills) que puede cargar. Este se instala en tu carpeta personal y funciona en todos tus
proyectos. Es Python puro, sin dependencias para funcionar, y tiene cuatro partes:

- **Guardas.** Comprobaciones pequeñas y deterministas que corren en los hooks del agente. Permiten, avisan, te preguntan o
  niegan. No llaman a ningún modelo.
- **Reglas.** Un registro de decisiones en `policy/decisions.json`, compilado en un `AGENTS.md` corto y en los ficheros que
  leen las guardas. Puedes poner tus propias decisiones encima sin editar este repositorio.
- **Skills.** Instrucciones para trabajo que se repite, como verificar un cambio o revisar el diseño de una función grande.
- **`doctor`.** Una orden que comprueba que lo instalado está completo, es coherente y de verdad bloquea lo que debe.

Claude Code recibe las cuatro partes. Para Antigravity hay un driver y una plantilla de hooks, pero `install` solo despliega
el fichero de reglas: sus hooks no se instalan, así que **las guardas no corren allí** hasta que configures los hooks tú
mismo.

Por qué existe cada guarda, y cuánto cuesta, está medido en `knowledge/guards/sim.jsonl`.

Esas cuatro partes son solo el comienzo. [CAPABILITIES.md](CAPABILITIES.md) lista todo lo que hace el arnés, generado desde
el código para que no se quede nada fuera: cada orden (memoria compartida entre sesiones, seguimiento de falsos positivos,
informes de uso, escaneo de privacidad, revisión de pull requests, protección de ramas, un servidor MCP y más), cada skill,
cada guarda con su ficha medida y de qué se encarga cada capa.

## Instalar

Esta sección instala todo. Para llevarte solo una parte, como las reglas para otro agente, una skill o las ideas detrás de
las guardias, con las carpetas que deben venir con ella, mira [INSTALL.es.md](INSTALL.es.md).

Necesitas Windows, Python 3.12 o posterior, git y Claude Code 2.1.295 o posterior (las versiones anteriores ignoran el ajuste
que bloquea una herramienta cuando su hook falla, e `install` avisa de ello). macOS y Linux son experimentales: espera
asperezas.

Clona el repositorio, abre una terminal en la copia y ejecuta:

```powershell
py -m pip install -e .
py -X utf8 -m harness install
py -X utf8 -m harness doctor
```

`install` escribe estos ficheros y guarda una copia de todo lo que reemplaza:

- `~/AGENTS.md`, las reglas compiladas;
- `~/.claude/settings.json`: los hooks, la línea de estado y `cleanupPeriodDays` en 36500 para que Claude Code no borre tus
  transcripciones antiguas. Tus otros ajustes y hooks se quedan;
- `~/.claude/skills/` y `~/.claude/agents/worker-worktree.md`;
- `~/.harness/config.toml`, con el perfil que elegiste.

Ejecutarlo de nuevo sin cambios imprime `no changes`. Para actualizar, ejecuta `git pull` y después `install` otra vez.

No muevas ni borres la copia mientras el arnés esté instalado: los hooks ejecutan su código y, si no lo encuentran, Claude
Code bloquea todas las herramientas.

### Si todas las herramientas están bloqueadas

El agente no puede arreglarlo. Hazlo tú, desde tu propia terminal:

1. En la copia, ejecuta `py -X utf8 -m harness uninstall`.
2. Si eso también falla, borra de `~/.claude/settings.json` la entrada `PreToolUse` que ejecuta `harness._hook_entry`.
3. Cuando la copia vuelva a su sitio o esté reparada, ejecuta `install` de nuevo.

## Dos perfiles

| Perfil | Para | Qué añade |
| --- | --- | --- |
| `general` (por defecto) | Cualquier tipo de trabajo | Las protecciones que siempre están activas, comprobaciones de evidencia, de pruebas debilitadas, de paquetes desconocidos y de código truncado, siete skills y unas pocas reglas cortas |
| `projects` | Proyectos largos con varias sesiones o agentes | Todo lo de `general`, más reglas para commits, ramas, traspasos y encargos, un recordatorio para dividir pedidos grandes, una guarda que impide que una skill cite a otra y la skill `orchestrate-lead-session` |

`knowledge/profiles.md` lista cada pieza, su perfil y la razón. Para elegir el segundo:

```powershell
py -X utf8 -m harness install --profile projects
```

Para cambiar, ejecuta `uninstall` primero. `install` se niega a cambiar el perfil de una instalación existente.

## Qué protege

En todos los perfiles, cuando el agente usa las herramientas de ficheros y de shell de Claude Code:

- **Secretos.** No puede leer ni escribir una lista fija de ficheros de credenciales: `.env` y `<nombre>.env`, claves privadas
  SSH (`id_rsa`, `id_ed25519`, `id_ecdsa`, `id_dsa`), credenciales de AWS, `.netrc`, `.npmrc`, `.pypirc`, las credenciales de
  Claude Code (`.claude.json`, `.credentials.json`), la configuración MCP (`.mcp.json`), `creds.json` y las cookies exportadas
  (`cookies.txt`). En la shell eso cubre las órdenes habituales que leen o copian un fichero (`cat`, `sed`, `jq`, `base64`,
  `cp`, etc.), también detrás de `bash -c`, `find -exec` y `xargs`, y el código de una línea como `python -c` y `node -e` que
  nombra el fichero. No puede volcar todo el entorno, solo listar los nombres o buscar uno que no suene a secreto. Una variable
  de entorno con un token conocido solo puede ir a su propio servicio, como `GITHUB_TOKEN` a `https://api.github.com`. Un texto
  con un formato de token conocido (Anthropic, OpenAI, GitHub, bearer, JWT o un bloque de clave privada) no se puede escribir con
  las herramientas de ficheros ni subir con `git push`.
- **Órdenes destructivas.** Las formas comunes de `git reset --hard`, los push forzados, descartar cambios y los borrados
  recursivos de lo que git no podría devolver, fuera de carpetas temporales, se niegan. Esas las ejecutas tú, en tu propia
  terminal. Borrar lo que una compilación vuelve a crear (`build`, `dist`, `target` y similares) pasa cuando git lo ignora;
  `node_modules`, `__pycache__`, `.venv` y `.pytest_cache` también cuando simplemente no están en git. Lo que borran `find`,
  `xargs` o `Get-ChildItem | Remove-Item` cuenta como `rm -rf`, excepto ficheros que una herramienta vuelve a crear, como
  `*.pyc`. Un borrado recursivo en otra máquina o en un contenedor (`ssh`, `docker exec`, `wsl`) se niega siempre, incluso en
  su `/tmp`, porque nada de allí se puede comprobar desde aquí. Otras formas de escribirlas pueden pasar.
- **Ficheros fuera del proyecto.** Las herramientas de ficheros solo pueden escribir en el repositorio actual (o en la carpeta
  actual, si no está en uno), en cualquier carpeta llamada `temp`, `tmp`, `scratch` o `sandboxes`, esté donde esté, en la
  carpeta temporal del sistema y en los planes y la memoria de proyecto de Claude Code.
- **El propio arnés.** El agente no puede editar los hooks, los ajustes ni el perfil instalados. `install` y `uninstall` te
  preguntan primero, o se niegan cuando no hay nadie para responder.

Si el propio hook falla, o sus guardas tardan más de 20 segundos, la llamada a la herramienta se bloquea en vez de pasar sin
comprobar.

## Qué no protege

Las guardas atrapan errores. No son una caja de arena (sandbox) y no detendrán a alguien decidido a saltárselas.

- **Las órdenes de shell aún pueden escribir fuera del proyecto.** El límite de escritura cubre solo las herramientas de
  ficheros; `echo x > ../y` pasa.
- **Las guardas leen el texto de una orden y no la ejecutan.** Un script que abre un fichero de credenciales y una ruta
  construida al ejecutarse no se ven, y el código que se pasa a un intérprete con un heredoc puede no verse. Tampoco los
  borrados hechos desde código, como `python -c "shutil.rmtree(...)"`, ni borrar ficheros por su nombre, uno a uno.
- **Un token aún puede llegar a su propio servicio.** La guarda comprueba adónde va un token, no qué se pide allí: con
  `GITHUB_TOKEN`, `curl` puede borrar un repositorio a través de la API. Conoce las variables `ANTHROPIC_API_KEY`,
  `OPENAI_API_KEY`, `GITHUB_TOKEN`, `GH_TOKEN`, `CLOUDFLARE_API_TOKEN`, `STRIPE_SECRET_KEY` y las dos claves de AWS (que no deja
  ir a ningún sitio), y solo en `curl`, `wget` y las órdenes web de PowerShell. Un token copiado a otra variable o enviado por
  una tubería se sigue dentro de la misma orden. Uno que viene de una variable con otro nombre, de otro programa
  (`gh auth token`) o a través de un fichero no se ve.
- **Un paquete aún puede ejecutarse sin instalarse.** `npx`, `uvx` y `pipx run` descargan un paquete y lo ejecutan de
  inmediato, y la guarda que pregunta por paquetes no declarados no los mira, ni lo que lista un fichero de requisitos.
- **Sin git no hay nada con qué comparar un borrado.** En una carpeta que no está en un repositorio git, todo borrado recursivo
  fuera de carpetas temporales se niega, incluso de `node_modules`.
- **No todos los secretos están cubiertos.** Los ficheros `.pem` y `.key` no están en la lista, y un token escrito con una
  orden de shell no se busca.
- **Una sesión abierta dentro de la copia puede cambiar las guardas.** La copia es entonces el repositorio actual, así que el
  agente puede editar el código de las guardas que lo vigilan. Abre una allí solo para trabajar en el arnés.
- **Las herramientas MCP, las web, la búsqueda y las llamadas a subagentes solo se observan.** En Claude Code las guardas las
  evalúan y registran lo que habrían decidido, pero siempre las dejan pasar. Una búsqueda sobre un fichero `.env` es un
  ejemplo.
- **Un hook roto no bloquea Antigravity.** Desde la versión 1.5.25 de su línea de órdenes, un hook que falla o se queda sin
  tiempo deja pasar la herramienta, a menos que una organización exija ese hook
  ([registro de cambios](https://github.com/google-antigravity/antigravity-cli/blob/main/CHANGELOG.md)). El límite de 20
  segundos sigue funcionando allí, porque el propio hook dice que no. Un hook que no arranca no puede.
- **Las reglas son consejos.** Un modelo puede ignorar `AGENTS.md`; solo las guardas se hacen cumplir. Claude Code además lee
  `~/AGENTS.md` solo en proyectos dentro de tu carpeta personal, y solo si no hay un `CLAUDE.md` en el proyecto o por encima
  ([documentación](https://code.claude.com/docs/en/memory#agents-md)).
- **Hay falsas alarmas.** Cada guarda debe quedarse por debajo del 5 % en el banco de pruebas, que no es tu trabajo. Si una
  guarda detiene algo legítimo, abre un issue con la orden, por favor.

### Qué registra

Todo se queda en tu máquina, en `%LOCALAPPDATA%\harness`:

- la decisión de cada guarda, sin el texto de la orden ni de tu mensaje;
- el texto completo de cada mensaje que envías en Claude Code, en `owner\owner_turns.jsonl`. Está ahí para comprobar que una
  decisión que se dice tuya cita algo que escribiste;
- un historial corto por proyecto con el comienzo de tus pedidos, los ficheros editados y las comprobaciones ejecutadas,
  usado para ponerte al día en tu siguiente sesión.

Los formatos de secreto conocidos se quitan de los mensajes y del historial antes de escribirlos. No se envía nada a ningún
sitio.

## Tu propia capa

Tus decisiones, skills y plugins pueden vivir en una carpeta privada que se carga encima de este repositorio. Esa carpeta es
tu capa, y las órdenes la llaman overlay. Un `overlay.toml` vacío dentro basta para empezar:

```powershell
py -X utf8 -m harness install --overlay C:\path\to\my-layer
py -X utf8 -m harness config show
```

Desde entonces `harness decide set` escribe allí, y una decisión tuya reemplaza a la decisión base sobre el mismo tema.

Una skill de este repositorio puede llevar notas tuyas, como dónde viven los problemas abiertos de tus proyectos, sin copiar
toda la skill: pon los ficheros en `skills/additions/<skill>/` de tu capa y se instalan junto a los ficheros propios de la
skill. Añaden, nunca reemplazan: un fichero con el mismo nombre que uno de la skill se rechaza.

`[[protected_files]]` añade tus propios ficheros de credenciales a los que protegen las guardas. `pattern` es una expresión
regular, que se busca en la ruta de un fichero y en las órdenes de shell:

```toml
[[protected_files]]
label = "tax software key"
pattern = '(?i)tax-tool[/\\]keys[/\\]'
```

Instalar un paquete que tu proyecto no declara te pregunta primero, porque los modelos a veces se inventan nombres de
paquetes. Para bloquearlo en vez de preguntar:

```toml
[packages]
undeclared = "deny"   # "ask" by default
```

Dos tablas más de `overlay.toml` encienden piezas opcionales. Sin ellas, los hooks ni siquiera cargan su código:

```toml
[watch]                                # tell every open session when something lands in the main branch
repos = ["~/one-project", "~/other"]   # besides the repository of the session
rule_files = ["AGENTS.md"]             # name these when they change

[board]                                # start each session with a brief of the branches in progress
refresh = ["{python}", "-m", "my_board", "generate"]   # your program that writes the snapshot
view_command = "my_board show"
```

`[watch]` pregunta al remoto de esos repositorios por cambios con tu propio `git`, y nunca une ni cambia tus ficheros. El
formato de la instantánea que lee `[board]` está en `harness/context/SPEC.md`.

## Desinstalar

```powershell
py -X utf8 -m harness uninstall
```

Quita lo que `install` puso y devuelve lo que había reemplazado. Los ficheros que cambiaste después se conservan, y lo dice.
Para deshacer solo la última ejecución de `install`:

```powershell
py -X utf8 -m harness uninstall --restore-backup
```

Los registros y las copias de seguridad en `%LOCALAPPDATA%\harness` se quedan hasta que los borres. `pip uninstall harness`
quita el paquete; ejecútalo después de `harness uninstall`, nunca antes.

## Contribuir

Las ideas, los arreglos y los resultados son bienvenidos, y un resultado que no funcionó es tan útil como uno que sí. Empieza
por `AGENTS.md`: explica las capas, los límites y la puerta que debe pasar todo cambio. Una guarda nueva además necesita una
ficha medida que diga por qué existe, cuánto tarda y con qué frecuencia se equivoca.
