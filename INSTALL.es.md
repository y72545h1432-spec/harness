<!-- translation of INSTALL.md, sha256 5812e366359b226ba005b849a9fe73c42d3fbdd0cbbc7968b4a12a06418b33ed -->
# Instala el arnés completo, o solo la parte que necesitas

Generado desde [`parts.json`](parts.json): no lo edites a mano; cambia ese archivo y ejecuta
`python -X utf8 -m harness knowledge install-guide`.

Casi todos vienen por una sola cosa: las reglas, una skill, las ideas detrás de una guardia. Cada parte de abajo dice para
qué sirve, qué carpetas necesita, qué carpetas vienen con ella y por qué, qué requiere, los pasos y cómo comprobarlos. Las
carpetas que vienen con una parte son las que evitan que una descarga parcial pierda las razones y la evidencia que hay
detrás.

## ¿Qué parte necesitas?

| Parte | Para |
| --- | --- |
| [Todo, en Claude Code](#whole) | Usas Claude Code y quieres las guardias, las reglas, las skills y `doctor` funcionando juntos en todos tus proyectos. |
| [Solo las reglas, para cualquier agente](#rules) | Tu agente no es Claude Code, o quieres las reglas cortas sin las guardias. |
| [Skills, una o todas](#skills) | Quieres que el agente siga un método probado para el trabajo que se repite: verificar un cambio, revisar la seguridad, diseñar una función grande y más. |
| [Una sesión principal que delega](#orchestration) | Trabajas desde una sesión principal y quieres pasar la planificación, la construcción y la revisión a subagentes y a worktrees en paralelo sin llenar su contexto. |
| [Guardias para tu propio arnés](#guard-ideas) | Construyes tu propio arnés y quieres saber qué guardias vale la pena tener, qué detiene cada una, qué deja pasar a propósito, cuánto cuesta y con qué casos probar las tuyas. |
| [Lecciones y mediciones](#knowledge) | Quieres lo que se aprendió y se midió, sin instalar nada: cuándo un resultado en verde no prueba nada, los límites de Windows y git, y cómo se midió el arnés. |
| [Cambiar el arnés y enviar un pull request](#contribute) | Quieres arreglar algo, añadir una guardia, una skill o una lección, y enviarlo. |

En toda descarga parcial vienen también los archivos de la raíz del repositorio: esta guía, `parts.json`,
`CAPABILITIES.md` con todo lo que hace el arnés, el README y la licencia. También viene cada archivo que está directamente
dentro de una carpeta en el camino hacia las que pediste. Para llevarte otra parte después, ejecuta
`git sparse-checkout add` con sus carpetas; para tenerlo todo, ejecuta `git sparse-checkout disable`. Cambia
`<repository-url>` por la dirección de este repositorio.

<a id="whole"></a>

## Todo, en Claude Code

Usas Claude Code y quieres las guardias, las reglas, las skills y `doctor` funcionando juntos en todos tus proyectos.

Clona el repositorio completo:

```powershell
git clone <repository-url> harness
cd harness
```

Requiere: Windows (macOS y Linux son experimentales); Python 3.12 o posterior; git; Claude Code 2.1.295 o posterior.

En la copia, instala el paquete, los hooks, las reglas y las skills, y luego compruébalos:

```powershell
py -m pip install -e .
py -X utf8 -m harness install
py -X utf8 -m harness doctor
```

Para proyectos largos con varias sesiones o agentes, elige en su lugar el segundo perfil. Añade las reglas de equipo y el
kit de orquestación:

```powershell
py -X utf8 -m harness install --profile projects
```

Comprobación: `doctor` termina con 0 failed.

- No muevas ni borres la copia mientras el arnés esté instalado: los hooks ejecutan su código. README.es.md explica qué
  hacer si todas las herramientas quedan bloqueadas.
- En Antigravity, `install` solo despliega el archivo de reglas. La plantilla de hooks es `adapters/antigravity-hooks.json`,
  y las guardias no corren ahí hasta que configures esos hooks tú mismo.

<a id="rules"></a>

## Solo las reglas, para cualquier agente

Tu agente no es Claude Code, o quieres las reglas cortas sin las guardias. Las reglas son texto plano que cualquier agente
puede leer.

Descarga solo estas carpetas:

```powershell
git clone --filter=blob:none --sparse <repository-url> harness
cd harness
git sparse-checkout set harness policy knowledge/lessons
```

Qué viene con ella, y por qué:

- `knowledge/lessons`: los errores medidos que hay detrás de varias reglas; `knowledge/profiles.md`, que viene con ella, da
  la razón de cada regla.

Requiere: Python 3.12 o posterior; git.

En la carpeta, compila las reglas. No se instala nada: el paquete corre desde la carpeta, y la última línea muestra dónde se
escribió el archivo.

```powershell
py -X utf8 -m harness policy compile
```

Copia el archivo compilado a donde tu agente lee sus instrucciones. En tu carpeta personal se aplica a todos los proyectos:

```powershell
Copy-Item "$env:LOCALAPPDATA\harness\compiled\AGENTS.md" "$HOME\AGENTS.md"
```

Comprobación: `py -X utf8 -m harness policy verify` termina con PASS.

- Sin las guardias, nada obliga a cumplir estas reglas: el agente las lee y aun así puede no seguirlas.
- Si el arnés completo ya está instalado en esta máquina, ya tienes las reglas, y compilar aquí reemplazaría la copia
  instalada.

<a id="skills"></a>

## Skills, una o todas

Quieres que el agente siga un método probado para el trabajo que se repite: verificar un cambio, revisar la seguridad,
diseñar una función grande y más. CAPABILITIES.md describe cada skill.

Descarga solo estas carpetas:

```powershell
git clone --filter=blob:none --sparse <repository-url> harness
cd harness
git sparse-checkout set skills knowledge/lessons
```

Qué viene con ella, y por qué:

- `knowledge/lessons`: los errores que varias skills están escritas para evitar, cada uno con su evidencia.

Requiere: Claude Code, o cualquier agente que lea una carpeta de skill con un SKILL.md; Python 3.12 o posterior solo para
los scripts de optimize-system y recombine-parts, que usan la biblioteca estándar.

Copia todas las skills en la carpeta de skills de Claude Code:

```powershell
New-Item -ItemType Directory -Force "$HOME\.claude\skills" | Out-Null
Get-ChildItem skills -Directory | Copy-Item -Destination "$HOME\.claude\skills" -Recurse -Force
```

O copia solo la que quieres:

```powershell
Copy-Item skills\verify-change "$HOME\.claude\skills" -Recurse -Force
```

Comprobación: `~/.claude/skills/<nombre>/SKILL.md` existe para cada skill que copiaste. Claude Code la toma en la siguiente
sesión.

- El `trigger-set.md` de cada skill dice cuándo debe cargarse y cuándo no.
- `orchestrate-lead-session` funciona mejor con su kit: mira la parte de orquestación.
- `harness uninstall` no quita las skills que copiaste a mano.

<a id="orchestration"></a>

## Una sesión principal que delega

Trabajas desde una sesión principal y quieres pasar la planificación, la construcción y la revisión a subagentes y a
worktrees en paralelo sin llenar su contexto.

Descarga solo estas carpetas:

```powershell
git clone --filter=blob:none --sparse <repository-url> harness
cd harness
git sparse-checkout set skills/orchestrate-lead-session adapters/agents docs/guides docs/review
```

Qué viene con ella, y por qué:

- `docs/guides`: la versión larga de la skill: a dónde va cada pedido, cuántos subagentes según el tamaño, y los cinco
  pasos.
- `docs/review`: las instrucciones que el arnés da a un revisor aislado de un pull request, un ejemplo completo de cómo
  instruir a otro agente.

Requiere: Claude Code.

Copia la skill y la definición del trabajador en worktree:

```powershell
New-Item -ItemType Directory -Force "$HOME\.claude\skills", "$HOME\.claude\agents" | Out-Null
Copy-Item skills\orchestrate-lead-session "$HOME\.claude\skills" -Recurse -Force
Copy-Item adapters\agents\worker-worktree.md "$HOME\.claude\agents" -Force
```

Comprobación: existen `~/.claude/skills/orchestrate-lead-session/SKILL.md` y `~/.claude/agents/worker-worktree.md`.

- Con el arnés completo, este kit viene en el perfil `projects`, junto con las reglas de equipo en las que se apoya.

<a id="guard-ideas"></a>

## Guardias para tu propio arnés

Construyes tu propio arnés y quieres saber qué guardias vale la pena tener, qué detiene cada una, qué deja pasar a
propósito, cuánto cuesta y con qué casos probar las tuyas.

Descarga solo estas carpetas:

```powershell
git clone --filter=blob:none --sparse <repository-url> harness
cd harness
git sparse-checkout set knowledge/guards benchmarks harness/governance
```

Qué viene con ella, y por qué:

- `harness/governance`: el código de las guardias, para leerlo; solo corre junto con el resto del paquete.

Requiere: nada para leerlo; Python 3.12 o posterior y el repositorio completo solo para correr los casos contra estas
guardias.

Empieza en `knowledge/guards/README.md`. Cada guardia tiene una página con por qué existe, qué detiene, qué deja pasar a
propósito, su tiempo y sus falsos positivos. `knowledge/EVIDENCE.md`, que viene con ella, lo resume en una tabla.

Prueba tu propia guardia con los casos de `benchmarks/fp_bank`: `must_stop/` tiene acciones que una guardia debe negar,
preguntar o advertir, y `ambiguous/` tiene acciones parecidas pero legítimas que debe dejar pasar. Cada caso es un evento de
hook tal como lo manda Claude Code, con la respuesta esperada escrita antes de correrlo. `benchmarks/conformance` añade los
huecos conocidos, registrados como huecos.

Con el repositorio completo, corre los mismos casos contra estas guardias:

```powershell
py -X utf8 -m harness sim measure
py -X utf8 -m harness conformance run
```

- `sim measure` también escribe los tiempos que mide en las fichas de `knowledge/guards/sim.jsonl`; `conformance run` no
  escribe nada.

<a id="knowledge"></a>

## Lecciones y mediciones

Quieres lo que se aprendió y se midió, sin instalar nada: cuándo un resultado en verde no prueba nada, los límites de
Windows y git, y cómo se midió el arnés.

Descarga solo estas carpetas:

```powershell
git clone --filter=blob:none --sparse <repository-url> harness
cd harness
git sparse-checkout set knowledge
```

Requiere: nada.

Empieza en `knowledge/README.md`: cada archivo está a lo sumo a dos enlaces de ahí.

- `knowledge/OPEN_QUESTIONS.md` lista lo que sigue sin resolver. Se agradecen las réplicas, los contraejemplos y los
  resultados negativos.

<a id="contribute"></a>

## Cambiar el arnés y enviar un pull request

Quieres arreglar algo, añadir una guardia, una skill o una lección, y enviarlo.

Clona el repositorio completo:

```powershell
git clone <repository-url> harness
cd harness
```

Requiere: Python 3.12 o posterior; git; un fork del repositorio.

Usa la dirección de tu fork al clonar. Luego sigue CONTRIBUTING.md para preparar un estado desechable, y corre la
verificación completa antes de abrir el pull request:

```powershell
py -X utf8 -m harness dev gate
```

Comprobación: la verificación termina en verde.

## Para agentes

[`parts.json`](parts.json) es el mismo mapa en una forma que puedes leer sin interpretar esta página. Cuando descargues una
parte, toma también cada carpeta de su `brings`, y dile a la persona qué más existe: CAPABILITIES.md lo lista todo.
