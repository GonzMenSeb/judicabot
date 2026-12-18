# tutela2: proyecto de fallos de tutela de segunda instancia

Prototipo local que ayuda a un juzgado a preparar el borrador de una sentencia de tutela de segunda instancia (impugnación). Lee el expediente (PDF de primera y segunda instancia), redacta con un modelo de lenguaje los antecedentes, la síntesis de la sentencia impugnada, la impugnación y las consideraciones doctrinales, verifica las citas de jurisprudencia contra la Corte Constitucional, **se detiene para que el juez decida** y solo entonces redacta el caso concreto. Encabezado, fórmulas, competencia, transición y RESUELVE salen de plantillas y de la decisión humana, no del modelo.

Flujo (LangGraph, un hilo SQLite por expediente):

```
ingesta y clasificación → Documentos (revisión) → apertura → consideraciones → [decisión del juez] → caso concreto → fallo
```

Entrada: la carpeta `01PrimeraInstancia` (o la carpeta del caso que la contiene). Salida: el auto que asume conocimiento, el fallo de segunda instancia y los documentos de apoyo, en la estructura de carpetas del despacho. El detalle del flujo y de las decisiones de diseño está en `docs/superpowers/specs/2026-11-02-tutela2-primera-a-segunda-design.md`.

El diseño está en `docs/diseno-tutela-2a-instancia.md` y los contratos entre módulos en `docs/CONTRATO_IMPLEMENTACION.md`.

## Requisitos

- [uv](https://docs.astral.sh/uv/) y Python 3.12 (uv lo instala si falta).
- `poppler-utils` (`pdftotext`): extrae el texto mucho más rápido y en mejor orden. Si falta, se usa `pypdf` y la ingesta deja una alerta.
- OCR para páginas escaneadas: `tesseract-ocr` y `tesseract-ocr-spa` (Debian/Ubuntu: `sudo apt install tesseract-ocr tesseract-ocr-spa`) y el extra de Python `uv sync --extra ocr`. Si falta alguno (o `ocr` está desactivado en la configuración), esas páginas quedan sin texto, la ingesta deja una alerta y su contenido no llega al modelo.
- Para la interfaz: Node 24 y pnpm (`corepack enable`). Solo hace falta para compilarla; el servidor solo sirve los archivos ya generados. La imagen Docker la compila en su primera etapa.
- Red en la primera ejecución, incluso en modo `fake`: el dataset de sentencias de la Corte (datos.gov.co, unos 3,6 MB) y, con `verificar_relatoria` activo, las páginas de relatoría citadas (corteconstitucional.gov.co). El dataset lo descarga el navegador del usuario (datos.gov.co permite CORS) y lo sube al servidor al abrir la interfaz si la copia falta o tiene más de 30 días; si el navegador no lo logra, o se usa la línea de comandos, lo descarga el propio servidor. Las páginas de relatoría las descarga el servidor y, si la Corte lo bloquea (responde HTTP 403 a las IP de servidores fuera de Colombia), las pide a la extensión de judicabot instalada en un navegador en Colombia (ver *Extensión de consultas públicas*). Una página web no puede leerlas porque la Corte no envía cabeceras CORS; la extensión sí, con su permiso sobre el dominio de la relatoría. Si se enciende la consulta automática de vigencia de los abogados (apagada por defecto), el certificado de la tarjeta profesional se pide a vigenciaspublicas.ramajudicial.gov.co por medio de la misma extensión. Todo queda en `~/.cache/tutela2` (carpeta configurable con `cache_dir`, o con la variable `TUTELA2_CACHE_DIR`, que manda sobre `cache_dir`; la imagen Docker la fija en `/data/casos/.cache` para que el caché de OCR, relatoría y dataset sobreviva a los despliegues). El dataset se refresca a los 30 días; sin red se usa la copia local si existe.

## Cómo ejecutar la interfaz

La interfaz es una aplicación Preact (`frontend/`) que FastAPI sirve ya compilada desde `backend/tutela2/static/dist/` (carpeta generada que no se versiona).

```bash
cd frontend
pnpm install --frozen-lockfile
pnpm build
cd ../backend
uv sync
uv run tutela2-ui
```

Abra http://127.0.0.1:8000. Si falta compilar el frontend, `/` responde 503 con "Falta compilar el frontend (pnpm build)". Variables de entorno opcionales: `PORT` (por defecto 8000), `HOST` (por defecto `127.0.0.1`), `CASOS_DIR` (por defecto `casos/` en la raíz del repo) y `ALLOWED_HOSTS` (lista separada por comas, por defecto `127.0.0.1,localhost`; cualquier otro nombre recibe un 400). Eliminar un caso desde la interfaz no lo borra: lo mueve a `<CASOS_DIR>/.papelera/<id>@<sello>` (`<sello>` es la hora UTC, `AAAAMMDDTHHMMSSffffffZ`), donde queda 30 días antes de purgarse (al arrancar el servidor y después de cada eliminación). Mientras tanto se restaura a mano moviendo esa carpeta a `<CASOS_DIR>/<id>`, por ejemplo `mv casos/.papelera/mi-caso@20261117T150000000000Z casos/mi-caso`, siempre que no exista ya un caso con ese id. `JUDICABOT_PASSWORD` activa una pantalla de contraseña (sin usuario) y es obligatoria si `HOST` no es local; sin ella en localhost no hay autenticación. `/healthz` queda exento. La misma contraseña autoriza a la extensión de consultas públicas, que la cambia una vez por una ficha; cambiar la contraseña revoca la ficha. No hay variables nuevas para la extensión; `TUTELA2_CONSULTA_VIGENCIA` enciende la consulta automática de vigencia de los abogados, apagada por defecto (ver *Extensión de consultas públicas*). Las variables del modelo (`TUTELA2_PROVEEDOR_LLM`, `TUTELA2_MODELO`, `TUTELA2_EFFORT`, `TUTELA2_MODELOS_PERMITIDOS`) se describen en *Clave de la API de Anthropic*, y las de Gemini (`GEMINI_API_KEY`, `TUTELA2_GEMINI_MODELO`, `TUTELA2_GEMINI_RAZONAMIENTO`) en *Clave de la API de Gemini*.

Uso: **Inicio** → tarjeta "Fallo de tutela de segunda instancia" (**Casos de segunda instancia**: arrastrar `01PrimeraInstancia` o la carpeta del caso a la zona de soltar, o elegir la carpeta; la lista de casos se filtra y agrupa por estado) → por cada caso, cinco pasos: **Documentos** (roles, faltantes y datos del auto) → **Proceso** (la redacción en vivo, con lo que el sistema lee, escribe y verifica) → **Borrador** (apertura, consideraciones, citas con su verificación, el modelo que redactó cada borrador y la segunda lectura de Jev; permite corregir el texto y pedir correcciones a la IA) → **Decisión** (con la vista previa del RESUELVE, el encabezado calculado, la fecha del fallo —hoy, marcada como valor por defecto, mientras no se edite— y las advertencias no bloqueantes; las órdenes se pueden agregar con cualquier decisión sustitutiva, no solo al amparar) → **Fallo** (visor de las páginas, descargas y `.zip`). **Mi trabajo** (en Inicio, bajo las tarjetas de proceso, cuando hay casos) y la lista de **Casos** de la página del proceso son el mismo componente: una franja de estados (Por decidir, Faltan documentos, Con error, Por preparar, En redacción y Terminados, con el ancho de cada tramo según su número de casos), una búsqueda («Buscar casos») y filtros en pastillas que abren cada uno su control (Trabajado, con fechas predefinidas, rango y un histograma de actividad; Juzgado de 1ª inst.; Entidad accionada; Con alertas) y, al lado, el carril teñido **Propios de 2ª instancia** con los filtros que solo tienen sentido en segunda (Decisión 1ª inst., Impugnó, Sentido 2ª inst., Derecho, Por revisar —citas por revisar o Jev discrepa— y Con pruebas nuevas; en Inicio también aparece mientras todos los casos sean de segunda), con orden (Ordenar), agrupación (Agrupar) y vista en fichas o compacta. Cada opción cuenta los casos que quedarían con los demás filtros aplicados. Cada ficha muestra en chips los datos de segunda instancia (por ejemplo «1ª inst.: Negó el amparo», «Impugna: accionada», «Fallo: revoca y ampara», «2 citas por revisar») y resalta el que explica por qué el caso pasa un filtro aplicado; la vista compacta muestra solo el primero de los resaltados. Por defecto los **Terminados** están ocultos (un toque en su tramo de la franja los muestra). Junto a la franja, las baldosas de **Plazos** (Vencidos, Vencen hoy o en 1 día, Vencen en 2 a 5 días, con su número de casos) filtran con un toque; cada ficha lleva un chip con el término («Venció hace 2 días hábiles», «Vence hoy», «Faltan 3 días hábiles»; en rojo si venció o vence hoy y en ámbar si faltan hasta 5 días) cuyo título dice desde cuándo corre y cuándo vence, «Lo que me toca primero» pone arriba lo vencido y lo que vence hoy, y hay orden «Vence primero» y agrupación «Por plazo». El término para fallar de cada caso se confirma o edita en **Documentos** («Término para fallar», junto a la fecha de reparto: recibido el, número de días y si son hábiles o calendario); mientras no se guarde se propone la fecha de reparto con 20 días hábiles, y el servidor cuenta los días restantes con los festivos de Colombia, que también rayan el histograma de Trabajado junto con los fines de semana. Los filtros viven en la URL (por ejemplo `#/segunda?e=decidir,error&f=semana&pl=vencido&s.segunda.aquo=niega&o=vence`), así que Atrás desde un caso conserva la vista filtrada y se puede guardar como marcador; **Limpiar** se puede deshacer y, si nada coincide, la lista propone quitar el filtro que más casos devuelve. El engranaje de la barra superior abre **Configuración**, un panel sobre la página en la que se está (`#/configuracion/formato`, `#/configuracion/ia` y `#/configuracion/extension`; `#/formato` e `#/ia` redirigen ahí), con tres secciones que valen para todos los casos: **Formato de documentos** (datos del despacho que salen en el fallo, el auto, el oficio y los correos, y plantilla A o B), **Inteligencia artificial** (proveedor, modelo, claves y Jev) y **Extensión de consultas públicas** (la descarga de la extensión y los pasos para instalarla). Un punto ámbar en el engranaje avisa que falta la clave del proveedor activo (Anthropic o Gemini); en la navegación del panel, la sección de IA muestra el modelo de ese proveedor y el mismo punto. El panel se cierra con la X, Escape, un clic fuera o Atrás, y vuelve a la página de fondo.

Estados de un caso:

| Estado | Significado | En la interfaz |
|---|---|---|
| `sin_iniciar` | El caso aún no tiene ingesta; falta procesar los documentos | Por preparar |
| `revision` | Ingesta lista; en **Documentos** se revisan roles, alertas y datos del auto, y se descargan el acta y el auto generados | Por preparar |
| `incompleto` | Faltan piezas obligatorias; se genera `trabajo/requerimiento.docx` con la lista | Faltan documentos |
| `corriendo` | Hay una ejecución del grafo en curso (redacción hasta las consideraciones o, tras la decisión, el caso concreto) | En redacción |
| `esperando_decision` | Tras **Iniciar redacción**, el grafo redactó hasta las consideraciones y espera la decisión del juez | Por decidir |
| `terminado` | Con la decisión, se redactó el caso concreto y se generaron los documentos finales | Terminados |
| `error` | Falló un paso; `continuar` lo reanuda | Con error |

La última columna es el nombre que la lista de casos da a cada estado: los siete estados de la API se agrupan en seis (`sin_iniciar` y `revision` comparten «Por preparar»).

La pantalla **Documentos** muestra cada archivo con su rol (editable), la evidencia de la clasificación, la opinión de Jev con su confianza cuando la hay, las páginas sin texto y los documentos ajenos, para revisar o ruido, además de los faltantes y los campos del auto (fechas, accionante, accionada y el firmante con su cargo; sin ellos firman el juez y el cargo del despacho). Los cambios se guardan antes de iniciar; una vez iniciada la redacción ya no se pueden cambiar los roles.

**Documentos para revisar.** Un documento con CUI de encabezado de otro radicado es ajeno y se excluye del análisis, salvo que su texto nombre al accionante, a la accionada del acta de reparto o al juzgado de primera instancia: entonces queda «para revisar» (`docs_revisar`, chip «Para revisar» y casilla «Es de este caso: confirmar» en su fila). Sigue en el expediente que lee el modelo, precedido de la línea `AVISO_REVISAR` («[AVISO: el encabezado de este documento pertenece a otro radicado; verifique antes de afirmar hechos]»), y los correos de notificación no lo usan. Confirmarlo es reenviar su rol por la misma vía que fija roles y ajenos (la casilla, o `revisar --roles`): queda con `rol_origen` `usuario` y sale de `docs_revisar`. La API no bloquea **Iniciar redacción**; si quedan documentos sin confirmar, la interfaz abre el diálogo «Hay documentos para revisar», que los lista y deja volver a revisar o continuar de todos modos. El informe de verificación los lista en «Pendientes y valores por defecto».

**Piezas obligatorias sin texto legible.** «Están las piezas obligatorias» solo mira el rol: un fallo o una impugnación escaneados que el usuario fija a mano (o que Jev propone) cuentan como presentes aunque ninguna de sus páginas tenga texto, y el modelo redactaría sin leerlos. Una pieza obligatoria (escrito de tutela, fallo de primera instancia o impugnación) queda «sin texto legible» cuando ninguno de los documentos que la cubren (sin contar los ajenos ni los «para revisar») tiene una sola página con texto; basta otro documento legible del mismo rol, o una página legible, para que la pieza se lea. El resumen de la ingesta las lista en `obligatorios_sin_texto` (`doc_id`) y no son `faltantes`: el caso sigue en «revision». La pantalla **Documentos** las marca con ⚠ en lugar de ✓ («Hay piezas obligatorias sin texto legible») y **Iniciar redacción** abre el diálogo «Piezas obligatorias sin texto legible», que las lista y deja volver a revisar o «Redactar de todos modos»; no bloquea al juez. `POST /api/casos/<id>/run` con `iniciar` responde 422 con `detail: {codigo: "obligatorios_sin_texto", mensaje}` si falta confirmar alguna, y la confirma el campo `confirmar_sin_texto` (lista de `doc_id`); `api.iniciar` hace la misma comprobación y, sin confirmación, devuelve `ok: false` con el aviso sin tocar el hilo ni llamar al modelo. En la línea de comandos, `iniciar` termina con salida 1 y el aviso incluye `--confirmar-sin-texto <doc_id>...`. Las alertas de lectura por páginas sin texto se mantienen y la confirmación no cambia el OCR ni la clasificación.

## Clave de la API de Anthropic

Hay dos proveedores: `anthropic` (por defecto) y `gemini` (ver *Clave de la API de Gemini*). En **Inteligencia artificial**, la sección «Proveedor» elige cuál redacta y muestra si cada uno tiene clave; cada proveedor tiene su sección con su clave y, una vez agregada la clave, sus opciones propias (modelo y razonamiento). Si el proveedor elegido no tiene clave, la pantalla avisa que la redacción no funcionará hasta agregarla, **Documentos** pide la clave de ese proveedor antes de iniciar, **Proceso** («Continuar») la pide antes de reanudar y **Decisión** y **Borrador** («Pedir correcciones») avisan que falta. Además, el servidor comprueba la clave antes de abrir el hilo: una redacción, decisión o reanudación sin clave falla con «Falta la clave de la API de …», sin consumir la decisión y sin contar como intento fallido para el tope de reintentos. `max_tokens`, reintentos y Jev valen para ambos. Fuera de la UI, `TUTELA2_PROVEEDOR_LLM` (`anthropic` o `gemini`) elige el proveedor; `TUTELA2_PROVEEDOR=fake` manda sobre ambos. La pantalla, el engranaje de la barra superior y la sección de IA del panel muestran el proveedor que rige en el servidor (la preferencia guardada y, si no hay, `TUTELA2_PROVEEDOR_LLM`); **Documentos**, **Proceso**, **Decisión** y **Borrador** revisan la clave del proveedor que de verdad usará el caso (el `llm.proveedor` de su `config.json` cuando nada más lo fija; `GET /api/casos/<id>/estado` lo informa en `proveedor_llm`) y no piden clave si el caso fija `fake`. Guardar en la pantalla solo envía el proveedor si se cambió, así que guardar otros ajustes no pisa el que fija la variable.

Con `anthropic` el modelo por defecto es `claude-sonnet-5-5` y `effort` queda en `high`. El modelo se elige en la sección Anthropic (Sonnet 5.5, Haiku 5.5 u Opus 5.5) junto con el esfuerzo de razonamiento (`low` a `max`) y vale para todos los casos desde la siguiente ejecución; la pantalla también fija `max_tokens`, reintentos y el modo de Jev, y todo queda en `<CASOS_DIR>/.preferencias.json` (los archivos anteriores, sin proveedor, siguen valiendo y se leen como Anthropic). Fuera de la UI, la variable `TUTELA2_MODELO` reemplaza `llm.modelo` y `TUTELA2_EFFORT`, `llm.effort`. `TUTELA2_MODELOS_PERMITIDOS` (opcional; ids separados por comas, por ejemplo `claude-sonnet-5-5,claude-haiku-5-5,gemini-4-argon`) restringe los modelos que ofrece el servidor, de los dos catálogos, a los de esa lista, en el orden de la lista de modelos de la UI; apagada o vacía rigen todos, los ids desconocidos se ignoran y, si ninguno de un catálogo es válido, la lista de ese proveedor queda vacía y `PUT /api/ia` rechaza cualquier modelo suyo (una lista solo con modelos de Claude deja a Gemini sin modelos, y al revés). Una preferencia guardada o un `TUTELA2_MODELO` fuera de la lista se ignoran. Si el `config.json` del caso (o su `llm.modelo_por_nodo`) pide un modelo no permitido, **Iniciar redacción** falla con un mensaje que lo dice antes de crear el hilo (no aplica al proveedor `fake`). Con la variable puesta, `modelo` en `GET /api/ia` y en `/api/estado-servidor` puede quedar fuera de `modelos`: la ejecución falla hasta elegir uno permitido. Los tokens de razonamiento cuentan contra `llm.max_tokens` (64000 por defecto). El «Máximo de tokens de salida» de la pantalla va de 4.000 a 64.000 y se escribe con o sin punto de miles (`32.000` o `32000`); por debajo de 16.000 la pantalla avisa que el borrador probablemente se cortará, y un valor por debajo de 4.000 se rechaza al guardar (y una preferencia o variable `TUTELA2_MAX_TOKENS` por debajo de ese mínimo se ignora). El tope de 64.000 es el de la pantalla porque Gemini entrega hasta 65.536 tokens de salida; aunque Claude admite más, no se sube para no desalinear los dos proveedores. Si una llamada falla con «La respuesta se cortó por el límite de salida», el mensaje pide subir el máximo de tokens o bajar el esfuerzo de razonamiento (solo esto último si ya está en el tope); si `llm.max_tokens` del `config.json` del caso está por debajo de 4.000 la redacción no empieza. Las llamadas usan streaming. Dos formas de entregar la clave:

1. Variable de entorno antes de arrancar: `export ANTHROPIC_API_KEY=sk-ant-...`.
2. Botón de la clave de Anthropic en **Inteligencia artificial**. Se guarda solo en la memoria del proceso: no se escribe a disco, no se devuelve por la API y se pierde al reiniciar el servidor. Como las de Gemini y Jev, solo admite caracteres ASCII visibles, sin espacios ni saltos de línea, y además debe empezar por `sk-ant-` (salvo que `ANTHROPIC_BASE_URL` apunte a una pasarela propia); una clave pegada a medias, con comillas tipográficas o el marcador `sk-ant-…` se rechaza al guardar y no aparece como «lista». Una clave de la variable de entorno con espacios o un salto de línea al final se normaliza; una con caracteres no válidos hace fallar la redacción antes de llamar al proveedor.

## Clave de la API de Gemini

Con el proveedor `gemini` el modelo por defecto es `gemini-4-argon` con nivel de razonamiento `high`. La sección Gemini (Google) de **Inteligencia artificial** ofrece, una vez agregada la clave, Gemini 4 Argon (recomendado: equilibrio entre calidad, tiempo y costo), Gemini 4 Carbon (el más cuidadoso, más lento y costoso) y Gemini 4 Hydrogen (el más rápido), y el «Nivel de razonamiento» con solo los niveles que admite el modelo elegido: `low`, `medium` o `high` con Argon y Carbon, y además `xhigh` con Hydrogen. El nivel se envía como `thinking_level` (nunca `thinking_budget`) y el servidor rechaza un nivel que el modelo no admita. Las preferencias quedan en `.preferencias.json` (`proveedor` y `gemini.modelo`, `gemini.razonamiento`), sin tocar las de Anthropic. Fuera de la UI, `TUTELA2_GEMINI_MODELO` y `TUTELA2_GEMINI_RAZONAMIENTO` hacen lo mismo. Con Gemini, los `llm.modelo_por_nodo` y `llm.effort_por_nodo` del `config.json` del caso solo se aplican si pertenecen a su catálogo (un modelo de Claude por nodo se ignora y el nodo usa el modelo elegido). Gemini 4 entrega hasta 65.536 tokens de salida por llamada, así que el tope compartido de 64000 cabe; los tokens de razonamiento también cuentan contra `llm.max_tokens`. Las llamadas usan streaming, salida JSON con el esquema de cada nodo, los reintentos y el tiempo máximo de `llm.max_retries` y `llm.timeout_s`, y `store: false` para que la API no guarde la solicitud (desde el 26 de octubre de 2026 los proyectos nuevos con facturación guardan las solicitudes de `generateContent` por defecto). Dos formas de entregar la clave:

1. Variable de entorno antes de arrancar: `export GEMINI_API_KEY=AIza...`. El servidor solo lee `GEMINI_API_KEY`: `GOOGLE_API_KEY` no se usa.
2. Botón de la clave de Gemini en **Inteligencia artificial** (`POST /api/gemini-key`). Se guarda solo en la memoria del proceso: no se escribe a disco, no se devuelve por la API y se pierde al reiniciar el servidor. Solo admite caracteres ASCII visibles, sin espacios ni saltos de línea; una clave de la variable con otros caracteres falla con un mensaje que no la repite.

**Uso de los datos.** Con una clave del nivel gratuito de Google, Google puede usar lo que se envía y las respuestas para mejorar sus productos, incluida la revisión por personas. Para casos reales use una clave de un proyecto de Google Cloud con la facturación activa: en ese caso Google no usa las instrucciones ni las respuestas para mejorar sus productos ([Condiciones adicionales de la API de Gemini](https://aistudio.google.com/docs/terms)). La pantalla lo advierte en la sección de Gemini.

## Jev (segunda opinión, opcional)

Jev (TypeSafe AI) es un modelo de decisión que no genera texto: contesta preguntas cerradas con una etiqueta y una confianza. Aquí se usa como segunda opinión en dos puntos que hoy no tienen verificación independiente: el rol de cada documento al ingerir y los metadatos que el modelo escribe en la apertura (sentido de la decisión de primera instancia, `decision_a_quo`, y rol de quien impugna, `impugnante_rol`). Jev nunca bloquea, nunca reintenta un nodo y nunca decide el sentido del fallo: solo deja alertas y, en modo `relleno`, asigna un rol que el código no pudo asignar. **Arranca apagado** (`jev.modo = "apagado"`).

| Modo | Qué hace |
|---|---|
| `apagado` (por defecto) | No sale ninguna petición, aunque haya clave. |
| `sombra` | Jev opina sobre el rol de cada documento con texto y verifica con tres preguntas cerradas el sentido del fallo, el sentido de `decision_a_quo` y el rol del impugnante. Las opiniones se guardan y se muestran con su confianza en **Documentos** y en **Borrador** (tarjeta "Segunda lectura de Jev"); si discrepan con una confianza igual o superior a `jev.umbral_confianza`, dejan una alerta. No cambia ningún rol. |
| `relleno` | Lo mismo que `sombra` y, además, asigna el rol a un documento que el código dejó como `otro` por no hallar rasgos de ningún rol, si la confianza de Jev llega al umbral (la fila dice "Sugerido por Jev"). Nunca pisa un rol decidido por el código ni uno fijado por usted, y no asigna `fallo_a_quo` ni `acta_reparto_2a` si otro documento ya tiene ese rol (en ese caso deja una alerta). Un documento que las reglas marcan como «Ajeno» conserva esa marca y queda fuera del texto para el modelo de redacción; la opinión de Jev sigue visible. |

Un documento sin texto (escaneado sin OCR) no genera ninguna petición. Si Jev falla (sin clave válida, tiempo agotado, servicio saturado), la ingesta y la apertura terminan igual y queda una sola alerta en español que dice qué pasó y qué hacer: por ejemplo «Jev no pudo dar su segunda opinión sobre 9 de 9 documentos. Jev no está disponible ahora (error 502). Puede continuar sin esa opinión o intentarlo de nuevo más tarde. Para repetir la consulta, use «Volver a leer el expediente»», o, con una clave mal puesta, «Corrija JEV_API_KEY o use el botón de la clave en Configuración > Inteligencia artificial». El cuerpo de la respuesta HTTP, los códigos de error de Python y los nombres internos no salen en la pantalla ni en la declaración de uso de IA; el detalle técnico queda solo en el log del servidor. Las respuestas que Jev da pero no se pueden usar (un rol que no existe, una confianza no válida, una pregunta sin responder) se agrupan por causa, con los documentos afectados, en una alerta por causa.

**Espera acotada y cancelación.** `jev.timeout_s` (60 s por defecto) es el plazo máximo de toda la consulta, reintentos incluidos, y no solo de cada operación del socket: una respuesta a goteo se corta al vencer el plazo. Un tiempo agotado no se reintenta. Solo se reintenta una vez lo que puede ser transitorio (errores 408, 425, 429 y 5xx, conexión rechazada o cortada, respuesta ilegible) y siempre dentro del plazo; un rechazo que no cambia (400, 401, 403, 404, 422, una redirección) no se reintenta. Mientras se espera a Jev, **Proceso** y la pantalla de lectura de **Documentos** muestran el evento «Consultando la segunda opinión de Jev…» con el plazo y el botón **Seguir sin Jev** (`POST /api/jobs/<id>/omitir-jev`), que abandona la consulta en curso (corta la conexión, no solo deja de esperarla), no inicia otra en ese trabajo y deja la alerta; el trabajo termina sin su opinión. Si Jev falló al verificar la apertura y esta se repite sola por errores bloqueantes, no se le vuelve a consultar en esos reintentos (sí si el juez rehace la apertura).

**Repetir la lectura.** El modo de Jev y su clave rigen cuando se lee el expediente (al crear el caso o al repetir la lectura); cambiarlos después no cambia los casos ya leídos. En **Documentos**, mientras no haya iniciado la redacción, **Volver a leer el expediente** repite la lectura (`POST /api/casos/<id>/run` con `nuevo`) con la configuración y la clave actuales: conserva los roles que usted fijó, descarta los cambios sin guardar de la pantalla y vuelve a consultar a Jev. Las consultas que ya salieron en la lectura anterior se conservan en la bitácora aunque Jev se apague después, porque esos fragmentos ya salieron del despacho.

Los porcentajes de confianza se pintan según el umbral con el que se calcularon, que se guarda junto a cada opinión (`jev.umbral_confianza`, 0,9 por defecto, un valor inicial a calibrar; cambiarlo después no repinta lo ya calculado): desde el umbral hasta 1 el intervalo se divide en tres tercios, que se muestran en tres tonos de verde cada vez más intensos; por debajo del umbral van en gris y Jev no actúa. Si el rol propuesto por Jev difiere del vigente y su confianza llega al umbral, la fila se resalta como discrepancia y ofrece **Aceptar**; por debajo del umbral la fila queda atenuada («Jev sugiere … Por debajo del umbral: Jev no actúa y esta opinión se ignora»), sin resalte ni botón, y no genera alerta (el rol se puede cambiar a mano con el selector).

La clave solo vive en la variable de entorno `JEV_API_KEY`; nunca en `config.json`, en el repositorio ni en la bitácora. Una clave con espacios o caracteres no ASCII en la variable no se informa como lista: `GET /api/ia` y `GET /api/estado-servidor` devuelven `jev_key: false` y `jev_key_invalida: true`, la pantalla de **Inteligencia artificial** lo dice y la alerta de la lectura indica dónde corregirla. Dos formas de entregarla:

1. Archivo `.local.env` en la raíz del repo (está en `.gitignore`, con una línea `JEV_API_KEY=...`) y arrancar con `cd backend && uv run --env-file ../.local.env tutela2-ui`.
2. Botón de la clave de Jev en **Inteligencia artificial**. Se guarda solo en la memoria del proceso: no se escribe a disco, no se devuelve por la API y se pierde al reiniciar el servidor. Solo admite caracteres ASCII visibles, sin espacios ni saltos de línea.

Sin clave no sale ninguna petición, aunque el modo no sea `apagado`. El modo y el umbral se cambian en **Inteligencia artificial**; los demás ajustes (`jev.*`) están en `config.json`.

**Privacidad (Acuerdo PCSJA24-12243, art. 8.6).** En los modos `sombra` y `relleno` se envían datos del expediente a un tercero (TypeSafe AI). Para los roles, el nombre del archivo y un fragmento inicial de cada documento con texto, acotado por `jev.max_chars_cabecera` (1500 caracteres por defecto). Para los metadatos, la cola del fallo de primera instancia (`jev.max_chars_sentido`, 2500), la cláusula `decision_a_quo`, la cabecera del escrito de impugnación y los nombres de las partes. Nunca se envía el expediente completo. Antes de usarlo con expedientes reales, el despacho debe confirmar que los términos de TypeSafe AI cumplen el art. 8.6 (sin apropiación, uso para reentrenar ni reenvío de los datos).

Cada petición queda en la bitácora del caso como una llamada con `proveedor` `jev` (modelo, tokens y huellas sha256 del estado, las preguntas y las respuestas, más el texto de las preguntas cerradas; no guarda el texto de los documentos enviado), y alimenta la declaración del art. 10, que nombra a TypeSafe AI como proveedor y transcribe esas preguntas. También quedan, con su error en lenguaje llano, todas las peticiones que pudieron llegar a TypeSafe AI y fallaron: error del servicio, tiempo agotado, respuesta ilegible o truncada y conexión cortada después de enviar, y cada reintento cuenta como un envío (`intento`). Solo se omiten los fallos anteriores a transmitir la petición (conexión rechazada, nombre no resuelto, clave no válida). En la duda se registra: la declaración nombra a TypeSafe AI aunque ninguna respuesta haya sido utilizable, cuenta las consultas sin respuesta utilizable y no lista un modelo de Jev como «usado» si todas fallaron. También quedan las respuestas que Jev dio pero no se pudieron usar (rol o sentido fuera del catálogo, confianza no válida o pregunta sin responder), con el motivo en lenguaje llano como error; cuentan como consultas sin respuesta utilizable. En la verificación de la apertura (tres preguntas en una misma consulta) cuenta así solo si ninguna de las tres respuestas sirvió.

Para medir si `relleno` merece activarse hay un benchmark contra la verdad de referencia (expedientes reales en `referencia/`, que no se versiona):

```bash
cd backend
uv run --env-file ../.local.env tutela2 jev-bench --referencia ../referencia --salida /ruta/fuera/del/repo/jev-roles.md
uv run --env-file ../.local.env tutela2 jev-bench --referencia ../referencia --invertir --salida /ruta/fuera/del/repo/jev-roles-invertido.md
```

`--invertir` repite la corrida con las opciones en orden inverso para medir el sesgo hacia la primera opción. El informe contiene datos de los casos: `--salida` no puede apuntar dentro del repositorio; sin `--salida` se imprime en stdout. Las pruebas (`uv run pytest`) usan un doble de Jev y no necesitan red ni clave.

## Modo `fake` (probar sin clave)

Arranque el servidor con `TUTELA2_PROVEEDOR=fake` (también desactiva `verificar_relatoria`) o ponga `llm.proveedor` en `fake` en el `config.json` del caso. Un cliente determinista construye salidas válidas a partir del texto del expediente y de dos sentencias reales (T-200/22 y SU-082/95), y recorre todo el flujo sin llamar a ningún modelo. El texto resultante es de relleno; sirve para ver pantallas, documentos y validaciones. Los datos que salen de la ingesta (radicado, juzgado de origen, partes, fechas) son reales; los que redacta el modelo (impugnantes, resultado del fallo de origen, tratamiento e identificación del accionante, juez de origen) llevan valores ficticios.

## Configuración por caso (`casos/<id>/config.json`)

Los ajustes globales se fijan en la UI: **Inteligencia artificial** (proveedor, modelo y razonamiento de cada proveedor, `max_tokens`, reintentos y modo y umbral de Jev) y **Formato de los documentos** (`despacho.*` y `plantilla_gen`, que se copian a `config.json` al crear un caso). El resto se edita en el archivo o con `PUT /api/casos/<id>/config`. Los valores por defecto están en `backend/tutela2/config.py` (`uv run tutela2 config-default`).

| Opción | Qué controla |
|---|---|
| `plantilla_gen` | `A` o `B` (por defecto `B`): generación del formato del despacho (títulos, tamaño de página, fórmula de mérito) |
| `despacho.*` | Nombre, ciudad, juez, pie de página y correo que salen en los documentos |
| `llm.proveedor` | `anthropic`, `gemini` o `fake`; un proveedor elegido en **Inteligencia artificial** manda sobre `anthropic` y `gemini`, pero no sobre `fake` |
| `llm.modelo`, `llm.effort` | Modelo (por defecto `claude-sonnet-5-5`; en la UI lo fija **Inteligencia artificial**) y nivel de esfuerzo (`low` a `max`, por defecto `high`). Con Gemini, el modelo y el nivel de razonamiento del proveedor reemplazan estos valores |
| `llm.modelo_por_nodo`, `llm.effort_por_nodo` | Ajustes por nodo: `apertura`, `consideraciones`, `caso_concreto`. Solo se aplican si pertenecen al catálogo del proveedor activo (el nivel, además, debe admitirlo el modelo del nodo); si no, se ignoran |
| `llm.max_tokens`, `llm.timeout_s` | Tope de tokens de salida por llamada (64000) y tiempo máximo (1200 s) |
| `llm.fallbacks_default` | Solo actúa cuando el filtro de seguridad del modelo rechaza la solicitud (`stop_reason: refusal`). Con Sonnet y Opus pide a la API que repita la llamada en el modelo de respaldo; si la API no acepta el parámetro se reintenta sin él. El respaldo del servidor no reintenta todas las categorías de rechazo: con Sonnet 5.5 solo reintenta `cyber` y `frontier_llm` (no `bio`, `reasoning_extraction` ni `general_harms`) y con Opus 5.5 no reintenta `reasoning_extraction`. Haiku 5.5 no tiene respaldo en el servidor: ante un rechazo, la aplicación repite la llamada con Sonnet 5.5 |
| `jev.modo` | `apagado` (por defecto), `sombra` o `relleno`; ver la sección Jev |
| `jev.umbral_confianza` | Confianza mínima, entre 0 y 1 (0,9 por defecto) para que una opinión de Jev genere alerta o asigne un rol; también fija los tonos de los porcentajes en la UI |
| `jev.timeout_s`, `jev.concurrencia` | Espera máxima total de cada consulta a Jev, reintentos incluidos, mayor que 0 (60 s; ver *Espera acotada y cancelación*) y peticiones simultáneas (6) |
| `jev.max_chars_cabecera`, `jev.max_chars_sentido` | Caracteres que se envían a Jev: inicio de cada documento y de la impugnación (1500) y cola del fallo de primera instancia (2500) |
| `jev.modelo` | Modelo de Jev (`jev-latest`); no se muestra en la UI |
| `max_intentos` | Reintentos por nodo cuando el validador encuentra errores bloqueantes (3) |
| `ocr` | Usar OCR si está disponible |
| `verificar_relatoria`, `cobertura_ok`, `cobertura_alerta`, `ngram`, `exigir_mp` | Verificación de citas: texto contra la relatoría, umbrales de cobertura y exigencia de magistrado ponente. Las reglas de longitud, texto normativo y sección se suman a estos umbrales (ver *Verificación de citas*) |
| `min_citas_ok` | Citas en estado `ok` que deben tener las consideraciones (2 por defecto). Con `verificar_relatoria` activo, menos citas `ok` bloquean el nodo y fuerzan un reintento; las citas con alerta y las rechazadas no cuentan. Con `0`, la falta de citas `ok` solo da una alerta. Sin `verificar_relatoria` no se exige |
| `min_palabras_cita` | Palabras mínimas de cada cita (25 por defecto; base: percentil 10 de 57 pasajes transcritos en los 9 fallos reales de referencia). Una cita más corta se rechaza, también con `verificar_relatoria` desactivado. Con `0` no hay mínimo |
| `max_bloques_tematicos`, `permitir_listas_caso`, `jaccard_duplicados` | Límites de estilo de las consideraciones y del caso concreto |
| `rango_palabras` | Extensión esperada por sección (si se sale, solo hay alerta) |
| `max_chars_documento` | Tope de caracteres por documento enviado al modelo |
| `apoderados.consulta` | Consulta automática del certificado de vigencia de la tarjeta profesional de los abogados: `apagada` (por defecto, hasta que la URNA y el área jurídica lo aprueben por escrito), `extension` (por medio de la extensión de consultas públicas) o `directa` (la hace el servidor; solo con conexión colombiana). La variable `TUTELA2_CONSULTA_VIGENCIA` (`extension`, `directa` o `apagada`) manda sobre el valor de cada caso (cualquier otro valor no vacío la deja apagada y lo avisa en el registro), y el modo `fake` usa respuestas inventadas. Apagada, nada sale hacia la Rama Judicial y el certificado se sube a mano en el borrador. `apoderados.activo` y `apoderados.max_chars` encienden la identificación de los abogados y limitan los caracteres que se le envían al modelo (150000) |
| `dataset_csv_url`, `cache_dir` | Origen y carpeta de caché del dataset de sentencias |
| `prompts_override` | Reemplazo de las instrucciones de cada nodo (la UI todavía no los edita; se cambian en el archivo) |

## Verificación de citas

Cada cita que propone el modelo se contrasta con el dataset de la Corte (existencia, año y magistrado ponente) y, con `verificar_relatoria`, con el texto de la relatoría: cobertura de n-gramas `ok` desde `cobertura_ok`, `alerta` desde `cobertura_alerta` y `rechazada` por debajo. Se suman tres reglas que se aplican a cada cita y que, a diferencia de la cobertura, valen también con `verificar_relatoria` desactivado (salvo la de sección, que necesita el texto de la relatoría):

- **Longitud:** al menos `min_palabras_cita` palabras.
- **Texto normativo:** se rechaza la cita que reproduce un artículo del corpus `backend/tutela2/assets/normas_citables.json` (art. 86 de la Constitución; arts. 1, 5, 6, 8, 10, 13, 38 y 42 del Decreto 2591 de 1991; art. 2 de la Ley 1751 de 2015), con una coincidencia de 4-gramas de al menos `cobertura_ok`.
- **Sección:** la relatoría se separa en la decisión de la mayoría (hasta el cierre `Cópiese, comuníquese… cúmplase` y las firmas), los votos separados (desde el título del salvamento o aclaración de voto, o el `COMUNICADO`, hasta el anexo) y las notas al pie y anexos. Un pasaje que solo aparece en un voto separado se rechaza (`seccion` `salvamento`); uno que solo aparece en notas o anexos, o repartido entre secciones, queda en `alerta` con `seccion` `desconocida`.

La página se busca primero en la caché (`<cache>/relatoria/`); si no está, la descarga el servidor y, si él no la obtiene, la pide a la extensión de consultas públicas cuando hay una conectada. La clasificación, la comprobación de que es la sentencia pedida y la caché son las mismas en los tres casos. Si tampoco llega por la extensión, el motivo de la cita y el aviso de **Proceso** dicen por qué: la extensión no estaba conectada, la relatoría rechazó la petición de la extensión (con su código HTTP) o la extensión no trajo la página a tiempo (120 s). `GET /api/relatoria?sentencia=T-200/22` (con sesión) hace la misma consulta desde el servidor y responde el estado, el detalle, la causa del lado de la extensión, los caracteres del texto y si hay una extensión conectada; sirve para comprobar la extensión en producción.

Cuando el servidor no obtiene la página de la relatoría, la cita no se rechaza: queda en `alerta` («para revisar») con el motivo y la URL para abrirla desde un equipo en Colombia. Se distinguen dos casos por el contenido de la respuesta, no por su código: `inaccesible` (bloqueo HTTP 403 o 429, fallo de red, tiempo agotado o una respuesta que no es una providencia; el motivo dice la causa y no afirma que la sentencia no exista) y `no_publicada` (la Corte responde 200 con la página vacía de su aplicación Angular, de 8607 bytes: la sentencia figura en el dataset pero la relatoría aún no publica su texto). En `inaccesible`, el mínimo de `min_citas_ok` no bloquea ni repite la llamada (un bloqueo de red no se arregla pidiendo otras citas): si las citas sin acceso bastarían para alcanzarlo, solo deja una alerta; en `no_publicada` sí se repite, porque otra sentencia puede verificarse. Una cita que ya incumple una regla de texto (por ejemplo, la longitud) sigue rechazada. En los `.docx` toda referencia a una cita sin verificar contra la relatoría lleva, resaltado, el marcador `⟦FALTA: cita sin verificar contra la relatoría (…); verifíquela en <URL>⟧`, que el informe lista en «PENDIENTES Y VALORES POR DEFECTO».

Los motivos de rechazo enuncian la regla («Regla de las citas: …»), no solo porcentajes: de lo contrario el modelo acorta la cita hasta que pasa. Con `verificar_relatoria`, los mínimos de citas y de palabras también van al modelo en el mensaje de las consideraciones, y el nodo que verifica las consideraciones **bloquea** si hay menos de `min_citas_ok` citas `ok` (el mensaje trae la regla y el conteo de propuestas, rechazadas y para revisar) y el nodo vuelve a pedirlas hasta `max_intentos`; sin `verificar_relatoria` no se exige ese mínimo y las citas quedan en `alerta`. Una oración de las consideraciones que atribuye una regla a «la jurisprudencia» sin un marcador `[[CITA:id]]` en la misma oración da una alerta.

En la aplicación, la cita verificada (`ok`) enlaza a su página de la relatoría: en el borrador, desde el detalle de la cita («Abrir en la relatoría»), y en la vista previa del fallo, desde la propia cita; ambos abren una pestaña nueva. Las citas con alerta o rechazadas no llevan enlace y los `.docx` generados no cambian.

La tabla de citas del borrador previo y del informe muestra sentencia, estado, cobertura, palabras, sección, M.P. del dataset, URL, el texto citado (recortado) y los motivos; las citas no rechazadas que estén por debajo del mínimo de palabras o provengan de un salvamento se resaltan en la tabla y se listan en «A revisar a mano».

## Caso concreto e informe

- **Caso concreto:** el modelo escribe solo marcadores `[[CITA:id]]`, nunca el texto de una sentencia. El renderizador sustituye cada marcador por «Sentencia T-NNN de AAAA, con ponencia del Magistrado X» y, después del párrafo donde aparece por primera vez, inserta el fragmento verificado como bloque de cita en modo compacto: hasta 80 palabras (`_MAX_PALABRAS_CITA_CASO` en `render.py`), en frases completas y terminado en «[…]» si se recorta; en las consideraciones el fragmento va completo. Una cita rechazada o inexistente sale como `⟦FALTA: cita verificada …⟧`.
- **Validación del caso concreto** (`validar_caso`): bloquea si ningún párrafo lleva el marcador de una cita `ok` (con `verificar_relatoria` desactivado valen también las citas con alerta; si no hay ninguna utilizable solo avisa de que la sección queda sin jurisprudencia), si hay un pasaje entre comillas de 6 palabras o más que no consta en el expediente ni en la decisión, y si la conclusión repite el último párrafo. La conclusión va solo en el campo `conclusion`. Avisa si el caso concreto no menciona el plazo de alguna orden.
- **Competencia:** un solo párrafo (`COMPETENCIA_1`), en CONSIDERACIONES en la generación B y al inicio del CASO CONCRETO en la A.
- **Informe de verificación** (`informe_verificacion.docx`):
  - «Errores bloqueantes vigentes» reúne los errores del último validador y todo mensaje `BLOQUEA:` de las alertas por nodo.
  - Si con `verificar_relatoria` ninguna cita quedó `ok`, la tabla de citas lleva el aviso «ATENCIÓN: falta jurisprudencia verificada…» y, si no hay errores bloqueantes, esa sección aclara que falta jurisprudencia en vez de decir que está limpia.
  - «PENDIENTES Y VALORES POR DEFECTO» lista: la fecha del fallo tomada por defecto (hoy) cuando no se indicó, el formato de calidad sin puntajes ni motivación, las advertencias de «Decidido por», el acta de reparto de segunda instancia ausente (la numeración empieza en 002), los documentos para revisar y los ajenos, y cada marcador `⟦FALTA…⟧` de los `.docx` generados, incluidos encabezados y pies.
- **Declaración de IA** (`declaracion_ia.docx`): las fechas van en hora de Colombia y en letras («17 de noviembre de 2026, 8:30 p. m.»), las llamadas fallidas se describen con una frase en español sin texto técnico (el detalle completo va solo en el informe de verificación), las llamadas se agrupan por nodo, proveedor, modelo y prompt con su conteo (el detalle por llamada queda en el informe), el anexo transcribe también las preguntas cerradas de Jev y la herramienta consta como «Judicabot».

## Línea de comandos

```bash
cd backend
uv run tutela2 config-default
uv run tutela2 prompts-default
uv run tutela2 nuevo     --caso ../casos/<id> [--descartar]
uv run tutela2 revisar   --caso ../casos/<id> [--roles roles.json] [--auto auto.json]
uv run tutela2 iniciar   --caso ../casos/<id> [--descartar] [--confirmar-sin-texto <doc_id>...]
uv run tutela2 estado    --caso ../casos/<id>
uv run tutela2 decidir   --caso ../casos/<id> --decision decision.json
uv run tutela2 continuar --caso ../casos/<id> [--forzar]
```

Cada comando imprime en stdout el JSON del resultado (`ok`, `estado`, `payload`, `salidas`, `resumen`, `error`) y los logs van a stderr. `nuevo` hace la ingesta; si el caso ya tiene borrador, decisión o fallo, se niega (`ok: false`, salida 1, no borra nada) salvo con `--descartar`, que descarta el hilo, la decisión y las salidas viejas. `iniciar --descartar` hace lo mismo cuando el caso conserva documentos generados pero perdió su historial (`hilo.sqlite`); `revisar` se niega en ese mismo estado. `revisar` (solo antes de `iniciar`) aplica cambios de rol (`{doc_id: rol}`; reenviar el rol de un documento «para revisar» lo confirma) y de datos del auto (`fecha`, `fecha_reparto`, `accionante`, `accionada`, `firmante`, `cargo_firmante`); `iniciar` corre el grafo hasta la decisión.

Los fallos del proveedor de IA (clave, saldo, cuota, caída, tiempo agotado, corte de la conexión, respuesta alterada por un proxy, filtros, límite de salida, formato inesperado) se muestran en Proceso, en el estado del caso y en la lista como una frase en español que dice qué pasó y qué hacer; los nombres internos de las etapas no aparecen. El texto técnico original (clase del SDK, código HTTP y cuerpo, sin claves) queda solo en el registro del servidor, en `fallos_ia.jsonl` (campos `familia` y `detalle`) y en el informe de verificación. Antes de la primera llamada de pago, la redacción comprueba la clave, el máximo de tokens y, con un proveedor real, que el dataset de sentencias esté disponible (si no lo está, falla en ese paso sin gastar y `continuar` lo retoma).

`continuar` reanuda el mismo caso sin volver a enviar la decisión ni descartar lo ya redactado. Si la IA falló `max_intentos` veces seguidas en el mismo paso, `continuar` devuelve `tope_intentos: true` sin llamar al proveedor. No cuentan la clave ausente o rechazada, la saturación informada por el proveedor ni un fallo al establecer la conexión. Sí cuentan los cortes, los tiempos agotados y los errores de conexión sin causa conocida: el proveedor pudo haber recibido el expediente. Si ya corrigió la causa, use «Reintentar de todos modos» en Proceso y confirme el aviso, o indique `--forzar` en la CLI: el reintento puede volver a enviar el expediente y generar otro cobro. La cuenta distingue proveedor, modelo y `max_tokens`.

Si falló una **corrección opcional**, Proceso ofrece «Descartar la corrección y volver al borrador anterior» cuando puede verificar que el borrador y sus ediciones se pueden recuperar. Al confirmar, el mismo caso vuelve a quedar por decidir, con las citas y ediciones anteriores, sin llamar a la IA. Se conserva el historial de la corrección; no se descartan la redacción inicial ni una decisión judicial. Si la corrección ya cambió la identificación de apoderados o no se puede comprobar el estado anterior, queda disponible el reintento.

Lo que se descarta no se pierde: antes de borrar, `nuevo --descartar` e `iniciar --descartar` copian el caso completo (insumos, hilo, decisión y salidas) a la papelera, en `<CASOS_DIR>/.papelera/<id>@<sello>` (o `.papelera/` junto a la carpeta del caso si no está en `CASOS_DIR`), donde queda 30 días como un caso eliminado; la respuesta trae la entrada en `papelera`. Si la copia falla (disco lleno), no se descarta nada. La copia conserva el id del caso, así que para recuperarla hay que apartar antes el caso actual: eliminarlo desde la lista (también va a la papelera) y restaurar la copia con `POST /api/papelera/<entrada>/restaurar` o moviéndola a `<CASOS_DIR>/<id>`.

`POST /api/casos/<id>/run` aplica la misma regla: `nuevo` e `iniciar` responden 409 con `detail: {codigo: "trabajo_previo", mensaje, trabajo}` cuando descartarían trabajo (en `iniciar`, solo si hay documentos generados sin un hilo que los respalde); reenvíelos con `descartar: true` para confirmarlo. `GET /api/casos/<id>/estado` agrega `historial_perdido: true` y `trabajo_previo` cuando hay salidas o decisión sin hilo (o con el hilo dañado), y `PUT /api/casos/<id>/revision` responde 422 en ese estado para no borrar el fallo.

Ejemplo de `decision.json`:

```json
{
  "accion": "decidir",
  "resultado": "REVOCAR",
  "sustitutiva": "AMPARAR",
  "eje": "La entidad debe responder de fondo la solicitud.",
  "ordenes": [{"destinatario": "Secretaría de Movilidad de Medellín", "conducta": "responda de fondo la solicitud"}]
}
```

`accion` también admite `rehacer_apertura` y `rehacer_consideraciones` (con `instruccion`).

Campos opcionales que conviene conocer:

- `causal`: `COSA_JUZGADA` o `SUBSIDIARIEDAD`; solo vale con `sustitutiva` `IMPROCEDENTE`. El numeral dice «por configurarse el fenómeno de la cosa juzgada constitucional, …» o «por no cumplirse el requisito de subsidiariedad.» en lugar del motivo genérico, y la etiqueta del encabezado termina en «POR COSA JUZGADA» o «POR SUBSIDIARIEDAD» (por ejemplo, `REVOCA Y DECLARA IMPROCEDENTE POR COSA JUZGADA`); no cambia una `etiqueta_encabezado` escrita a mano. En la UI se muestran como «Cosa juzgada constitucional» y «Subsidiariedad». La vista previa señala un valor desconocido como faltante; `decidir` no lo valida y usa el motivo genérico.
- `fecha_fallo` (ISO): sin ella se usa la fecha de hoy en Colombia (UTC−5), independientemente de la zona horaria del servidor. La vista previa lo indica (`fecha_por_defecto`) y el informe lo anota entre los valores por defecto.
- `decidido_por`: vacío o con un valor de prueba (`john doe`, `prueba`, `caso sintetico`; sin tildes ni mayúsculas, con `_` y `-` como espacio, igualdad exacta) no bloquea, pero deja una advertencia: «Decidido por está vacío: en la declaración de uso de IA constará «no consta».» o «Decidido por parece un valor de prueba: confirme que sea el nombre de quien decide.». Solo con `accion` `decidir`. La vista previa las devuelve aparte de los faltantes y el informe las lista.

Antes de guardar `decision.json`, el servidor normaliza `eje`, `instruccion`, la `nota` de cada reparo, los `numerales_libres` y la `conducta` de cada orden: quita `▎` (U+258E), colapsa espacios y saltos de línea a un espacio y recorta los extremos; la UI hace lo mismo al armar la decisión.

## Editar el borrador

En el paso **Borrador**, mientras el caso espera la decisión, el interruptor **Editar texto** (apagado por defecto) muestra un botón **Editar párrafo** en la prosa de las secciones I a V: antecedentes y contestaciones, sentencia impugnada, impugnación, procedibilidad y el título y el texto de cada bloque de las consideraciones. Se edita en texto plano, sin formato. Las citas y las imágenes aparecen como fichas fijas (`⟦cita c2 · T-200 de 2022⟧`, `⟦imagen · descripción⟧`): se pueden mover dentro del párrafo, pero no agregar, quitar ni cambiar. Tampoco se aceptan sentencias nuevas escritas a mano fuera de una ficha. Los nombres de los abogados no son fichas: se editan como el resto del texto y, al guardar, el borrador vuelve a subrayar los que siguen escritos. Una línea en blanco separa párrafos, y vaciar el texto borra el párrafo. El encabezado, el ASUNTO, la plantilla, los fragmentos citados, el caso concreto y el RESUELVE no se editan. **Restaurar el texto de la IA** devuelve toda la pieza a lo que redactó el modelo y también está disponible cuando solo se quitaron párrafos (la pieza lleva la marca «Con párrafos quitados»). Apagar el interruptor o salir del borrador con texto escrito sin guardar pide confirmación.

Las ediciones no cambian la clasificación del caso ni llaman a la IA. Quedan en `ediciones.json` y se aplican al `previo.docx`; al decidir pasan al estado del grafo, así que el caso concreto y el fallo parten del texto corregido. Si después se pide una corrección a la IA, las ediciones se fusionan con el texto nuevo, como en git: si no chocan, la fusión es automática; si la corrección cambia los mismos párrafos, un aviso sobre el documento abre un diálogo donde se elige, por cada choque, «Su versión» o «Versión de la corrección». Con conflictos pendientes no se puede pasar a la decisión ni pedir correcciones (`POST /api/casos/<id>/run` con `decidir` responde 409). Una pieza que ya no existe en el texto nuevo solo permite descartar la edición. Las secciones corregidas constan en la declaración de uso de IA como «IA + edición humana».

API: `GET /api/casos/<id>/ediciones` (con una redacción en curso o fuera de `esperando_decision` responde 200 con `editable: false`), `PUT /api/casos/<id>/ediciones/<pieza>` (`{parrafo, original, texto}`), `DELETE /api/casos/<id>/ediciones/<pieza>` (restaura la pieza) y `POST /api/casos/<id>/ediciones/<pieza>/resolver` (`{elecciones: ["mio" | "nuevo", ...]}`). Cada bloque de la vista del borrador lleva `fuente: {pieza, parrafo}` cuando es editable. Contrato en `docs/superpowers/specs/2026-11-03-judicabot-ui-contrato.md` (B7) y diseño en `docs/superpowers/specs/2026-11-17-edicion-in-situ-design.md`.

## Dónde quedan los archivos

Cada caso vive en `casos/<id>/`: `insumos/` (lo subido), `config.json`, `caso.json` (ingesta), `auto.json` (datos del auto), `hilo.sqlite` (estado del grafo), `ediciones.json` y `ediciones.jsonl` (las correcciones del despacho al borrador y su registro de auditoría), `decision.json` y `salidas/`:

```
salidas/02SegundaInstancia/C01Principal/   acta de reparto (copia), AutoAsumeSegunda, FalloSegunda y, si se pide, FormatoCalificacion, numerados 001, 002, ...; el 001 es del acta, así que sin ella empiezan en 002 y el informe lo anota
salidas/por_radicar/                       OficioRemiteCorteConstitucional.docx
salidas/borradores_correo/                 NotificacionFalloPartes, y según la decisión EnvioFormatoCalidad y RemisionCompulsaCopias (el adjunto se nombra con extensión .pdf)
salidas/trabajo/                           previo, informe_verificacion, declaracion_ia, requerimiento (si faltan piezas)
```

Los nombres terminan con los dígitos 13 a 21 del radicado (`YYYYNNNNN`). `nuevo` borra `salidas/` completo (con `--descartar` si ya hay borrador, decisión o fallo; antes copia el caso a la papelera).

## Frontend (`frontend/`)

Preact 10, `@preact/signals`, Vite y TypeScript estricto; sin otras dependencias de interfaz. Los textos están en español.

```bash
cd frontend
pnpm install --frozen-lockfile
pnpm dev            # Vite en http://localhost:5173 con proxy de /api a http://127.0.0.1:8000
pnpm build          # compila a ../backend/tutela2/static/dist
pnpm typecheck      # tsc --noEmit
pnpm test           # vitest + @testing-library/preact
pnpm size           # presupuestos de tamaño sobre dist/ (falla si se exceden)
pnpm e2e            # Playwright contra el servidor real
```

- **Desarrollo con proxy:** deje corriendo el backend (`cd backend && uv run tutela2-ui`) y, en otra terminal, `pnpm dev`. Con `VITE_MOCK=1 pnpm dev` las vistas responden con los datos de ejemplo de `src/vistas/*/mock.ts`; lo que no tenga dato de ejemplo se sigue pidiendo al backend.
- **Presupuestos (`pnpm size`, gzip):** JS inicial 60 KB, cada chunk de ruta 25 KB, CSS inicial 15 KB, CSS total 25 KB, fuentes 60 KB.
- **Tipos de la API:** `frontend/openapi.json` y `frontend/src/api/schema.d.ts` se generan desde el servidor con `pnpm gen:tipos` y se versionan. `src/api/contrato.ts` es el contrato escrito a mano que usan las vistas; `src/api/contrato.verificacion.ts` hace fallar `pnpm typecheck` si se aparta del esquema generado. `pnpm check:tipos` (CI) falla si `schema.d.ts` no corresponde a `openapi.json`, y una prueba del backend falla si `openapi.json` no corresponde al servidor. Tras cambiar un endpoint o su `response_model`, ejecute `pnpm gen:tipos`.
- **E2E:** `pnpm e2e` genera el caso sintético (`backend/scripts/caso_sintetico.py`), levanta dos servidores `uv run tutela2-ui` (uno abierto y otro detrás de `JUDICABOT_PASSWORD`) con `TUTELA2_PROVEEDOR=fake` y carpetas de casos temporales, y recorre el flujo. La primera vez: `pnpm exec playwright install chromium`.

Estructura:

```
frontend/
  src/api/       cliente HTTP, SSE de eventos, contrato.ts, schema.d.ts (generado)
  src/estado/    estado compartido con signals (servidor, toasts, formato)
  src/rutas/     router por hash (#/segunda/<caso>/<paso>, #/configuracion/<seccion>), Shell, panel de Configuración y carga perezosa de vistas
  src/ui/        primitivas: Topbar, Pasos, Boton, Chip, Dialogo, Panel, Aviso, VisorPagina
  src/vistas/    una carpeta por pantalla: inicio, casos, documentos, proceso, borrador, decision, fallo, y las secciones de Configuración formato, ia y extension
  src/estilos/   tokens, fuentes (IBM Plex Sans autoalojada) y base
  public/        favicon, manifiesto e iconos
  e2e/           pruebas Playwright
  scripts/size.mjs
```

## Extensión de consultas públicas (`extension/`)

Extensión de Chrome y Edge (Manifest V3, 120 o más) que hace para el servidor, desde el navegador del usuario, dos consultas públicas que el servidor no puede hacer (el VPS de producción está en Singapur y la Corte y la Rama Judicial le responden 403): las páginas de la relatoría de la Corte Constitucional y, desde la versión 1.1.0, el certificado de vigencia de la tarjeta profesional de los abogados del expediente. Instalación, configuración y empaquetado: [`extension/LEEME.md`](extension/LEEME.md). La interfaz la ofrece como `.zip` en **Configuración → Extensión de consultas públicas** (`GET /api/extension/zip`, armado al vuelo con la carpeta `extension/` sin `pruebas/` ni `package.json`, dentro de la carpeta `judicabot-relatoria/`); la imagen Docker incluye `extension/` y Jenkins la reconstruye cuando la extensión cambia. Por ahora se carga descomprimida en modo de desarrollador; no está publicada en la Chrome Web Store.

- La extensión abre un WebSocket a `/api/extension`, se autentica con la contraseña de judicabot (la cambia por una ficha y no guarda la contraseña) y lo mantiene vivo con un latido cada 20 s; una alarma cada 30 s la reconecta si el navegador durmió el service worker. Funciona mientras el navegador esté abierto, aunque la pestaña de judicabot esté cerrada.
- Solo hay dos servicios, con la misma lista de lo permitido en el servidor (`SERVICIOS` en `backend/tutela2/extension.py`) y en la extensión (`SERVICIOS` en `extension/puente.js`): la relatoría, con GET a URLs bajo `https://www.corteconstitucional.gov.co/relatoria/`, y la vigencia, con GET y POST a exactamente `https://vigenciaspublicas.ramajudicial.gov.co/Certificados.aspx`. El POST lleva solo siete campos fijos: los tres campos ocultos de la página, `ddlCalidad=1` (abogado), `ddlTipoDocumento=1` (cédula de ciudadanía), `txtDocumento` (de 5 a 10 dígitos) y `btnTpVigente=Generar`. Cualquier otra dirección, método o campo se rechaza en los dos lados antes de enviarse. La extensión responde el código HTTP y los bytes crudos (para la vigencia, también el tipo de contenido, con un tope de 2 MB). La relatoría va sin cookies (`credentials: "omit"`). La vigencia usa `credentials: "include"` para devolver en el POST las dos cookies de afinidad (`ApplicationGatewayAffinity` y `ApplicationGatewayAffinityCORS`) que pone el GET de la misma página: está detrás de varios servidores y, sin ellas, el POST cae en otro y responde un error 500. Con `credentials: "include"` el navegador envía a esa página todas las cookies que tenga de la Rama Judicial (también las que otros portales de la Rama pongan para `.ramajudicial.gov.co`), aunque la consulta solo necesita las dos de afinidad, que no tienen datos personales; no hay inicio de sesión ni sale ninguna cookie de otros sitios. La consulta directa del servidor usa un frasco de cookies nuevo, en memoria, por consulta: ahí solo intervienen las dos de afinidad. Ni el GET ni el POST de la vigencia siguen redirecciones (`redirect: "manual"`), y una redirección de la relatoría fuera del servicio se descarta.
- Para la vigencia, al servidor solo le sale hacia la extensión el número de cédula del abogado (el que consta en una página verificada del expediente, o el que corrija a mano quien revisa el borrador), y la extensión lo envía solo a esa página de la Rama Judicial; devuelve el PDF público del certificado. La relatoría no cambia: el mensaje sigue siendo `{tipo, id, url}` y funciona con la versión 1.0.0.
- El servidor recuerda la versión de cada extensión conectada. A una anterior a la 1.1.0 nunca le manda un pedido de vigencia (el borrador la muestra como desactualizada y ofrece subir el certificado a mano), así que nunca queda esperando una respuesta que no llegará.
- La consulta automática de vigencia está apagada por defecto (`apoderados.consulta`, `TUTELA2_CONSULTA_VIGENCIA`) hasta que la URNA y el área jurídica la aprueben por escrito. Encendida, las consultas salen de a una, con al menos 30 s entre una y otra, una pausa de 15 minutos si la Rama Judicial falla y como mucho tres intentos automáticos por cédula al día, y el resultado se guarda un día. Justo antes de cada pedido se vuelve a comprobar que algún caso todavía lo necesite: apagar la consulta, corregir la cédula, subir el certificado a mano o reiniciar el caso detiene también lo que ya estaba en cola. La consulta `directa` (desde el servidor) pasa por la misma lista de lo permitido antes de enviarse y no sigue ninguna redirección. Ningún registro, evento, ruta ni nombre de archivo contiene la cédula.
- Si la extensión no responde un pedido de la relatoría en 120 s (75 s para la vigencia, más que los 60 s en que la extensión aborta su propia descarga), el servidor cierra ese socket y los pedidos siguientes no esperan: quedan «no conectada» hasta que la extensión se reconecta sola.
- Pruebas: `node --test extension/pruebas/*.test.js` (Node 24; Jenkins las corre en la etapa del frontend).

## Pruebas

```bash
cd backend
uv run pytest                  # suite normal (excluye las de aceptación)
uv run pytest -m aceptacion    # sobre los casos reales
```

Para 53001 y 12001 la prueba de punta a punta también genera la comparación visual (primera página, primera página con cita y última, generado a la izquierda y referencia a la derecha) y la deja en `referencia/comparacion_visual/<caso>/` para revisión humana; requiere `soffice`, `pdftoppm` y `pdftotext`. Para un par cualquiera: `uv run python scripts/comparar_visual.py <fallo.docx> <referencia.pdf> <carpeta_salida>`.

Las pruebas de aceptación leen `referencia/casos` en la raíz del repo; esa carpeta contiene expedientes reales, no se versiona y, si no existe, las pruebas se omiten. Son lentas y usan OCR. Otras pruebas se omiten si no está `TUTELA2_DATOS` (carpeta con `datos/cc_sentencias.csv` y `relatoria/*.htm`). Ninguna prueba necesita red ni una caché previa: `tests/conftest.py` hace fallar toda prueba que intente una conexión no local (aunque el código trague el error) y las que corren el caso sintético piden la fixture `dataset_sintetico`, que siembra un dataset de la Corte sintético (`tests/corte_sintetica.py`) en una caché temporal vía `TUTELA2_CACHE_DIR`, de modo que pasan con `HOME` vacío y sin red. Las de `scripts/prueba_real.py` (`tests/test_prueba_real.py`) usan un SDK falso y no gastan tokens.

## Probar con el modelo real sin datos personales

`backend/scripts/caso_sintetico.py` genera un expediente de 1.ª instancia 100 % ficticio (9 PDF con nombres neutros `001.pdf` a `009.pdf`: acta de reparto, tutela, auto admisorio, contestación, fallo, impugnación con dos reparos, auto que concede, correo de notificación y acta de reparto de la impugnación) y lo corre de punta a punta. Nombres, cédulas, NIT, correos (`@ejemplo.test`) y hechos son inventados, así que se puede enviar a la API de Anthropic sin datos personales. Requiere `soffice` (LibreOffice) para convertir a PDF y `pdftotext`.

```bash
cd backend
uv run python scripts/caso_sintetico.py generar /tmp/caso_sintetico
uv run python scripts/caso_sintetico.py correr /tmp/caso_sintetico --proveedor fake

export ANTHROPIC_API_KEY=sk-ant-...
uv run python scripts/caso_sintetico.py correr /tmp/caso_sintetico --proveedor anthropic
```

`correr` arma `<carpeta>/insumos` y `config.json`, ejecuta `nuevo`, `iniciar` y `decidir` con una decisión por defecto (REVOCAR y AMPARAR con una orden ficticia, con formato de calificación) y muestra estado, alertas, faltantes y el árbol de salidas. Con `--decision decision.json` se usa otra decisión. Con `anthropic` el script exige `ANTHROPIC_API_KEY`, avisa de las llamadas y los tokens máximos antes de empezar y pide confirmación (`--si` la omite). Con `fake` se desactiva `verificar_relatoria`; con `anthropic` queda activa.

### Prueba real controlada: `scripts/prueba_real.py`

Mide con el modelo real los criterios de calidad de las citas, del caso concreto y del informe, con modelo y presupuesto acotados y solo sobre el caso sintético. A diferencia de `caso_sintetico.py correr --proveedor anthropic`, limita el gasto, rechaza otros modelos y evalúa criterios medibles en lugar de mostrar el resultado.

```bash
cd backend
uv run python scripts/prueba_real.py entrada [--texto]
uv run --env-file ../.local.env python scripts/prueba_real.py hasta-decision [--reiniciar]
uv run --env-file ../.local.env python scripts/prueba_real.py rehacer [--veces N] [--instruccion TEXTO]
uv run --env-file ../.local.env python scripts/prueba_real.py decidir [--decision decision.json]
uv run --env-file ../.local.env python scripts/prueba_real.py extremo-a-extremo [--reiniciar] [--decision decision.json]
uv run --env-file ../.local.env python scripts/prueba_real.py continuar
```

| Subcomando | Qué hace |
|---|---|
| `entrada` | No llama a ninguna API ni necesita clave. Corre el caso sintético con un cliente falso que registra lo que recibiría cada nodo e imprime, por nodo, el tamaño del `system` y del `user`, los tokens estimados y el peor caso por llamada en US$; `--texto` imprime el `system` y el `user` completos |
| `hasta-decision` | Prepara el caso en `--carpeta` (genera el sintético si falta y fija la configuración), hace la ingesta y corre `iniciar` hasta la pausa de decisión; evalúa los criterios de las consideraciones. `--reiniciar` descarta el hilo con llamadas ya pagadas (sin él, un caso ya iniciado se rechaza) |
| `rehacer` | Envía `rehacer_consideraciones` con `--instruccion` (hay una por defecto) `--veces` veces (1 por defecto) y se detiene antes si todos los criterios de las consideraciones pasan. Exige el estado `esperando_decision`; el tope es de 3 por caso |
| `decidir` | Envía la decisión de `--decision` (por defecto la del caso sintético) y evalúa el caso concreto y el informe. Exige `esperando_decision` |
| `extremo-a-extremo` | `hasta-decision` y, si queda esperando la decisión, `decidir` |
| `continuar` | Reanuda un caso que quedó a medias por un error |

Banderas comunes de los subcomandos de pago: `--carpeta` (por defecto `~/.cache/tutela2/prueba_real`), `--parada-suave` (US$5: acumulado a partir del cual no se inicia otro paso), `--aborto-duro` (US$15, que es también el máximo permitido; se exige `0 < parada suave <= aborto duro <= 15`) y `--salida` (ruta del reporte JSON; el `.md` queda al lado; por defecto `<carpeta>/reporte_<subcomando>.json`). El reporte trae el veredicto, el costo, los criterios, las citas de cada verificación con sus motivos y los pasos. Códigos de salida: 0 pasa, 1 falla o queda incompleto, 2 rechazo de seguridad o de uso, 3 parada suave, 4 aborto duro.

Seguridad:

- **Solo `claude-sonnet-5-5`.** Cualquier otro modelo se rechaza y los nombres que contienen `opus`, `fable` o `mythos` están prohibidos; también se comprueba el modelo que dice haber respondido. El script fuerza proveedor `anthropic`, `verificar_relatoria` activo, `fallbacks_default` apagado y Jev apagado, y exige `ANTHROPIC_API_KEY` en el entorno (sin ella sale con código 2).
- **Cliente vigilado.** Del SDK solo se permite `messages.stream`, sin fallbacks, betas, `extra_body` ni `extra_headers`. Antes de cada llamada se reserva su peor caso (entrada estimada por la cota de caracteres más `max_tokens` a la tarifa de salida de `PRECIOS`) y se aborta si superaría el aborto duro. Lo gastado se acumula entre invocaciones en `presupuesto.json` de la carpeta del caso; una llamada que quedó en vuelo se cuenta por su peor caso al retomar.
- **Solo el caso sintético.** La carpeta debe estar fuera del repositorio y no puede estar bajo una ruta `casos` ni `referencia`; si ya tiene contenido, debe ser un caso sintético generado por este script. Antes de pagar se comprueba que el radicado sea el ficticio, que los documentos sean los nueve sintéticos (`001.pdf` a `009.pdf`) y que cada uno contenga el nombre ficticio de la accionante.

**Nunca se usan expedientes reales con la API.** Ni `casos/` ni `referencia/` se envían a ningún proveedor (Acuerdo PCSJA24-12243, art. 8.6; ver Privacidad): el script lo hace cumplir por ruta y por contenido, y la regla vale también para cualquier otra prueba con modelo real.

## Limitaciones conocidas

- Todavía no hay `.dotx` del despacho: los `.docx` se generan con python-docx (Bookman Old Style 12 pt, formato de las generaciones A y B). Al abrirlos en una máquina sin esa fuente, Word la sustituye.
- Con el servidor fuera de Colombia, las citas se verifican contra el texto de la relatoría solo si la extensión está conectada desde un navegador abierto con conexión colombiana. Con el navegador cerrado, las páginas que no estén en la caché quedan sin verificar y sus citas, para revisar a mano. Lo mismo vale para el certificado de vigencia de los abogados cuando la consulta automática está encendida: sin la extensión 1.1.0 conectada, el certificado se sube a mano. La extensión se instala por ahora en modo de desarrollador, que algunas políticas de equipo (por ejemplo, en un PC del juzgado) bloquean.
- La verificación de citas solo cubre sentencias de la Corte Constitucional (T-, SU- y C-). Otras fuentes (Consejo de Estado, Corte Suprema, leyes) no se verifican; el código bloquea las menciones de sentencias fuera de los marcadores de cita verificada. Las sentencias con letra en el número (por ejemplo `T-539A/93`) se rechazan por no poder interpretarse.
- El OCR es opcional; sin él, las páginas escaneadas no llegan al modelo y solo dejan una alerta.
- El borrador no valora pruebas ni decide: el RESUELVE sale de la decisión del juez y el caso concreto desarrolla el eje que este escribe. Todo texto debe ser revisado y firmado por el servidor judicial.
- Los datos que la ingesta no extrae (juzgado de origen, vinculadas, impugnante, derechos invocados, decisión de primera instancia) los completa el modelo; en modo `fake` quedan marcados como faltantes.
- **Artículo del oficio y del numeral REMITIR (convención por confirmar con el despacho).** El oficio a la Corte Constitucional cita el artículo 31 del Decreto 2591 de 1991 (los 3 oficios de referencia lo citan) y el numeral REMITIR no cita artículo (igual que en 53001). Los 9 fallos de referencia no siguen una convención única al remitir: artículo 31 solo (12001, 40601), artículo 32 solo (37401, 45601, 49501), ambos (45301, 45901), ninguno (53001, 34601). Fuentes secundarias ubican «dentro de los diez días siguientes a la ejecutoria del fallo de segunda instancia, el juez remitirá el expediente a la Corte Constitucional» en el artículo 32 (la sentencia C-122 de 2018 lo transcribe); no se verificó en el texto primario. El código sigue la forma de los ejemplos y no se cambia hasta que el despacho confirme artículo 31 o 32; `test_oficio_fija_la_convencion_del_articulo_31` y `test_libres_notificar_remitir` fijan la forma actual.
- Un solo proceso, un solo usuario, sin autenticación: es un prototipo local en `127.0.0.1`.

## Privacidad

Los expedientes contienen datos personales. La carpeta `casos/` está en `.gitignore` y nunca debe subirse al repositorio; las pruebas leen los expedientes reales desde fuera del repo.

La extensión de consultas públicas hace solo dos consultas. Para la relatoría recibe del servidor URLs públicas de sentencias de la Corte Constitucional y solo descarga esas, sin ningún dato del expediente; eso no cambia. Para el certificado de vigencia de la tarjeta profesional recibe únicamente el número de cédula del abogado (el que consta en el expediente, o el que corrija a mano quien revisa el borrador) y lo envía solo a `https://vigenciaspublicas.ramajudicial.gov.co/Certificados.aspx`, con `ddlTipoDocumento=1` (cédula de ciudadanía); para que el GET y el POST lleguen al mismo servidor, el navegador envía a esa página las cookies que tenga de la Rama Judicial, aunque la consulta solo necesita las dos de afinidad que pone la propia página, que no tienen datos personales (no hay inicio de sesión ni sale ninguna cookie de otros sitios). Devuelve el PDF público del certificado y no recibe ni envía ningún otro dato del expediente. Esa consulta está apagada por defecto hasta que la URNA y el área jurídica la aprueben por escrito; mientras tanto, el certificado se sube a mano.

El Acuerdo PCSJA24-12243 de 2024 (Consejo Superior de la Judicatura) limita el uso de IA generativa en la Rama Judicial:

- **Art. 8.6:** no introducir datos personales, sensibles o confidenciales en herramientas de IA que se apropien de ellos, permitan compartirlos o los usen para reentrenar sus modelos. Antes de usar el proveedor `anthropic` con expedientes reales, el despacho debe confirmar que los términos de su cuenta excluyen entrenamiento y retención. La UI no ofrece `claude-fable-5-1`: exige retención de datos por 30 días y la API lo rechaza (400) en organizaciones con retención cero, salvo autorización expresa de Anthropic. Un despacho que cumpla el art. 8.6 con una cuenta sin retención no puede usarlo. Con el proveedor `gemini`, una clave del nivel gratuito permite que Google use lo enviado para mejorar sus productos, con revisión humana; con expedientes reales solo sirve una clave de un proyecto de Google Cloud con facturación activa, y las llamadas van con `store: false`.
- **Art. 10:** informar el uso de IA generativa (herramienta, modelo, proveedor, fecha, términos aceptados, para qué se usó y los prompts). Cada caso genera `declaracion_ia.docx` con el modelo, las fechas y el hash de las instrucciones de cada grupo de llamadas (por nodo, proveedor, modelo y prompt, con su conteo), las instrucciones transcritas en un anexo y el origen (plantilla, IA o humano) de cada sección; la constancia del servidor judicial queda pendiente de su confirmación.
