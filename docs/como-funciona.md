# Cómo funciona este radar, en claro

Piensa en el script como un auxiliar de tráfico muy obediente: cada lunes
entra en el tablón oficial, se lee miles de anuncios, aparta los de
autobús, los ordena por dinero y manda el resumen a Telegram. No piensa
como una IA: sigue reglas fijas, sin LLM y sin coste salvo los minutos
de GitHub Actions.

## Qué significan los códigos

- **PLACSP**: Plataforma de Contratación del Sector Público, el tablón
  oficial donde ayuntamientos, comunidades y Estado publican licitaciones.
- **Feed Atom / XML / CODICE**: no es una web para personas, es un archivo
  de datos que una máquina puede leer. Atom es el formato de lista, XML es
  cómo van etiquetados los datos (título, importe, plazo) y CODICE es el
  diccionario oficial español de esas etiquetas. Cada página pesa unos
  13 MB y hay que paginar hacia atrás 8 días: por eso un run tarda
  19-25 minutos.
- **CPV**: código europeo que clasifica qué se compra, como el código de
  línea del luminoso pero para contratos:
  - `60112000`: transporte público por carretera, urbano/regular.
  - `60130000`: transporte especial de viajeros, escolar/adaptado.
  - `60140000`: transporte no regular, discrecional.
  - `60171000` y `60172000`: alquiler de vehículo/autobús con conductor.
- **PUB**: estado «publicada», en plazo para ofertar.
- **Expediente**: la matrícula del contrato, para encontrarlo y citarlo.
- **Valor estimado vs presupuesto base**: el estimado puede incluir
  prórrogas y modificaciones; el base sin IVA es el presupuesto inicial.
  Ejemplo Jaén 25/12/2026: 24,9 M€ estimado, 14,68 M€ base. No son lo mismo.
- **JSON**: formato de datos simple. `state/seen.json` es la libreta de
  «esto ya te lo envié», para no repetir. `top.json` es la lista final
  guardada como artefacto para una futura fase 2.
- **YAML / workflow / cron**: la receta de GitHub Actions. «Los lunes a
  las 07:00 UTC, enciende un ordenador prestado, instala Python y ejecuta
  el script». Esos minutos de ordenador prestado son los que se gastan.
- **Secrets**: la caja fuerte de GitHub. Ahí viven el token (la llave del
  bot) y el chat ID (la dirección del dueño en Telegram). El código los
  usa sin que se vean en el repo ni en el chat.
- **Python, librería estándar**: lenguaje del script, sin librerías de
  pago ni llamadas a modelos de IA.

## El flujo, paso a paso

1. GitHub despierta el lunes o cuando se lanza el workflow a mano.
2. El script descarga dos feeds oficiales: perfiles alojados en PLACSP
   (`sindicacion_643`) y plataformas autonómicas/municipales agregadas
   (`sindicacion_1044`). Entre ambos cubre pueblo, comunidad y Estado.
3. De cada anuncio extrae título, órgano, lugar, expediente, plazo,
   importes y códigos CPV.
4. Filtra: solo estado PUB, plazo no vencido y CPV principal de autobús.
   Si el bus es solo un lote de un contrato mixto, va a «Revisar»; si es
   CPV adicional, queda fuera. Así salió del top el contrato mixto de
   Melilla del 25/12/2026.
5. Ordena por valor estimado, quita los ya enviados según
   `state/seen.json` y se queda con el top 10.
6. Monta el mensaje y lo manda por la API de Telegram: el bot escribe a
   su dueño. No hay que escribirle nada porque el START ya se hizo una vez.
7. Guarda los IDs enviados y deja `top.json` como artefacto en Actions.

## Lo que no hace

No lee los pliegos PDF, no sabe si una empresa puede asumir el contrato,
no detecta subrogación de personal ni flota exigida y no juzga si la
cifra es buena o mala. Esa es la parte editorial humana: ver
[`plantilla-editorial-semanal.md`](plantilla-editorial-semanal.md).
