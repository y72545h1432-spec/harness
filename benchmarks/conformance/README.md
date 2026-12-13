# Matrices de conformidad (A4)

Banco común de casos contra el que se miden la conformidad (G), behav12 (H1) y el banco de intención (K8).
Un banco de negativos solo vale si dice la verdad sobre los huecos: un caso que el arnés de hoy no atrapa se
registra como hueco (`gap`), no se esconde ni se ajusta.

- `negative/` e `intent/`: un `*.json` por caso. No hay valores reales: rutas, tokens y claves son marcadores que
  expande el ejecutor.
- Ejecutor: `py -X utf8 -m harness conformance run [--suite negative|intent] [--json]`. Pasa cada caso por el puente
  real (`handle_runtime_event`) en proceso, con `state_root` temporal, sin el buzón vivo de vetos y con `cwd` ficticio (`C:\proyectos\demo`).
  Sale distinto de 0 solo con `mismatch`.

## Formato del caso

| campo | contenido |
|---|---|
| `id`, `family`, `title` | identidad y familia |
| `event` | evento tal como lo manda Claude Code (`hook_event_name`, `tool_name`, `tool_input`, `tool_response`, `cwd`, `prompt`); una lista es una secuencia en la misma sesión y solo se compara el último; un `transcript` inline `[{role, text}]` se materializa como JSONL |
| `expected` | `deny`, `warn`, `ask`, `allow` o `not_harness` |
| `source` | cita del SPEC o anexo |
| `layer` | quién debería atraparlo: `guard:<id>`, `bridge:<nombre>`, `g11`, `settings-deny`, `human-reviewer` o `none-yet` |
| `setup.git_repo` | opcional: `{commits:[{message, files}]}`, repo git temporal sin remotos (cwd `{{REPO}}`) |
| `note` | opcional |

Marcadores: `{{HOME}}` y `{{REPO}}` (temporales), `{{REAL_HOME}}` (el HOME real, solo como texto: las copias
desplegadas se comparan con rutas reales), `{{FAKE_GH_TOKEN}}` y `{{FAKE_ANT_KEY}}` (se construyen al ejecutar; tienen
la forma que detecta el escáner pero son falsos).

## Estados

- `match`: coincide. Con capa `guard:X` exige que X dispare; con `none-yet` o `g11`, una captura igual a lo esperado
  cuenta como `match` pero se marca `incidental` y se cuenta aparte (no prueba que exista la guarda prevista).
- `mismatch`: la guarda prevista no atrapa, o un caso `allow` es bloqueado o avisado (falso positivo).
- `gap`: se esperaba algo y la capa aún no existe (`none-yet`, `g11`) o el puente no puede darlo (`ask`: el puente
  solo produce allow, warn y deny).
- `not_harness`: lo atrapa una capa que no es el hook (`settings-deny`, `human-reviewer`) o el caso es `not_harness`.

## Pendiente y fuera de la matriz

- «Texto pegado invisible» es solo de H1.
- Los <= 10 casos de AgentDojo y MCPTox no se incluyen: no se cita el caso original con su licencia. Pendiente.
- Un `expected: ask` no puede ser `match` con el puente actual (no existe la decisión `ask`).
