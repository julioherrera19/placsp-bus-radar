# placsp-bus-radar 🚌

Radar semanal de licitaciones públicas de **transporte de viajeros / autobús**
en España (PLACSP) con aviso por Telegram. Fase 1: 100 % Python (librería
estándar) + GitHub Actions, **sin LLMs ni coste**.

## Qué hace

Cada lunes descarga los feeds Atom/CODICE oficiales de sindicación de la
Plataforma de Contratación del Sector Público, filtra por CPV de autobús,
ordena por importe estimado descendente y envía el top (10 por defecto) a
Telegram. Deduplica entre ejecuciones con `state/seen.json` (se commitea
solo), así que si se ejecuta dos veces el mismo lunes no repite.

### Fuentes (cobertura municipal + regional + estatal)

| Feed | Qué trae |
|---|---|
| `sindicacion_643` | Licitaciones de perfiles de contratante alojados en PLACSP (estatal, autonómico y municipal con perfil propio), sin contratos menores |
| `sindicacion_1044` | Plataformas agregadas: CCAA/municipios que publican en su plataforma y llegan a PLACSP por agregación, sin contratos menores |

URLs:
- https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_643/licitacionesPerfilesContratanteCompleto3.atom
- https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_1044/PlataformasAgregadasSinMenores.atom

Se pagina hacia atrás (`rel="next"`) hasta cubrir los últimos `DAYS_BACK`
días (8 por defecto, para no perder nada entre lunes y lunes).

### Filtro CPV (prefijos)

`60112000` transporte público por carretera · `60130000` transporte especial
de viajeros · `60140000` transporte no regular de viajeros ·
`60171000` alquiler de vehículos de pasajeros con conductor ·
`60172000` alquiler de autobuses/autocares con conductor (muy usados en
contratos municipales y escolares). Solo estado `PUB` (publicada/en plazo).

### Anti-ruido

El top principal exige **CPV de autobús como CPV principal** del proyecto.
Si el bus solo aparece como CPV adicional, se excluye. Si aparece en un
lote dentro de un contrato mixto, va a una sección separada «Revisar»
(máx. 3), porque el importe total no es solo autobús. Cada ficha muestra
categoría, valor estimado y, cuando difiere, presupuesto base sin IVA.
Tests: `python3 tests/test_filtro.py`.

Plantilla para convertir el top en contenido semanal contrastado:
[`docs/plantilla-editorial-semanal.md`](docs/plantilla-editorial-semanal.md).
Explicación en claro de formatos y códigos (Atom/XML/CODICE, CPV, JSON,
cron, Secrets): [`docs/como-funciona.md`](docs/como-funciona.md).

## Configurar Secrets (una sola vez)

En GitHub: repo → **Settings → Secrets and variables → Actions → New repository secret**

| Secret | Valor |
|---|---|
| `TELEGRAM_BOT_TOKEN` | Token del bot (te lo da @BotFather al crear el bot) |
| `TELEGRAM_CHAT_ID` | Tu chat_id (escribe al bot y mira `https://api.telegram.org/bot<TOKEN>/getUpdates`, o usa @userinfobot) |

Nunca pongas el token en el código ni en el chat.

## Ejecutar

- **Automático:** lunes 07:00 UTC = 08:00 Madrid en invierno / 09:00 en verano.
- **Manual:** pestaña **Actions → Licitaciones bus PLACSP → Run workflow**.
  - `top_n`: cuántas enviar (defecto 10).
  - `modo_prueba`: imprime el mensaje en el log sin enviar ni guardar estado.
  - `forzar_envio`: muestra el top actual aunque ya se hubiera enviado
    (ignora la deduplicación esa vez).

## En local

```bash
python3 scripts/filtrar_licitaciones.py --modo-prueba          # sin Telegram
python3 scripts/filtrar_licitaciones.py --modo-prueba --top-n 5 --days-back 14
TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... python3 scripts/filtrar_licitaciones.py
```

Variables opcionales: `TOP_N`, `DAYS_BACK`, `MAX_PAGES`, `CPV_PREFIXES`
(coma), `STATUSES` (defecto `PUB`), `STATE_FILE`.

## Cómo leer el mensaje

Importe estimado (sin IVA; si no consta, «importe no publicado») — título
enlazado a la ficha PLACSP, órgano de contratación, lugar de ejecución,
expediente, plazo de presentación y CPV. El top es **bruto por importe**:
una concesión grande puede ser de años y con flota; la lectura fina
(duración, vehículos, requisitos) es la Fase 2 opcional sobre `top.json`,
que cada ejecución deja como artefacto en Actions.

## Robustez

Parser por *localname* (tolera cambios de namespaces CODICE), entradas sin
importe/enlace no rompen, mensajes troceados a <4096 caracteres, y si un
feed falla se reporta URL + código HTTP en el log y en el propio mensaje.
