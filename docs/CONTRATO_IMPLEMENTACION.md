> Nota: el flujo vigente (primera instancia a segunda) está en `docs/superpowers/specs/2026-11-02-tutela2-primera-a-segunda-design.md`; este documento es el antecedente.

# Contrato de implementación del prototipo (v0.1)

Este archivo es la fuente de verdad compartida por todos los módulos. El diseño completo está en `docs/diseno-tutela-2a-instancia.md`.

## Reglas generales

- **Backend:** Python 3.12 + `uv`. Se ejecuta con `cd backend && uv run ...`. Las dependencias están en `backend/pyproject.toml`; si hace falta una nueva, se agrega con `uv add`.
- **Modelos y configuración:** ya existen en `backend/tutela2/models.py` y `backend/tutela2/config.py`. **No se cambian sus campos existentes.** Si falta algo, se agregan campos opcionales y nada más.
- **Comentarios:** solo los estrictamente necesarios.
- **Datos del estado:** el grafo guarda solo dicts y listas JSON (`model_dump(mode="json")`) y reconstruye los modelos Pydantic en cada nodo con `Model.model_validate`.
- **Idioma:** texto de usuario y mensajes de error en español.
- **Tests:** con pytest, en `backend/tests/`. Los tests no deben depender de red: lo que use HTTP se prueba con fixtures o con caché local. Los expedientes reales de ejemplo **no se copian al repo**; se leen desde la variable `TUTELA2_EJEMPLOS`, que apunta a `/tmp/claude-1000/-home-sebastian-versioned-code-atomatizacion-legal/ded163ec-ef84-42dc-8161-08f30a500a94/scratchpad/ejemplos_drive`. Si la variable no existe, el test hace `skip`.

## Carpeta de un caso (`casos/<caso_id>/`)

```
insumos/        PDFs (y .docx/.txt) subidos; se conservan las subcarpetas (01PrimeraInstancia/..., 02SegundaInstancia/...)
config.json     Config (tutela2.config); si falta, se usan los valores por defecto
caso.json       Ingesta serializada (la escribe `nuevo`)
hilo.sqlite     checkpointer de LangGraph; thread_id = caso_id
decision.json   última decisión enviada por la UI
salidas/        AutoAsume.docx, requerimiento.docx, previo.docx, fallo.docx, informe_verificacion.docx, declaracion_ia.docx
```

## Módulos y firmas públicas

### `tutela2/ingest.py` (determinista)

- `ingerir(caso_dir: Path, cfg: Config) -> Ingesta`
  - Recorre `insumos/` de forma recursiva.
  - Extrae el texto **página por página**. Primero intenta `pdftotext -layout -f n -l n` si el binario existe; si no, usa pypdf.
  - Una página con menos de 30 caracteres queda como `sin_texto=True`. Si `cfg.ocr` es verdadero y hay tesseract y el extra `ocr` disponible, se le pasa OCR en `spa` y se marca `ocr=True`.
  - Cada página sin texto y sin OCR genera una alerta.
- `instancia`: es `"2a"` si la ruta contiene `Segunda` o empieza por `02`; si no, `"1a"`.
- `rol`: se clasifica por el nombre del archivo, sin tildes y en minúsculas.

  | El nombre contiene | Rol |
  |---|---|
  | `actareparto` / `acta reparto` | `acta_reparto_2a` si la instancia es 2a o el nombre dice `impugnacion`/`segunda`; si no, `acta_reparto_1a` |
  | `escritotutela` | `escrito_tutela` |
  | `admi`, `avoca` | `auto_admisorio` |
  | `vincula` (y no `notifica`) | `auto_vinculacion` |
  | `respuesta`, `contestacion` | `contestacion` |
  | `fallotutela` en instancia 1a | `fallo_a_quo` |
  | `impugnacion` / `impugnación` | `auto_concede_impugnacion` si además dice `concede`; `notificacion` si dice `notifica`; si no, `impugnacion` |
  | `notifica`, `notificacion` | `notificacion` |
  | `correo`, `ingreso`, `envio`, `constancia`, `remision` | `correo` |
  | `memorial` | `memorial` |
  | `indice` | `indice` |

  Además, los archivos de la instancia 2a que son productos del despacho (`autoasume`, `fallosegunda`, `tutelasegunda`, `formatocalif`/`formatocalidad`, `notificafallo`, `enviacalific`/`enviaformato`, `compulsa`) llevan el rol `producto_despacho` y **se excluyen** del insumo.
  - Para los correos que en realidad traen la impugnación (por ejemplo, `CorreoImpugnacion`), manda la regla de `impugnacion` cuando el nombre la contiene.
- `cuis`: todos los números de 23 dígitos encontrados. Admite espacios o guiones entre grupos; se normalizan quitándolos.
  - El caso se identifica por el CUI más frecuente en el acta de reparto de 2a. Sin esa acta, se usa el más frecuente en general.
  - Los primeros 21 dígitos deben coincidir con los del caso. Un documento cuyos CUIs no coinciden ninguno se va a `docs_ajenos`, salvo que su texto nombre al accionante, a la accionada del acta de reparto o al juzgado de primera instancia: entonces va a `docs_revisar` («para revisar»). Los roles obligatorios y los documentos con rol fijado por el usuario (`rol_origen == "usuario"`) nunca pasan a ninguna de las dos listas; confirmar un documento para revisar es reenviar su rol por `reaplicar`.
- **Ruido**: se marcan `ruido=True` con su `motivo_ruido`:
  - las páginas o documentos que son mayoritariamente "certificado de existencia y representación legal"; en ese caso se marcan las páginas y el documento solo si más del 80 % de su texto es eso;
  - los duplicados exactos por sha256.
- **Faltantes**: roles obligatorios: `acta_reparto_2a`, `escrito_tutela`, `auto_admisorio`, `fallo_a_quo`, `impugnacion`, `auto_concede_impugnacion`. Cada rol ausente se agrega a `faltantes`.
- **Metadatos**: se extraen con regex. CUI 1a y 2a: el sufijo 00 o 01 son los dos últimos dígitos. Fechas en letras o cifras de los autos y actas, normalizadas a ISO cuando se pueda. El accionante y la accionada salen de las líneas "Accionante:" / "Accionado:" / "Demandado:" del acta de reparto de 2a. Lo que no se pueda extraer queda en `None`, y lo completa el LLM.
- `texto_para_llm(ing: Ingesta, roles: set[str] | None = None, max_chars: int) -> str`: concatena los documentos que no son ruido ni ajenos (los de `docs_revisar` sí van, con la línea `AVISO_REVISAR` antes del texto). Cada documento va con su encabezado `### DOC <doc_id> | <rol> | <nombre>`, y cada página con `[p. N]`. Si un documento supera `max_chars`, se trunca con la marca `[... TRUNCADO ...]` y se agrega una alerta.
- `doc_id`: `"{instancia}-{indice:03d}"`, en orden alfabético de ruta.

### `tutela2/citas.py` (determinista + HTTP con caché)

- `normalizar_sentencia(s: str) -> tuple[tipo, numero, anio4] | None`: acepta `T-048/10`, `T-048 de 2010`, `SU-082/95`, `SU082-95`, `C 321 de 2022`.
- `clave_dataset(tipo, numero, anio) -> str`: formato `T-048/10`, con número de 3 dígitos y año de 2 dígitos.
- `cargar_dataset(cfg) -> dict[str, dict]`: descarga `cfg.dataset_csv_url` a `cache_dir/cc_sentencias.csv` si no existe o tiene más de 30 días. Si no hay red y existe la caché, la usa. Si no hay ninguna de las dos, levanta un error claro. Para los tests se puede copiar `/tmp/claude-1000/-home-sebastian-versioned-code-atomatizacion-legal/ded163ec-ef84-42dc-8161-08f30a500a94/scratchpad/datos/cc_sentencias.csv` a una carpeta temporal.
- `url_relatoria(tipo, numero, anio) -> str`: patrones verificados:
  - `https://www.corteconstitucional.gov.co/relatoria/{anio}/T-{nnn}-{aa}.htm`
  - `.../C-{nnn}-{aa}.htm`
  - `.../SU{nnn}-{aa}.htm` (SU sin guion)
- `texto_relatoria(url, cfg) -> str | None`:
  - usa caché en `cache_dir/relatoria/` y `urllib` con un User-Agent de navegador;
  - una respuesta de menos de 20.000 bytes es soft-404 y devuelve `None`;
  - decodifica en utf-8 y, si falla, en windows-1252; quita el HTML y normaliza.
- `normalizar_texto(s) -> str`: NFKD sin diacríticos, minúsculas, elimina `(...)`, `[...]` y `…`, reemplaza todo lo que no sea `[a-z0-9ñ]` por un espacio y colapsa los espacios.
- `cobertura(cita, texto_norm, n=cfg.ngram) -> float | None`: fracción de los n-gramas de la cita que aparecen en el texto, o `0.0` si un grupo entre paréntesis o corchetes de la cita («(ii)», «[sic]») no aparece con su contexto en la fuente (regla de incisos, estricta a propósito).
- `medir_cobertura(cita, texto_norm, n=cfg.ngram) -> MedidaCobertura | None`: lo mismo con las dos señales por separado: `valor` (el de `cobertura`), `ngramas` (la fracción real de n-gramas, sin el rechazo por el inciso), `causa` (`parentesis` o `None`) y `detalle` (el motivo legible). `verificar_citas` guarda en `CitaVerificada.cobertura` la fracción real de n-gramas y, cuando el rechazo es por el inciso, el primer motivo dice «El 75% del texto citado aparece literalmente en la sentencia…» seguido del motivo del paréntesis, en lugar de «Solo el 0%… no se localizó» (#123). El estado sigue siendo `rechazada`: solo cambia lo que se muestra. «No se localizó» queda para cuando la cobertura real también es baja.
- `verificar_citas(citas: list[CitaPropuesta], cfg, dataset) -> list[CitaVerificada]`:
  - comprueba existencia, M.P. y fecha en el dataset, la página por contenido, la cobertura y la sección de la relatoría en que está el pasaje (`separar_secciones`: mayoría, votos separados, notas y anexos), y aplica las reglas de longitud mínima (`cfg.min_palabras_cita`) y de texto normativo (4-gramas contra `assets/normas_citables.json`, con umbral `cfg.cobertura_ok`);
  - `estado`: `ok` si cobertura ≥ `cobertura_ok`; `alerta` si está entre `cobertura_alerta` y `cobertura_ok`, o si el pasaje no se puede atribuir a la mayoría (`seccion` `desconocida`); `rechazada` si es menor, si la sentencia no existe, si la página no se encontró, si la cita tiene menos de `min_palabras_cita` palabras, si reproduce texto normativo o si el pasaje solo aparece en un voto separado (`seccion` `salvamento`);
  - `CitaVerificada` lleva `n_palabras` y `seccion` (`mayoria`, `salvamento` o `desconocida`; `None` si el pasaje no se llegó a ubicar, por ejemplo sin verificar la relatoría);
  - si `cfg.verificar_relatoria` es falso, solo se comprueba la existencia en el dataset y el estado queda en `alerta`, salvo que la longitud o el texto normativo la rechacen;
  - los `motivos` van en español y son legibles; cuando una regla rechaza la cita, el último motivo enuncia la regla (`regla_de_citas(cfg)`) y no solo porcentajes.
- `sentencias_en_texto(texto) -> set[str]`: claves de dataset de toda mención T-, SU- o C- con año que aparezca en el texto. Un «año» de cuatro cifras con ceros a la izquierda («T-2026-0123», el radicado de un trámite) no es un año ni una sentencia (#153); cualquier otro año se lee como tal.
- `formatear_referencia(cv: CitaVerificada) -> str`: `"Sentencia T-200 de 2022, con ponencia del Magistrado José Fernando Reyes Cuartas"`. El género sale de una lista corta de nombres femeninos frecuentes (Gloria, Diana, Clara, María, Cristina, Natalia, Paola) y por defecto es "Magistrado". Si no hay M.P., se omite la parte de la ponencia.

### `tutela2/lint.py` (determinista)

Cada función devuelve una lista de mensajes en español; si está vacía, todo está bien. Cada mensaje empieza por `BLOQUEA:` o `ALERTA:`.

- `lint_prosa(texto, campo, permitir_listas=False)`: viñetas (`-`, `•`, `*`, `1.` al inicio de una línea), encabezados markdown, `**` y rótulos como "Argumento del despacho:", "Hechos:", "Nota:", "TODO" (#154). También:
  - énfasis markdown con `*texto*` o `_texto_` y formato de bloque (citas con `>`, líneas divisorias `---`, tablas con `|`): `BLOQUEA`;
  - títulos de sección en texto plano, que la plantilla ya pone y el modelo suele repetir: una línea corta (hasta `MAX_PALABRAS_TITULO` palabras) sin punto final, antes de un párrafo, que sea toda en mayúsculas («ANTECEDENTES») o lleve numeración romana («II. ANTECEDENTES DEL CASO») es un título probable y `BLOQUEA`; una línea corta con mayúscula inicial, sola entre dos párrafos («Sobre la inmediatez») es un título posible y solo `ALERTA`, porque también puede ser una frase corta legítima. La última línea del texto nunca cuenta como título (no precede a nada).
- `anclas_literales(apertura: AperturaLLM, ing: Ingesta)`: cada `cita_literal` de la cronología y de los reparos debe aparecer en el texto normalizado de su `doc_id`, con cobertura de 6-gramas ≥ 0,8. Si no, es `BLOQUEA`.
- `datos_ajenos(texto, ing: Ingesta)`: cada radicado de 23 dígitos, número de 6 o más dígitos (cédula, NIT, cifra) y fecha que aparece en la prosa debe existir en los documentos del caso o en sus metadatos. Si no, es `BLOQUEA`. Lee con los normalizadores compartidos de `tutela2/lectura.py`:
  - **Fechas** (#90, #91): una sola lectura de fechas para los documentos y para el texto del modelo, así que la misma fecha escrita de cualquier forma coincide: numérica (`05/10/2026`, `05-10-26`), ISO con guiones, barras o puntos, con el mes en nombre o abreviatura («5 de octubre de 2026», «octubre 5, 2026», «05-oct-2026», «5 de Octubre/2026»), con el día en letras («treinta y uno», «primero»; con el número entre paréntesis o sin él) y con el año en cifras, en letras o entre paréntesis («dos mil veintiséis (2026)»). Una fecha escrita en letras ya no se salta la guardia: «treinta de octubre de 2026» bloquea si el expediente no la trae.
  - **Normas** (#92): una referencia a una norma («Decreto 2591 del 19 de noviembre de 1991», «Resolución 2481 del 24 de diciembre de 2020») no es un dato del caso: su número y su fecha se descartan del texto del modelo, salvo las normas que pueden ser un acto del caso (`normas_del_caso` de los documentos): toda resolución, acuerdo o circular que los documentos citen (mismo tipo y número, sea cual sea la forma en que escriban la fecha o aunque no la traigan) y toda norma, de cualquier tipo, que los documentos fechen por completo («Resolución 0452 del 05/10/2026», «Decreto 0452 de octubre 5 de 2026»). La fecha de esas normas en el texto del modelo sí se compara con los documentos. Una ley o un decreto que los documentos citan solo por su número o su año («Decreto 2591 de 1991») no entra: su fecha es de la norma. Trade-off aceptado: si los documentos citan una resolución solo por su año («Resolución 2481 de 2020») y el modelo añade el día y el mes, bloquea (el modelo debe repetir la forma del expediente o citarla solo por su año); y si los documentos citan un decreto solo por el año y el modelo inventa otro día, no se detecta.
  - **Cifras** (#150): el apóstrofo de miles («$1'800.000», «1'020.304.050») se lee como los puntos de miles. El mensaje distingue una cifra en pesos («La cifra $1.100.000 que aparece en el texto no figura en ningún documento del caso; use las cifras del expediente tal cual, sin recalcularlas, o suprímala.») de un identificador («El número N (cédula, NIT u otro identificador de 6 o más dígitos)…»). Un monto escrito en letras en el expediente («un millón de pesos») respalda la cifra en números del modelo.
- `guardia_p3(consideraciones: ConsideracionesLLM, metadatos: Metadatos)`: el nombre del accionante, de las accionadas, de las vinculadas y los CUIs no pueden aparecer en las consideraciones (comparación normalizada; nombres de 2 palabras o más, con «y» opcional entre ellas: `patron_de_nombre`). Si aparecen, es `BLOQUEA`, y el mensaje cita la oración que lo causa. Excepción (#151, decisión del dueño del producto): una entidad pública de rango nacional o constitucional (`es_institucion_nacional`: Superintendencia Nacional de Salud, Fiscalía General de la Nación, Corte Suprema de Justicia, Defensoría del Pueblo, Procuraduría General de la Nación, Registraduría Nacional del Estado Civil, ministerios, etc.) puede nombrarse por su nombre oficial como institución en abstracto; solo bloquea si la oración identifica a la parte concreta del caso (una marca de parte —«accionada», «vinculada», «demandada», «accionante», «peticionario»— a tres palabras antes o cuatro después del nombre, o una marca del caso en la misma oración: «el presente caso», «este asunto», «el caso concreto», «el expediente») y siempre bloquean las personas naturales y las entidades que no son de ese rango (una Secretaría de Salud, una EPS, una IPS).
- `subconjunto_citas(caso: CasoConcretoLLM, citas: list[CitaVerificada])`:
  - los marcadores `[[CITA:id]]` deben existir y estar en estado `ok` o `alerta`;
  - toda mención de T-, SU- o C- fuera de marcador debe estar entre las sentencias verificadas; una sigla sin año («la T-300») es `BLOQUEA` salvo que sea un código y no una sentencia (#153): un código de varios segmentos («T-2026-00123») nunca se lee como sentencia, y con `ing` la misma sigla que aparece en los documentos del expediente sin presentarse como sentencia (un código de formulario o de diagnóstico: «diagnóstico C-349») tampoco; el texto del modelo que presenta la sigla como una sentencia («la sentencia C-349», «según la C-349», «la Corte Constitucional, en la C-349») sigue bloqueando aunque el expediente traiga un código con ese número, y la sigla que el propio expediente presenta como sentencia («sentencia», «providencia», «fallo», «jurisprudencia» o «la» antes) tampoco cuenta como código;
  - si no se cumple, es `BLOQUEA`.
- `cita_verificada_en_caso(caso, citas, permitir_alerta)`: al menos un párrafo lleva el marcador de una cita `ok` (también `alerta` si `permitir_alerta`, que es el caso sin `verificar_relatoria`); si no, `BLOQUEA`. Si no hay ninguna cita utilizable, solo `ALERTA`.
- `pasajes_entre_comillas(caso, ing, citas)`: un pasaje entre comillas de 6 palabras o más que no consta en el expediente ni en la decisión (con cobertura de 6-gramas < 0,8) es `BLOQUEA`; si reproduce el texto de una cita, el mensaje indica usar su marcador.
- `marcadores_consideraciones(cons: ConsideracionesLLM)`: cada marcador corresponde a una cita, cada cita se usa y no hay sentencias sueltas fuera de marcador.
- `minimo_citas_ok(citas, minimo, min_palabras)`: `BLOQUEA` si hay menos de `minimo` citas `ok` (las `alerta` y las rechazadas no cuentan; el mensaje trae la regla y el conteo); con `minimo` 0, la falta de citas `ok` es `ALERTA`. El grafo solo la llama con `verificar_relatoria`.
- `jurisprudencia_sin_cita(texto, campo)`: `ALERTA` por cada oración que atribuye una regla a «la jurisprudencia» sin `[[CITA:id]]` en la misma oración.
- `plazos_en_caso(caso, decision)`: `ALERTA` si el caso concreto no menciona el plazo de una orden `ORDENAR` con plazo propio.
- `coherencia_decision(caso: CasoConcretoLLM, decision: Decision)`: la conclusión debe contener la raíz del resultado (`confirm`, `revoc`, `modific`) y de la sustitutiva (`ampar`/`tutel`, las formas conjugadas de `negar`, `improcedent` y, para la carencia actual de objeto, el tipo decidido: ver abajo). Si no, es `BLOQUEA`, y el mensaje enumera las formas admitidas completas. También es `BLOQUEA` anunciar otro resultado u otra sustitutiva distintos de los decididos, en futuro/condicional o, con las condiciones de abajo, en infinitivo; el mensaje indica la fórmula decidida. Con `MODIFICAR` no cuentan `confirmar` ni `revocar` (se confirma una parte y se revoca otra); bajo `AMPARAR`, negar una pretensión accesoria («se negará el tratamiento integral») o un derecho marcado «Niega» es una negación parcial y no contradice, mientras que negar el amparo mismo («se negará el amparo», «la tutela», «las pretensiones de la acción») sigue siendo `BLOQUEA`. Lo que se niega se decide por su núcleo: «amparo», «tutela», «acción», «protección» o «derecho» (en singular o plural); «pretensión», «solicitud», «petición»… si no las sigue ni «de»/«del» + algo que no sea el amparo, la tutela, la acción, la protección, el accionante, el actor, el demandante o el peticionario, ni un adjetivo como «accesoria» o «adicional»; o «lo solicitado»… Entre el determinante y el núcleo caben hasta tres palabras sueltas que no sean un nexo (preposición, conjunción o relativo: «de», «en», «y», «pues», «cuando», «cuyo»…) ni «se», «le», «les»: adjetivos, participios, adverbios y cuantificadores como «citado», «presente», «ahora», «solo», «cualquier», «tal». Los determinantes («el», «este», «dicho», «todo», «la totalidad de», los adverbios en «-mente», «también», «además»…) no cuentan, y pueden ir antes y después de esas palabras. Si tras ellas viene el núcleo, se niega el amparo mismo y es `BLOQUEA`: «se negará el citado amparo», «la presente acción de tutela», «cualquier tutela», «ahora el amparo», «solo el citado referido amparo» e «íntegramente el amparo». El complemento que sigue a «de»/«del» tras «pretensión», «solicitud» o «petición» se lee con la misma regla de determinantes y palabras sueltas (y el núcleo, en singular o plural): «se negarán las pretensiones de la presente acción», «de esta acción», «de la citada acción», «del presente amparo» y «de las accionantes» son `BLOQUEA`, y «la solicitud de la citada exoneración de copagos» o «de la presente medida provisional» son una pretensión accesoria. Si no hay núcleo («se negará el citado tratamiento integral», «las pretensiones accesorias») o antes del núcleo hay un nexo («el tratamiento integral de la tutela»), es una pretensión accesoria. Falsos negativos conocidos, porque el núcleo es una lista cerrada, las palabras sueltas tienen tope y solo se mira lo que sigue al verbo: bajo `AMPARAR` se toman como negación parcial «se negarán las pretensiones de la demanda», «se negará la salvaguarda», «se negará el mínimo vital» (sin marcarlo «Niega»), «se negará el recurso de amparo», «se negará lo anteriormente solicitado», «se negará todo», «se negarán las pretensiones de la señora X», «de la madre», «del tutelante» o «del agenciado» (la parte nombrada con algo que no es «accionante», «actor», «demandante» ni «peticionario»; «de la parte accionante» sí es `BLOQUEA`), «se negará el tratamiento integral y el amparo» y una frase con más de tres palabras sueltas antes del núcleo. Limitación conocida: «se negará el amparo respecto del tratamiento integral» sigue siendo `BLOQUEA` salvo que el juez haya marcado un derecho «Niega».
  - **Tipo de carencia (#89).** Para `CARENCIA_HECHO_SUPERADO`, `CARENCIA_DANO_CONSUMADO` y `CARENCIA_SOBREVINIENTE` la raíz común «carencia» ya no basta: la conclusión debe nombrar el tipo decidido (`hechos? (ya )?superados?`, `daños? (ya )?consumados?`, `sobrevinient`/`sobrevenid`: se admiten el plural, «dano» sin tilde y «situación sobrevenida», que nombran el mismo tipo). Sin el tipo es `BLOQUEA` (decisión del dueño, con reintento), y el mensaje da la fórmula completa del prompt. El anuncio de otro tipo («declarar(á) la carencia actual de objeto por hecho superado» cuando se decidió daño consumado) solo cuenta si entre «la carencia» y el tipo no hay más que palabras de la fórmula (lista cerrada: «actual», «de», «objeto», «por», «al configurarse un», «ante un»…, y comas): «…por situación sobreviniente, distinta del hecho superado», «…y no por hecho superado» o «…que, a diferencia del hecho superado, …» no declaran el hecho superado, ni en futuro ni en infinitivo. Falsos negativos aceptados, también en futuro (main sí bloqueaba algunos): el otro tipo tras una palabra que no es de la fórmula («en el presente caso», «en este caso», «jurídico», «como consecuencia de un», «de manera que se configura un», «por cuanto se configuró un»…: «…la carencia actual de objeto en el presente caso por daño consumado, a diferencia del hecho superado» no se detecta cuando se decidió el hecho superado) y el otro tipo coordinado con el decidido («por daño consumado y por hecho superado», «, y por», «y», «, así como por», «o por», «y también por»: el que se declara es el primero). Es deliberado: ensanchar el hueco con esas palabras devolvería el falso `BLOQUEA` de main en «…por situación sobreviniente, distinta del hecho superado». Sin la fórmula o con otra grafía que no sea una de las admitidas («hecho plenamente superado», «consumación del daño», «superación del hecho», «sobreviniencia») la carencia sin tipo bloquea, con la fórmula a escribir en el mensaje.
  - **Infinitivo (#89): cuándo lo anuncia el Despacho.** No se buscan terceros: el infinitivo se examina solo cuando cada parte de la oración es de una forma cerrada que deja sin ambigüedad que el anuncio es del Despacho.
    - (a) La apertura —todo lo que va del comienzo de la oración (tras «.», «;», «!» o «?»; los dos puntos no abren oración) al disparador— es, entera, conectivos de conclusión de una lista cerrada («por lo expuesto», «en consecuencia», «así las cosas», «en el caso concreto», «a juicio del Despacho»…) seguidos de: un impersonal («corresponde», «procede», «se impone», «hay que», «se debe», «es necesario», «resulta procedente», «lo procedente es»…); el dativo del Despacho («a este Despacho le corresponde»); el Despacho como sujeto («el Despacho», «este Juzgado», «la Sala», «esta judicatura»…) con «decide/resuelve/dispone», con «debe/deberá/ha de/habrá de/procederá a» o con «considera/estima/advierte… que» + impersonal o modal (tras ese «que» caben incisos de la misma lista y «a su juicio», «en su sentir»); una oración impersonal con «que» («es claro que», «se concluye que») + impersonal; o un modal sin sujeto al comenzar la conclusión o tras un conectivo de conclusión («Por lo expuesto, debe…»). Cualquier otra palabra antes del disparador (un tercero, un dativo, una atribución, un «que» de otro, un «y que» coordinado, una subordinada, una negación) deja la oración sin examinar.
    - (b) El infinitivo sigue al disparador (tras un conectivo o «al Despacho») o va coordinado («y», «, », «y, en su lugar,», «, además,»…) con otros infinitivos de decisión que lo siguen; entre ellos solo hay sus complementos, sin puntuación ni palabras que abran otra cláusula (relativos, subordinantes, negaciones, otros verbos, «se», «le»), dentro de los 600 caracteres que siguen al disparador. Una disyunción («confirmar o revocar») no anuncia nada.
    - (c) El resto de la oración no atribuye nada a nadie («según», «a juicio de», «como lo pide», «sostiene», «…, para la EPS.»…), no lo vuelve condicional («si», «salvo», «cuando»…) y no es una pregunta.
    - (d) Tras un «;», las cláusulas anteriores de la oración cumplen (a) y (c); y si una oración anterior de la conclusión tiene una marca de atribución o un verbo de decir u opinar («según», «sostiene», «considera»…, aunque sea del propio Despacho), solo cuenta el anuncio que nombra al Despacho (como sujeto o dativo).
    - (e) «Confirmar» y «revocar» recaen sobre una decisión judicial o no llevan objeto, y no son «confirmar que…». El objeto se reconoce con una forma cerrada: el sustantivo («fallo», «sentencia», «decisión», «providencia», «auto», «determinación», «numeral»…) y, justo después, el fin de la oración, una coma, un «y» o un complemento de la lista que lo hace del a quo o del Despacho («de primera instancia», «del a quo», «del Juzgado…», «de este Despacho», «proferida por el Juzgado…», «impugnada», «apelada», «recurrida», «en su integridad», «en lo demás», «segundo»…). Cualquier otra cosa tras el sustantivo (un adjetivo, un relativo, una fecha o un «de» con otro: «la decisión médica de operar», «la decisión anterior de la EPS», «la decisión que ordenó la cirugía», «el auto de medidas provisionales», «la decisión de la EPS») no se examina, porque «decisión» y «auto» pueden ser de otro y la lista de lo que no es del Despacho no se acababa.
    - (f) Negar, declarar improcedente o declarar la carencia solo cuentan enteros, porque en parte pueden convivir con la sustitutiva decidida y la decisión no tiene dónde expresar una improcedencia o una carencia parciales. Que son enteros se reconoce con una forma cerrada y no con las palabras que acotan (una lista de ellas dejaba pasar la que no traía: «en el suministro de», «del reembolso», «con el medicamento», «como mecanismo transitorio»…). Negar o declarar improcedente cuentan si lo que sigue directamente es el amparo mismo («el amparo», «la tutela», «la acción», «la protección», «las pretensiones de la acción», «lo solicitado»; no «el tratamiento integral», «la solicitud de reembolso», «, en cambio, el tratamiento integral», «las pretensiones adicionales» ni «el derecho al mínimo vital»), con una lista cerrada también entre el verbo y el núcleo (artículos, demostrativos, «presente», «citado», «referido»…, y cuantificadores o adverbios de la totalidad: «toda», «totalmente», «en su totalidad»: un adverbio que restringe, como «parcialmente», «solo», «únicamente» o «exclusivamente», u otra palabra deja el objeto sin examinar, porque «negar parcialmente el amparo» no contradice AMPARAR), y los tres (también la carencia, tras su tipo), si después solo viene el fin de la oración (con «de tutela» tras «la acción») o una cola de lista cerrada que no acota nada («solicitado», «invocado»… «por la accionante», «por las razones expuestas (en la parte motiva)», «por/conforme a lo expuesto», «en el presente caso», «en esta instancia» y los motivos de improcedencia de la acción entera: «por subsidiariedad», «por inmediatez», «por temeridad», «por cosa juzgada», «por falta de legitimación (en la causa) (por activa/pasiva)»). Tras el fin o la cola puede seguir lo que ya no es parte del anuncio: un enlace con otro infinitivo («y ordenar a la EPS…», «, y, en consecuencia, archivar…»), un gerundio de orden («, ordenando a la EPS…») o la razón («, toda vez que…», «ya que», «porque», «pues», «dado que», «puesto que»). Cualquier otra cosa tras el anuncio lo deja sin examinar. Amparar contradice cualquier otra sustitutiva aunque sea en parte. Cada oración se mira una vez y la cadena tiene tope, así que el coste es lineal en el largo del texto.
  - **Falsos negativos aceptados del infinitivo.** Lo que no cumple (a)-(f) no se examina, aunque sea del Despacho: un disparador que no abre la oración («Corresponde revocar…, y, por lo expuesto, corresponde confirmar…»), una subordinada o un delimitador antes del disparador («Como el a quo negó…, corresponde…», «Dado que…, se debe…», «En cuanto al derecho a la salud, corresponde…», «En lo demás, corresponde confirmar…», «Cuando hay temeridad, procede negar…»), los incisos provisionales («en principio», «de entrada», «por lo visto»), el «que» del Despacho seguido de otro «que» coordinado («El Despacho considera que A y que procede…»), el Despacho con una aposición («La Sala, por mayoría, entiende…»), las formas con «-se» («debe revocarse»), un clítico sin objeto («corresponde confirmarlo»), lo que sigue a «ordenando a…» o a otro verbo, el anuncio que no nombra al Despacho después de una oración con una marca de atribución o un verbo de decir u opinar, lo que sigue a un anuncio de negar, de declarar improcedente o de declarar la carencia y no es el fin ni una cola ni un enlace de (f) («negar el amparo de la señora Pérez» —podría ser una de varias accionantes—, «negar el amparo transitorio», «negar el amparo, que no se probó», «negar el amparo y el tratamiento integral», «declarar improcedente la acción de tutela por la falta de pago», «declarar la carencia actual de objeto por hecho superado en el suministro de pañales», «negar además el amparo», «negar cualquier amparo», «declarar improcedente la presente y citada acción»; tampoco «por cuanto», «en tanto» ni «por lo que», que pueden acotar: «por cuanto respecta a…»), la atribución tras el anuncio (cualquier oración con «concepto», «argumentos», «posición», «tesis», «criterio», «explicó», «según», «como lo…», «a juicio de»…: «negar el amparo, por los argumentos expuestos», «…, con base en el concepto médico», «…, teniendo en cuenta la posición de la EPS», «…, de acuerdo con la tesis de la Corte», «…, a juicio de este Despacho»; lo detalla `_ATRIBUCION`) y un relativo o un adjetivo tras el objeto de «confirmar» o «revocar» («confirmar la sentencia que negó el amparo»; «confirmar la sentencia de fecha 3 de mayo de 2023»). Es deliberado: un falso `BLOQUEA` detiene el borrador del juez, y `main` no examinaba el infinitivo.
- `cobertura_reparos(parrafos_reparo_ids, reparos, decision=None)`: cada reparo que no esté `ABSORBIDO` aparece en algún párrafo o bloque. Si no, es `ALERTA`.
- `extension(texto, rango, campo)` → `ALERTA`.
- `duplicados(parrafos, umbral, contencion=None, etiquetas=None, grupos=None)`: Jaccard de conjuntos de palabras. Por encima del umbral es `ALERTA`. Un solo aviso por cada conjunto de textos casi idénticos (si A, B y C se parecen, es «Los párrafos 1, 2 y 3 son casi idénticos (similitud entre 77% y 83%)»), no uno por pareja (#93). Con `etiquetas` el aviso nombra de dónde sale cada texto («La contestación de El Hospital… y la contestación de La Superintendencia… son casi idénticos»); con `grupos`, los textos de un mismo grupo no se comparan entre sí. `duplicados_apertura` etiqueta los antecedentes, la sentencia impugnada, la impugnación y cada contestación, y agrupa las contestaciones de entidades que guardaron silencio (`silencio=True`), que se parecen por diseño; una contestación con texto propio sí se compara con las demás. `duplicados_consideraciones` etiqueta la procedibilidad y los bloques.
- `duplicados_caso(caso, umbral)`: compara problema jurídico, párrafos y conclusión por Jaccard y por contención de trigramas (|A∩B| / mínimo, desde 0,6). Un par casi idéntico es `ALERTA`, salvo la conclusión frente al último párrafo, que es `BLOQUEA`: la conclusión va solo en `conclusion`.
- `residuos(texto)`: párrafos de menos de 40 palabras que empiezan con un infinitivo terminado en `ar`, `er` o `ir`, más `Borrador`, `[`, `TODO`. Es `ALERTA`.
- `contar_palabras(texto) -> int`.

### `tutela2/render.py` (python-docx; todavía no hay .dotx del despacho)

- **Formato común:**
  - fuente Bookman Old Style 12 pt;
  - página de 21,6 × 33,0 cm (oficio) en la Gen A y de 21,1 × 34,1 cm en la Gen B;
  - márgenes de 2,5 cm;
  - títulos de sección en negrita y centrados, con numeración romana automática;
  - pie de página con `cfg.despacho.pie` y el número de página en la Gen B.
- Títulos según `cfg.plantilla_gen`:

  | Sección | A | B |
  |---|---|---|
  | III | FALLO RECURRIDO | LA SENTENCIA IMPUGNADA |
  | IV | IMPUGNACIÓN | LA IMPUGNACIÓN |
  | V | CONSIDERACIONES DEL JUZGADO | CONSIDERACIONES |
  | Fórmula de mérito | "…administrando justicia en nombre del Pueblo y por mandato Constitucional," | "…administrando justicia en nombre de la República y por autoridad de la Ley," |
  | Competencia | En VI | En V |

- Bloques fijos, exactos (Gen B):
  - **Competencia** (un solo párrafo, `COMPETENCIA_1`): "Este Despacho es competente para conocer y resolver el recurso de impugnación interpuesto contra la sentencia de tutela de primera instancia, de conformidad con lo dispuesto en el artículo 32 del Decreto 2591 de 1991 y las normas concordantes de reparto de la acción de amparo. En su condición de superior funcional, le corresponde adelantar un examen integral de la providencia recurrida a la luz de los postulados de la Carta Política y de la doctrina fijada por la Corte Constitucional."
  - **Transición:** "Definido el marco jurídico aplicable y los criterios constitucionales relevantes, procede este Despacho a continuación a examinar la situación fáctica y jurídica específica puesta en conocimiento en este trámite constitucional."
  - **Apertura de I. ASUNTO:** "Procede el Despacho a resolver la impugnación presentada por {impugnante} contra el fallo de tutela de primera instancia proferido el {fecha_larga} por el {juzgado_a_quo}, mediante el cual {cola}." La `cola` depende de `decision_a_quo`.
- `fecha_larga(iso) -> str`: produce "veintiuno (21) de septiembre de dos mil veintiséis (2026)". Usa un conversor de números a letras propio; no se agregan dependencias.
- `render_previo(estado: dict, cfg, ruta: Path)`: produce secciones I a V, el informe de citas (tabla con sentencia, estado, cobertura, palabras, sección, M.P. del dataset, URL, texto citado y motivos) y las alertas por nodo.
- `render_fallo(estado: dict, cfg, ruta: Path)`:
  - **Encabezado:** juzgado, fecha (`hoy`), tabla con Radicado, Accionante, Accionada/o, Vinculada/os (si hay), Procedencia y Decisión. La Decisión sale de `Decision`; por ejemplo "REVOCA" o "REVOCA Y NIEGA".
  - **Cuerpo:** I. ASUNTO, II. ANTECEDENTES DEL CASO (hechos + contestaciones), III, IV, V (competencia + procedibilidad + bloques + transición), VI. CASO CONCRETO (problema jurídico, párrafos y conclusión), VII. OTRAS DETERMINACIONES (solo si hay compulsa), RESUELVE con la fórmula de mérito y "NOTIFÍQUESE Y CÚMPLASE", nombre del juez y "JUEZ".
  - **Marcadores `[[CITA:id]]`:** se reemplazan por `formatear_referencia`. En V, después del párrafo donde aparece por primera vez, se inserta el `texto_citado` entre comillas, en bloque con sangría de 1,5 cm, cursiva y 11 pt. Una cita `rechazada` se renderiza como `⟦FALTA: cita rechazada {sentencia_original} ({primer motivo}); sustitúyala por una cita que sí se verifique⟧` y sin el texto (distinta de la cita `alerta` sin acceso a la relatoría, que lleva `⟦FALTA: cita sin verificar contra la relatoría (…)⟧`; ambas entran en los pendientes del informe). En VI. CASO CONCRETO el modelo escribe solo marcadores: cada uno se expande a la referencia y, tras el párrafo donde aparece por primera vez en esa sección, al fragmento verificado en modo compacto (hasta 80 palabras en frases completas, con « […]» si se recorta); una cita rechazada o inexistente sale como `⟦FALTA: cita verificada {sentencia}⟧`.
  - **Marcadores `[[IMAGEN ...]]`:** se dejan como párrafo resaltado "⟦INSERTAR IMAGEN: ...⟧".
- `resuelve(decision, metadatos, cfg) -> list[str]`: lista de numerales con ordinales consecutivos (PRIMERO, SEGUNDO, ...).
  - **Primer numeral, verbo de 2a instancia:** "REVOCAR el fallo proferido el {fecha} por el {a quo}…", "CONFIRMAR…" o "MODIFICAR…".
  - **Sustitutiva:** AMPARAR, NEGAR o DECLARAR IMPROCEDENTE / LA CARENCIA ACTUAL DE OBJETO POR {tipo}. No aplica si el resultado es CONFIRMAR.
  - **Derechos de la sustitutiva:** AMPARAR nombra los derechos en «Ampara»; NEGAR, los que están en «Niega» (si ninguno, los que están en «Ampara»; si todos están en «Sin pronunciamiento» o no hay ninguno, es una negación general sin «respecto de…»). Con `derechos` vacío en la decisión se usan los `derechos_invocados` de los metadatos. En un amparo parcial (AMPARAR con algún derecho en «Niega») sale, justo después del AMPARAR, un numeral propio (clave `negacion`): «NEGAR el amparo solicitado por … respecto del derecho fundamental a …, por las razones expuestas en este proveído.». «Sin pronunciamiento» no genera texto.
  - **Órdenes:** núcleo fijo "ORDENAR a {destinatario}, a través de su representante legal y/o quien haga sus veces, que, dentro de las {plazo en letras} ({n}) {unidad} siguientes a la notificación de esta providencia, {conducta}."
  - **Opcionales:** PREVENIR, DESVINCULAR, COMPULSAR COPIAS.
  - **Si están activados en `numerales`:** NOTIFICAR («esta providencia a las partes por el medio más expedito, de conformidad con lo dispuesto en el artículo 30 del Decreto 2591 de 1991») y REMITIR («el expediente a la Honorable Corte Constitucional para su eventual revisión», sin citar artículo).
  - **Artículo 31 o 32 al remitir (convención por confirmar):** el numeral REMITIR no cita artículo y el oficio a la Corte (`documentos/oficio.py`) cita el artículo 31 del D. 2591 de 1991. Los 9 fallos de referencia no tienen una convención única: artículo 31 solo (12001, 40601), artículo 32 solo (37401, 45601, 49501), ambos (45301, 45901), ninguno (53001, 34601); los 3 oficios de referencia citan el 31. Las fuentes secundarias ubican la remisión tras la ejecutoria del fallo de segunda instancia en el artículo 32 y no se verificó el texto primario; el despacho debe confirmar cuál usar. `test_libres_notificar_remitir` y `test_oficio_fija_la_convencion_del_articulo_31` fijan la forma actual.
- `render_informe(estado, cfg, ruta, pendientes=None)`: citas (con el aviso de falta de jurisprudencia verificada si, con `verificar_relatoria`, ninguna quedó `ok`), alertas, errores bloqueantes vigentes (los `errores` del último validador y todo `BLOQUEA:` de las alertas por nodo), «PENDIENTES Y VALORES POR DEFECTO» (`pendientes`: los fijos que calcula `expediente.generar_final` y cada `⟦FALTA…⟧` hallado en los `.docx` generados, con encabezados y pies) y bitácora.
- `render_declaracion_ia(estado, cfg, ruta)`: herramienta («Judicabot») y versión, proveedor, modelo, fechas, prompt_id y sha256 de cada grupo de llamadas (mismo nodo, proveedor, modelo y prompt) con su conteo, mapa sección → origen (plantilla / IA / humano) y decisión humana con su autor y fecha. Cita el art. 10 del Acuerdo PCSJA24-12243.
- `render_autoasume(ing, cfg, ruta)` y `render_requerimiento(ing, cfg, ruta)`: plantillas simples con variables. El requerimiento lista `faltantes`.

### `tutela2/llm.py`

- `class LLMClient(Protocol)`: `def estructurado(self, nodo: str, system: str, user: str, schema: type[BaseModel], cfg: Config) -> tuple[BaseModel, dict]`. El dict son los metadatos para `LlamadaIA`: `modelo_efectivo`, `tokens_entrada`, `tokens_salida`, `stop_reason`.
- **`AnthropicClient`** (SDK oficial `anthropic`):
  - llamada: `client.messages.parse(model=cfg.modelo_para(nodo), max_tokens=cfg.llm.max_tokens, system=system, messages=[{"role": "user", "content": user}], output_format=schema, output_config={"effort": cfg.effort_para(nodo)}, timeout=cfg.llm.timeout_s)`. **No** se envían `temperature` ni `thinking`;
  - con `cfg.llm.fallbacks_default`, agrega `extra_headers={"anthropic-beta": "server-side-fallback-2026-07-01"}` y `extra_body={"fallbacks": "default"}`. Si la API responde 400 y el mensaje menciona `fallback`, reintenta una vez sin esos parámetros y lo anota en el log;
  - si `stop_reason == "refusal"` o `parsed_output is None`, levanta `ErrorLLM` con un mensaje claro;
  - el cliente se crea con `anthropic.Anthropic()`, que toma `ANTHROPIC_API_KEY` del entorno.
- **`FakeClient`**: determinista, sin red. Construye salidas válidas del schema a partir del texto de entrada, para que el pipeline completo y la UI se puedan probar sin clave:
  - las citas literales se copian del propio texto de los documentos;
  - las citas de jurisprudencia usan sentencias verificadas reales, T-200/22 y SU-082/95, con fragmentos literales conocidos que se dejan como constantes;
  - el caso concreto cita esas mismas sentencias y su conclusión contiene las raíces de la decisión.
- `cliente_para(cfg) -> LLMClient`.

### `tutela2/prompts/*.md` y `tutela2/prompts.py`

- **Archivos:** `apertura.md` (base: Gem #9), `consideraciones.md` (base: Gem #6, solo en plano doctrinal) y `caso_concreto.md` (base: Gem #8 + Argumentador). El texto de los Gems está en `/tmp/claude-1000/-home-sebastian-versioned-code-atomatizacion-legal/ded163ec-ef84-42dc-8161-08f30a500a94/scratchpad/ctx/` (`manual_maestro_de_prompts_sin_truncar.md`, `argumentador.txt`, `depurador.txt`).
- **Ajustes a los Gems** según el diseño:
  - el LLM no escribe encabezados, fórmulas, competencia, transición ni RESUELVE;
  - las citas van solo como marcadores `[[CITA:id]]` con su `texto_citado` literal;
  - caso concreto: extensión configurable, sin títulos ni viñetas; desarrolla el `eje` y las disposiciones de la decisión humana, no las sustituye;
  - consideraciones: sin hechos del caso ni nombres de las partes.
- `prompt_para(nodo, cfg) -> tuple[str, str]`: devuelve el texto y su id con versión. Si existe, manda `cfg.prompts_override[nodo]`.

### `tutela2/graph.py`

Topología exacta del diseño:

```
apertura → validar_apertura → consideraciones → verificar_consideraciones → decision → caso_concreto → validar_caso → ensamblar → END
```

- **Bucles:** `validar_*` y `verificar_*` vuelven al nodo LLM si hay mensajes `BLOQUEA:` y `intentos[nodo] < cfg.max_intentos`. Al agotar los intentos, sigue con alertas.
- **Pausa:** `decision` llama solo `interrupt(payload)` y valida con `Decision.model_validate`. Si `errores()` no está vacío, se vuelve a interrumpir con los errores en el payload. `rehacer_apertura` o `rehacer_consideraciones` llevan al nodo correspondiente con la instrucción y reinician sus intentos.
- **Routers:** todos anotados con `-> Literal[...]`.
- **Compilación:**
  - `construir(cfg, llm: LLMClient, checkpointer)` devuelve el grafo compilado;
  - `checkpointer = SqliteSaver(sqlite3.connect(caso_dir/"hilo.sqlite", check_same_thread=False))`;
  - `durability="sync"`.
- Los nodos LLM agregan una entrada `LlamadaIA` a `bitacora`. El texto que reciben:
  - `apertura`: `texto_para_llm` de todos los documentos útiles, más los errores del intento previo y la instrucción de rehacer;
  - `consideraciones`: reparos, derechos invocados, `sentencia_impugnada`, `impugnacion` y los límites (bloques temáticos y, con `verificar_relatoria`, mínimo de citas verificadas y de palabras por cita). **No** recibe documentos;
  - `caso_concreto`: apertura completa, consideraciones, citas verificadas (`ok`/`alerta`) con su referencia, la Decisión y las órdenes y demás determinaciones tal como aparecerán en el resuelve (sección `ORDENES`).
- `ensamblar` llama `render_fallo`, `render_informe` y `render_declaracion_ia`.

### `tutela2/api.py` + `tutela2/cli.py`

`tutela2/api.py` expone funciones Python que devuelven dicts JSON-serializables con la forma `{"ok": bool, "estado": str, "payload": dict|None, "salidas": [str], "resumen": dict, "error": str|None}`:

| Función | Qué hace |
|---|---|
| `config_default()` | Devuelve `Config().model_dump()` |
| `prompts_default()` | Devuelve `{nodo: texto}` |
| `nuevo(caso_dir)` | Hace la ingesta, escribe `caso.json` y genera AutoAsume. Si falta alguna pieza, genera el requerimiento y responde `estado="incompleto"`. Si no, crea el hilo, corre hasta la pausa, genera `previo.docx` y responde `estado="esperando_decision"` con el payload |
| `estado(caso_dir)` | Responde `incompleto`, `sin_iniciar`, `esperando_decision`, `terminado` o `error`. Incluye el payload si hay pausa, las salidas que existen y un `resumen` para la UI: textos de la apertura, consideraciones, citas verificadas, caso concreto, alertas por nodo y bitácora |
| `decidir(caso_dir, decision: dict)` | Reanuda con `Command(resume=decision)`. Al terminar responde `terminado`; si vuelve a pausar (rehacer o decisión inválida), responde `esperando_decision`. Con una decisión inválida, `ok` sigue en `true`, los motivos van en `payload.errores`, la respuesta agrega `decision_rechazada: true` y `decision.json` no se escribe; una decisión que no es un objeto con campos responde `ok: false` («Falta la decisión…») |
| `continuar(caso_dir)` | Ejecuta `invoke(None, cfg)` |

El cliente LLM sale de `llm.cliente_para(cfg)`, con `cfg` leído de `config.json` del caso. Los logs van al logger `tutela2` (`logging`).

`tutela2/cli.py` es una envoltura delgada: `uv run tutela2 <config-default|prompts-default|nuevo|estado|decidir|continuar> --caso DIR [--decision FILE]`. Imprime en stdout el JSON del resultado.

### UI en Python: `tutela2/server.py` + `tutela2/static/`

> La interfaz vigente es la de `frontend/` (Preact, ver `README.md`); `static/` solo contiene `dist/`, su compilación. Las pantallas de abajo describen la primera versión en HTML plano.

- **Arranque:** FastAPI con `uv run tutela2-ui`, que levanta uvicorn en `127.0.0.1:8000`. `CASOS_DIR` vale por defecto `<repo>/casos`.
- **Ejecución en segundo plano:** cada `run` corre en un hilo (`threading.Thread`) con un id de job. Un `logging.Handler` captura el log del job. Las salidas en `jobs[id] = {estado: corriendo|terminado|error, log: [...], resultado}`.
- **API key:** la clave de la administración llega por `ANTHROPIC_API_KEY` o `ANTHROPIC_API_KEY_FILE` (igual para Gemini y Jev); `POST /api/api-key {key}` crea el proveedor propio `propio-anthropic` (solo en memoria del proceso, sin tocar `os.environ`; nunca se escribe a disco ni se devuelve). Ver *Proveedores de IA* en el README y `GET /api/ia/proveedores`. `GET /api/estado-servidor` responde `{api_key, jev_key, modelo, modelos}`, donde `modelos` son los de `MODELOS` que permite la variable opcional `TUTELA2_MODELOS_PERMITIDOS` (todos si no está definida) y `modelo` puede quedar fuera de esa lista.

| Ruta | Respuesta |
|---|---|
| `GET /` | `static/index.html` (más `app.js` y `styles.css` en `/static`) |
| `GET /api/config-default`, `GET /api/prompts-default` | Lo que devuelve la función homónima |
| `GET /api/casos` | `[{id, estado, n_insumos}]` |
| `POST /api/casos` | Multipart: `nombre` + `files` (varios), donde cada filename trae la ruta relativa de `webkitRelativePath`. Guarda en `casos/<slug>/insumos/<ruta relativa saneada>` |
| `GET /api/casos/{id}/config`, `PUT /api/casos/{id}/config` | Leen y escriben `config.json` (validado con `Config`) |
| `GET /api/casos/{id}/estado` | `api.estado`; cuando espera decisión, `payload.previo_sha256` identifica el DOCX (o `null` si falta), y `payload.punto_decision` identifica el punto del grafo presentado |
| `POST /api/casos/{id}/run {cmd, decision?, forzar?, descartar?}` | `{job_id}`; 422 `{mensaje, errores: [{campo, mensaje}]}` si la decisión no es aceptable (mismas reglas que la vista previa del RESUELVE y que el grafo): no se crea ningún trabajo; 409 si hay otra ejecución en curso (`detail` es texto) o, para `nuevo`/`iniciar` sin `descartar: true`, si descartarían trabajo ya generado: `detail: {codigo: "trabajo_previo", mensaje, trabajo: [texto]}` y no se crea ningún trabajo. Con `descartar: true` el trabajo copia antes el caso a la papelera (la respuesta del trabajo trae `papelera`). Para `iniciar`, `decidir` y `rehacer_caso`, 409 `detail: {codigo: "caso_cambiado", estado, mensaje}` si el caso ya no está donde la acción lo supone (ya iniciado, decisión ya enviada, sin fallo que rehacer): no se crea ningún trabajo y `mensaje` está en español sin términos internos |
| `POST /api/casos/{id}/vista/borrador/regenerar` | Vuelve a escribir `previo.docx` y `previo.vista.json` con lo guardado del caso, sin llamar al modelo; responde la vista (`200`), `409` si hay una ejecución en curso o el caso no espera su decisión, `500` si no se pudo escribir |
| `GET /api/formato`, `PUT /api/formato` | Formato de los documentos; la respuesta incluye `version`. `PUT` acepta `version_base`: si ya no es la vigente, 409 `detail: {codigo: "formato_cambiado", mensaje}` y no se escribe nada |
| `GET /api/jobs/{id}` | El job |
| `GET /api/casos/{id}/salidas/{archivo}` | `FileResponse`, solo si el archivo existe en `salidas/` y su nombre no lleva `..` |

Para `cmd: "decidir"`, envíe esos dos campos dentro de `decision` para aplicar la decisión a la versión presentada. Para un flujo que revisa directamente el DOCX puede enviar solo `decision.previo_sha256`; es el mismo hash de `GET /api/casos/{id}/vista/borrador` (`sha256`). Se rechaza una versión obsoleta con `409`, `detail: {codigo: "borrador_cambiado", mensaje}`, sin crear un job. Aplica también a las correcciones opcionales. Si un cliente anterior omite ambos campos, se conserva el envío sin comprobación y la huella registrada no acredita una revisión de esa versión.

**Pantallas de `static/`** (HTML, CSS y JS planos, en español, sencillos y limpios; tema claro y oscuro con variables CSS):
1. **Casos:** lista de casos y creación subiendo una carpeta (`<input type=file webkitdirectory multiple>`).
2. **Configuración del caso:** formulario generado desde `config-default`. Texto, número y booleano según el tipo; select para `plantilla_gen`, `llm.proveedor` (`anthropic`/`fake`), `llm.effort` y `llm.modelo` (las opciones son las de `MODELOS`, `claude-sonnet-5-5`, `claude-haiku-5-5` y `claude-opus-5-5`, filtradas por `TUTELA2_MODELOS_PERMITIDOS`; `claude-fable-5-1` ya no se ofrece); JSON para los dict. Una pestaña de prompts con un textarea por nodo, precargado con el prompt por defecto, que guarda en `prompts_override`, y un botón "Restaurar".
3. **Ejecutar:** "Generar borrador previo" (`nuevo`) con log en vivo por polling cada 2 s.
4. **Revisión:** apertura, consideraciones, tabla de citas con chips (ok / alerta / rechazada), cobertura, M.P. del dataset, enlace a la relatoría y alertas por nodo.
5. **Decisión** (formulario por niveles):
   - `resultado`, `sustitutiva` y `eje`: obligatorios;
   - reparos precargados, con un select de disposición cada uno;
   - derechos precargados desde `derechos_invocados`, con un select «Ampara / Niega / Sin pronunciamiento» cada uno (al negar nacen en «Niega»; al amparar se exige al menos uno en «Ampara»);
   - órdenes: solo si se elige AMPARAR (destinatario, conducta, plazo);
   - "otros numerales", plegado: desvincular, prevenir, compulsa y los interruptores de notificar y remitir;
   - botones "Rehacer apertura" y "Rehacer consideraciones", con su instrucción.

   Los errores de validación de la decisión se muestran en la misma pantalla.
6. **Resultado:** enlaces de descarga de `fallo.docx`, `informe_verificacion.docx`, `declaracion_ia.docx`, `previo.docx` y `AutoAsume.docx`.
7. **Cabecera:** el campo de API key y su estado (configurada o no).
