# Dashboard de Claude Code en el Kindle

Un Kindle con jailbreak que muestra tus terminales abiertas de Claude Code y te deja responderles: aprobar permisos, contestar preguntas y mandar algunos comandos. Mirarlo no gasta tokens.

[English](README.md) · [Seguridad (en inglés)](SECURITY.md)

![Un pedido de permiso, dos preguntas y una respuesta, contestados desde el Kindle](docs/img/demo.es.gif)

**Probalo sin un Kindle:** descargá [`docs/demo.html`](docs/demo.html) y abrilo en el navegador. Es una simulación que se puede tocar, dibujada por el código del proyecto con datos inventados.

| Panorama | Preguntas | Una terminal |
|---|---|---|
| ![Lista de terminales](docs/img/dashboard.es.png) | ![Una pregunta con pestañas](docs/img/question.es.png) | ![Detalle con respuestas rápidas](docs/img/terminal.es.png) |

Es un proyecto independiente, sin relación con Anthropic ni con Amazon.

## Qué hace

- **Panorama:** estado, modelo, contexto y subagentes vivos de cada terminal, tokens de hoy y límites de tu plan.
- **Dos órdenes** para la lista: por actividad (te esperan, trabajan, el resto) o según se abrieron las terminales.
- **Una terminal:** el último paso que dio, sus subagentes y el último mensaje completo, en páginas.
- **Permisos:** muestra la acción completa. Podés aprobarla por esa vez, rechazarla o dejarla para la terminal.
- **Planes:** se leen en páginas y se aprueban o rechazan desde la última. Las acciones siguientes igual piden permiso.
- **Preguntas:** varias a la vez, de una o de varias opciones.
- **Respuestas:** «Seguí», «Sí, dale», «No», o el próximo mensaje que sugiere el propio Claude.
- **Comandos:** interrumpir, compactar, renombrar, limpiar y salir. Los cuatro últimos piden confirmación.
- **Varias cuentas**, con un botón para cambiar. Los pedidos de cualquiera aparecen siempre.
- **Hora y batería** del Kindle, en lugar de su barra de estado.
- **Castellano e inglés**, según el idioma del Kindle o, si no lo informa, el que usás con Claude. También se puede fijar.

Un pedido que nadie contesta en 3 minutos se convierte en un cartel que se lee de lejos.

Siempre podés contestar en la terminal: vale la primera respuesta. Las corridas sin terminal (`claude -p`) nunca preguntan en el Kindle.

## Requisitos

**Mac**
- macOS con Claude Code (probado con la versión 2.1.358), Python 3.11 o posterior y `jq`.
- [Rex](#respuestas-y-comandos) como terminal, solo para las respuestas y los comandos.

**Kindle**
- Un jailbreak que permita abrir archivos `.sh` desde la biblioteca. Probado en un Paperwhite 3 con firmware 5.16.2.1.1. El diseño está fijado en 1072 × 1448 píxeles.
- Todavía sin confirmar en un Kindle real, solo en pruebas simuladas: planes, PIN, lectura de un mensaje completo, respuestas rápidas, cartel de los 3 minutos y salir con el botón de encendido.
- KOReader en `/mnt/us/koreader` (su LuaJIT lee la pantalla táctil) y `fbink` en `/mnt/us/libkh/bin`.
- La misma red que la Mac.

## Instalación

**1. Servidor.** Crea el entorno de Python, `config.json` con claves nuevas y el arranque automático:
```bash
./setup.sh
```

**2. Hooks.** Agrega sus propias entradas a `~/.claude/settings.json` y deja un respaldo en `backup/`:
```bash
python3 install_hooks.py
```
Para otra cuenta, repetilo con `--config-dir ~/.claude-work` y agregá esa carpeta a `accounts` en `config.json`. Con `--no-buttons`, los pedidos nunca se ofrecen en el Kindle.

**3. Kindle.** Enchufalo y corré:
```bash
./make_scriptlet.sh
cp -X Dashboard.sh /Volumes/Kindle/documents/
rm -f /Volumes/Kindle/documents/._Dashboard.sh
diskutil eject /Volumes/Kindle
```
`Dashboard.sh` lleva escrita la IP de la Mac. Reservala en el router, o repetí este paso cuando cambie.

**4.** Abrí **Dashboard** en la biblioteca del Kindle. Se sale con **Biblioteca** o con el botón de encendido.

Las terminales que ya estaban abiertas pueden decir «sin hooks». Si no se arregla con un mensaje, cerralas y reabrilas con `claude --resume`.

## Respuestas y comandos

Se escriben en la terminal con la línea de comandos de Rex. No se envía nada si hay texto a medio escribir o un diálogo abierto, y no hay botones mientras Claude espera una respuesta.

| Botón | Qué hace | Confirma | Gasta tokens |
|---|---|---|---|
| Respuestas y sugerencia | Escribe el texto del botón | No | Sí |
| Interrumpir | Aprieta Escape | No | No |
| Compactar | `/compact` | Sí | Sí |
| Renombrar | `/rename`, con un nombre que elige Claude | Sí | Pocos |
| Limpiar, Salir | `/clear`, `/exit`. Los dos se deshacen con `/resume` | Sí | No |

Al tocar los límites, abajo en el panorama, se abre `/usage` en una terminal libre, se leen los datos y se cierra. No gasta tokens.

## Opciones

`config.json`:

| Clave | Significado |
|---|---|
| `port` | Puerto del servidor |
| `token`, `key` | Claves de acceso. Ver [SECURITY.md](SECURITY.md) |
| `lang` | `"auto"` (el idioma del Kindle), `"en"` o `"es"` |
| `commands` | `false` quita las respuestas y los comandos |
| `replies` | Hasta tres textos propios, por ejemplo `["Seguí", "Corré los tests"]` |
| `pin` | Opcional, de 4 a 8 dígitos entre comillas. Se pide antes de contestar o mandar algo, y de nuevo después de 10 minutos sin hacerlo |
| `accounts` | Lista de `{"dir": "~/.claude", "name": "personal"}`. La primera es la predeterminada |

Después de un cambio, reiniciá el servidor. Si cambiaste `port`, `token` o `key`, repetí también el paso 3.
```bash
launchctl kickstart -k gui/$(id -u)/com.josefigueredo.kindle-dashboard
```

## Planes

El servidor reconoce el plan de cada cuenta y lo muestra al lado del nombre.

| Plan | Límites en pantalla |
|---|---|
| Pro, Max, Team | 5 horas y 7 días |
| Ultra (antes Max 20x) | 7 días. También 5 horas mientras Anthropic no haya verificado la cuenta |
| Enterprise | Lo que informe la cuenta. Los contratos por uso no tienen |

Lo que informa la cuenta siempre vale más que esta tabla. El límite semanal propio de Fable aparece cuando empezás a usarlo, con los datos del último `/usage`.

## Cómo funciona

```
Claude Code ── hooks, status line ──> SQLite ──> server.py ── imagen cifrada ───> Kindle
     ^                                               ^                              │
     ├── approve.py: permisos, preguntas ────────────┼─────── toques firmados ──────┘
     └── term.py: respuestas, comandos (Rex) ────────┘
```

La Mac dibuja cada pantalla y el Kindle solo muestra una imagen, así que anda rápido en equipos viejos. El Kindle espera con un pedido abierto y se actualiza solo cuando algo cambia.

| Archivo | Función |
|---|---|
| `hook.py` | Registra el estado de cada sesión. Nunca imprime ni frena a Claude |
| `approve.py` | Ofrece los pedidos en el Kindle y espera la respuesta |
| `status.py` | Guarda el modelo, el contexto y los límites que recibe la status line |
| `store.py`, `sessions.py` | Base de datos, y todo lo que se lee de ella y de los archivos de Claude Code |
| `board.py`, `screens.py`, `i18n.py` | Qué mostrar y qué hace cada toque, dibujo, textos |
| `term.py` | Escribe en un panel de Rex |
| `server.py`, `config.py` | HTTP y opciones |
| `Dashboard.sh.template` | El programa del Kindle |

Los permisos y las preguntas usan hooks documentados. Los nombres de las terminales, los datos de `/usage`, las respuestas y los comandos dependen de detalles no documentados de Claude Code y de Rex, así que una actualización puede romperlos.

## Problemas comunes

| Problema | Qué revisar |
|---|---|
| «Sin conexion con el servidor» | Que la Mac esté despierta, en la misma red y con la misma IP |
| No llegan los pedidos | Que el panel esté abierto en el Kindle. Si pasa 75 segundos sin consultar, los pedidos quedan en la terminal |
| No hay límites | Tocá la parte de abajo del panorama con una terminal de esa cuenta libre |
| La interfaz del Kindle no responde después de una falla | Esperá 10 segundos. Si sigue trabada, mantené apretado el botón de encendido para reiniciarlo |
| No hay respuestas ni comandos | Que la terminal corra en Rex y no esté esperando una respuesta |

El log está en `~/Library/Logs/kindle-dashboard.log`.

## Desarrollo

```bash
.venv/bin/python -m unittest discover -s tests
.venv/bin/python docs/make_demo.py --images
```
Las pruebas usan una base de datos temporal, un Kindle simulado y un Rex falso: no tocan tus sesiones. El segundo comando rehace la demo y las imágenes de esta página, y necesita Google Chrome y `ffmpeg`.

## Desinstalar

```bash
python3 install_hooks.py --remove
launchctl bootout gui/$(id -u)/com.josefigueredo.kindle-dashboard
rm ~/Library/LaunchAgents/com.josefigueredo.kindle-dashboard.plist
```
Repetí la primera línea con `--config-dir` por cada cuenta extra. Cerrá las terminales abiertas antes de borrar esta carpeta, porque siguen llamando a los hooks. Después borrá `Dashboard.sh` del Kindle.

## Licencia

[MIT](LICENSE)
