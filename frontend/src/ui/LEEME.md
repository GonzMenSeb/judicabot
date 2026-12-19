# Primitivas de UI, estado y mocks

Importar siempre desde `../../ui` (barrel `src/ui/index.ts`), `../../estado` y `../../api`. Estilos globales ya cargados por `main.tsx` (`estilos/{tokens,base,ui}.css`); cada vista importa solo el CSS propio.

## Reglas del shell (obligatorias)

1. **Un solo `<main>`.** El shell (`rutas/Shell.tsx`) renderiza `<main id="contenido" class="lienzo" tabIndex={-1}>` (max 1180 px, o 1480 px con la clase `lienzo-ancho` que el shell añade solo en la vista Borrador; padding inferior de 7rem para barras fijas). Las vistas renderizan un `<div data-vista="nombre">` (o `<section>`) como raíz y **nunca** `<main>`.
2. **Sin anclas hash para saltos internos.** `href="#seccion"` lo lee el router como ruta y vuelve a Inicio. Para saltar dentro de la página usar `<button>` + `elemento.scrollIntoView()`.
3. **Foco y título.** Al navegar, el shell mueve el foco a `<main>`, sube al inicio y pone `document.title` por vista ("Borrador · caso-7 · Judicabot"). Para un título propio: `useTitulo("Borrador · Quintero c. EPS")` (de `../../estado`); el shell agrega " · Judicabot".
4. **Transición sin animación.** Mientras carga el chunk de la vista siguiente se sigue mostrando la anterior (`<main aria-busy="true">`); no hay fundidos ni deslizamientos.
5. Enlaces internos con `href="#/segunda/..."`, o `navegar("#/...")` de `../../rutas`. Codificar el caso con `encodeURIComponent`. Con el panel de configuración abierto, `navegar` a una página (por ejemplo al terminar una subida) solo cambia la página de fondo y deja el panel y el hash como están; al cerrar, el panel retrocede y navega a ella. `navegarDirecto` siempre cambia el hash (o cierra el panel) y consulta las guardias: es para el cierre del panel y para confirmar la salida de una guardia.
6. Comentarios al mínimo; texto de UI en español.
7. **Configuración.** El engranaje de la barra abre `#/configuracion/<seccion>`: un `Panel` sobre la página actual, que sigue montada debajo (Inicio si se llegó por enlace directo o recarga). `#/configuracion` abre la primera sección; `#/formato` e `#/ia` redirigen reemplazando la entrada del historial. Cerrar (X, Escape o clic en el fondo) retrocede en el historial hasta la entrada de la página desde la que se abrió, para que Atrás salga de ella como si el panel no se hubiera abierto (con enlace directo reemplaza la entrada en vez de apilar otra); Atrás también cierra. Las secciones se declaran en `SECCIONES_CONFIGURACION` (`rutas/router.ts`): agregar una es una entrada `{ id, titulo, cargar: () => import("../vistas/<vista>") }`; si su enlace necesita un detalle (el de IA muestra el modelo y el punto de la clave del proveedor activo, con `nombreModelo(servidor.modelo)` y `claveActiva(servidor)`), va en `DETALLES` de `rutas/Configuracion.tsx`. El cuerpo de una sección es una vista normal sin `Migas` ni `h1` (el panel muestra el título); sus barras fijas van con `position: sticky; bottom: 0` (se pegan al fondo del área desplazable del panel) y su CSS se adapta al ancho del contenedor (`container-type`), no al de la ventana. Mientras el panel está abierto, `document.title` es "Sección · Configuración · Judicabot".
8. **Salir con cambios sin guardar.** `protegerSalida(guardia)` de `../../rutas` registra `guardia(destino) => boolean` hasta llamar la función que devuelve; si devuelve `true`, `navegarDirecto` no navega (la vista pide confirmación y luego navega). Así lo hace `useGuardiaSalida` (`vistas/formato/guardia.ts`; la usan también Documentos, Inteligencia artificial, Borrador y la subida de un caso), que además intercepta los clics en enlaces `#/...`, el evento `navigate` del historial (salvo los `replace` de las redirecciones) y `beforeunload`.
9. **Barras fijas inferiores.** Una barra con `position: fixed; bottom: 0` (Documentos, Decisión) llama a `useBarraFija(ref)` de `../../ui`: mientras está montada publica su alto en `--barra-fija-reserva` y `estilos/base.css` lo usa como `scroll-padding-bottom` de la página, así el foco con Tab y `scrollIntoView` no dejan nada debajo de ella (Borrador tiene el suyo con `--bor-dock`). Una columna `position: sticky` debe limitar su altura (`max-height` y `overflow-y: auto`) o lo que no cabe en la ventana queda fuera de alcance.

## Primitivas (`../../ui`)

`children` es opcional en todas salvo donde se indique. Todas aceptan `class?: string` salvo `Topbar`, `Migas` y `Pasos`.

| Componente | Props |
|---|---|
| `Boton` | `variante?: "primario"\|"secundario"\|"peligro"\|"fantasma"\|"sello"` (def. secundario; `sello` = burdeos, para decisión), `grande?`, `cargando?` (deshabilita, `aria-busy`, spinner), `disabled?`, `type?: "button"\|"submit"\|"reset"` (def. `button`), `href?` (renderiza `<a class="btn">`; inactivo pierde el href), `download?: string\|boolean`, más atributos HTML (`onClick`, `aria-*`, `title`...) |
| `Chip` | `tono?: "neutro"\|"ok"\|"alerta"\|"mal"\|"info"\|"sello"`, `title?` |
| `Aviso` | `tipo?: "info"\|"alerta"\|"error"\|"ok"` (error usa `role="alert"`, el resto `status`), `titulo?`, `acciones?: ComponentChildren` (botones a la derecha) |
| `Dialogo` | `abierto: boolean`, `titulo: string`, `onCerrar: () => void`, `acciones?: ComponentChildren` (pie con botones), `children`. Controlado: el padre pone `abierto=false` en `onCerrar`. Usa `<dialog>.showModal()`, atrapa Tab/Shift+Tab, Escape y un clic completo en el fondo (pulsar y soltar sobre él: un arrastre que empieza o termina en el contenido no cierra) llaman `onCerrar`, enfoca `[autofocus]`/`[data-enfoque]` o el primer control, devuelve el foco al cerrar al elemento enfocado al abrir (si el disparador se deshabilita antes de abrir, el navegador ya le quitó el foco: no lo deshabilite hasta que el diálogo abra). Mientras haya alguno abierto pone la clase `dialogo-abierto` en `<html>` (`overflow: hidden`, y reserva el canal de la barra de desplazamiento solo si la página tenía una) y la quita al cerrar o desmontar. Los hijos solo se montan abierto. Puede ir dentro de un `Panel`: Tab y Escape dentro del diálogo anidado no llegan al panel |
| `DialogoSalida` | `abierto: boolean`, `onQuedarse: () => void`, `onSalir: () => void`, `children` (qué se pierde). La confirmación de una guardia de salida (`useGuardiaSalida`): título «Hay cambios sin guardar», botones «Seguir editando» y «Salir sin guardar». La usan Formato, Documentos e Inteligencia artificial |
| `Desplegable` | `etiqueta: ComponentChildren` (contenido del botón), `titulo: string` (nombre accesible del panel y encabezado de la hoja móvil), `abierto: boolean`, `onAbrir()`, `onCerrar()` (controlado), `activo?` (el botón muestra un filtro aplicado), `claseBoton?`, `ancho?` (panel de 23 rem), `pie?: ComponentChildren` (pie fijo, p. ej. «Listo · 12 casos»), `aria-label?` (del botón), `children`. Popover **no modal**: botón `type="button"` con `aria-expanded`/`aria-controls`, panel `<div role="dialog" aria-label={titulo}>` montado solo abierto. Al abrir enfoca el primer control del panel (o el panel); Escape cierra, devuelve el foco al botón y no llega a otros manejadores de Escape; clic en el velo transparente (`.desplegable-velo`) o sacar el foco del componente cierran; si el padre lo cierra desde un control del panel (p. ej. «Listo»), el foco vuelve al botón. Bajo el botón y alineado a la izquierda (a la derecha si no cabe); a ≤ 960 px es una hoja inferior (`position: fixed`, máx. 80 % de la altura, cuerpo desplazable, pie fijo) y bloquea el fondo con `bloquearFondo()` de `ui/modal.ts`. Usar para filtros y menús sobre la página; `Dialogo` si debe interrumpir y atrapar el foco; `Panel` para pantallas grandes |
| `Panel` | `abierto: boolean`, `titulo: string` (nombra el diálogo y encabeza la columna de navegación), `items: {href: string; texto: string; detalle?: ComponentChildren; actual?: boolean}[]` (enlaces reales; el actual lleva `aria-current="page"` y recibe el foco al abrir), `encabezado: string` (`h1` del contenido), `onCerrar: () => void`, `retorno?: string` (selector que recibe el foco al cerrar; def. el elemento enfocado al abrir), `children` (contenido desplazable, `container-type: size`). Panel modal grande sobre la página atenuada con la misma mecánica que `Dialogo` (foco atrapado, Escape, fondo bloqueado); el clic en el fondo cierra solo si también empezó en el fondo. Botón X «Cerrar <titulo>», navegación «Secciones de <titulo>». Escritorio (> 960 px): min(1100 px, 100vw − 3rem) × min(860 px, 100dvh − 3rem), columna de 220 px a la izquierda. ≤ 960 px: ocupa la pantalla y la navegación pasa a pestañas horizontales desplazables. Muestra los toasts dentro mientras está abierto (el shell oculta los suyos) |
| `Hoja` | `etiqueta?: string` (aria-label). `<article class="hoja">`: papel claro, serif Bookman, párrafos justificados. Solo para documentos |
| `VisorPagina` | `numero?: number`, `total?: number`. Página de fallo con proporción 21.1:34.1, ancho máx 40rem y `content-visibility: auto`. Muestra "n / total" |
| `Cargando` | `texto?: string` (def. "Cargando…"), `role="status"` |
| `Vacio` | `titulo: string`, `accion?: ComponentChildren`, `children` (detalle) |
| `CasoNoEncontrado` | sin props de contenido. `Vacio` con «No se encontró el caso» y el enlace «Volver a los casos» a `#/segunda`. Las vistas de un caso lo muestran cuando la API responde 404 «Caso no encontrado» (`esCasoNoEncontrado(error)` de `../../api`), en vez de «Reintentar» |
| `Migas` | `items: {texto: string; href?: string}[]`. El último es la página actual (sin enlace, `aria-current="page"`) |
| `Pasos` | `caso: string`, `actual: EtapaPaso`, `limite?: EtapaPaso`, `detalles?: Partial<Record<EtapaPaso, string>>` |
| `Topbar` | `seccion?: "inicio"\|"configuracion"\|null`, `clave: boolean\|null`. Enlace Inicio y engranaje «Configuración» (`#/configuracion`, `id="boton-configuracion"`, activo con `seccion="configuracion"`). Con la clave ausente (`false`) o desconocida (`null`) el engranaje lleva un punto (`mal`/`nulo`) y su nombre accesible dice «Configuración, falta la clave» o «…, estado de la clave desconocido». Lo monta el shell con `clave={claveActiva(servidor)}`; las vistas no lo usan |
| `Toasts` | sin props; lo monta el shell. La `accion` de un aviso va como botón antes de ×: al pulsarla cierra el aviso y llama `alHacer`; si tenía el foco, antes lo pasa a `#contenido`. Mientras el foco o el puntero están dentro de un aviso con acción no se cierra por tiempo (WCAG 2.2.1); al salir vuelve a contar desde cero |
| `cx(...partes)` | une clases ignorando falsos |

**Nunca renderizar un `<dialog>` para un menú o filtro.** `vistas/casos/soltar.ts` trata cualquier `dialog[open]` como un modal abierto y deja de aceptar carpetas arrastradas; por eso `Desplegable` usa un `div role="dialog"`. Reserve `<dialog>` (`Dialogo`, `Panel`) para lo verdaderamente modal.

### Estado de filtros en la URL

El estado de filtros, orden y agrupación de una página vive en la consulta del hash (`#/segunda?e=decidir&q=...`), no en señales sueltas ni en `localStorage`: así se puede compartir, recargar y volver con Atrás. Se lee de `consulta` y se escribe con `reemplazarConsulta(q)` (ambos de `../../rutas`; `hashActual()` da el hash con la consulta). `reemplazarConsulta` usa `history.replaceState`: no dispara `hashchange`, no remonta la vista, no desplaza y no agrega entradas al historial. `coincidir` solo mira el camino (antes del `?`; `separar(hash)` los parte). `localStorage` queda solo para preferencias de visualización de cada persona (vista compacta, bloques plegados), siempre dentro de `try/catch` porque puede lanzar o venir vacío (modo privado, datos bloqueados) y la página debe verse bien sin él.

### Pasos

`EtapaPaso = "documentos"|"proceso"|"borrador"|"decision"|"fallo"` (mismos ids que `Etapa` de rutas). Cada paso enlaza a `#/segunda/<caso>/<etapa>`.
- `actual`: etapa que se está viendo.
- `limite`: etapa más avanzada alcanzada por el caso (def. `actual`). Pasos antes de `actual` o de `limite` salen "hecho"; el paso `limite` si no es el actual sale "disponible" (enlace, sin check); los posteriores salen "bloqueado" (texto sin enlace).
- `decision` lleva siempre la variante burdeos cuando es la actual.
- La vista decide el mapeo desde `CasoResumen.etapa` (0-4); la primitiva no lo deriva.
- `PASOS` exporta ids, títulos y detalle por defecto.

## Estado (`../../estado`)

| Export | Uso |
|---|---|
| `estadoServidor` (signal `EstadoServidor\|null`), `cargarEstadoServidor(forzar?)`, `errorEstadoServidor` | `GET /api/estado-servidor`; el shell lo carga una vez. Tras guardar una clave: `await cargarEstadoServidor(true)` |
| `claveActiva(servidor)`, `claveDe(claves, proveedor)`, `DATOS_PROVEEDOR` | Clave del proveedor activo (`anthropic` o `gemini`) o de uno dado; nombre ("Gemini (Google)"), nombre corto ("Gemini") y ruta de la clave de cada proveedor. `servidor.proveedor` ya sale de las preferencias guardadas y de `TUTELA2_PROVEEDOR_LLM`, y `servidor.modelo` es el de ese proveedor; con ellos se pintan el punto del engranaje y el enlace de IA del panel |
| `proveedorSinClave(servidor, delCaso)`, `proveedorDelCaso(servidor, delCaso)` | Dentro de un caso, avise que falta la clave con estas funciones y el `proveedor_llm` de `GET /api/casos/<id>/estado` (el que resuelven las preferencias, `TUTELA2_PROVEEDOR_LLM` y el `config.json` del caso, o `fake` si el caso lo fija): `proveedorSinClave` da el proveedor sin clave o `null` (con `fake` o sin servidor), `proveedorDelCaso` el que corresponde al diálogo de la clave |
| `mostrarToast(texto, {tipo?, ms?, accion?}) => id` | `tipo` como `Aviso` (def. info); desaparece a los 3500 ms; `ms: 0` o `tipo: "error"` persiste hasta `cerrarToast(id)`. `accion?: {texto, alHacer}` agrega un botón (p. ej. «Deshacer» con `ms: 10_000`; ver `Toasts`) |
| `toasts`, `cerrarToast(id)` | lista reactiva |
| `useTitulo(texto)` | título del documento de la vista |
| `casoActual`, `jobActual`, `preferencias` | signals existentes |
| `versionCasos` (signal `number`) | Súbala cuando cambien los casos del servidor fuera de la lista que se ve (Deshacer una eliminación, un 409 al eliminar). Inicio y la página del proceso recargan `GET /api/casos` al cambiar, así recarga la vista visible aunque el aviso venga de otra |
| `fechaRelativa(iso, ahora?)` | "ahora mismo", "hace 5 min", "hace 3 h", "ayer", "hace 4 días", luego "15 de sept" (con año si es otro año); `""` si inválida |
| `plural(n, singular, plural?)` → "3 casos"; `pluralizar(n, singular, plural?)` → solo la palabra | auto: vocal +s, consonante +es, "-ión" → "-iones", "z" → "ces" |
| `porcentaje(fraccion, decimales = 0)` | fracción 0-1 → "97 %" (con espacio duro); `null`/NaN → "—" |
| `nombreModelo(id)` | "claude-sonnet-5-5" → "Sonnet 5.5", "gemini-4-argon" → "Gemini 4 Argon" |

## Mocks (`VITE_MOCK=1`)

Cada vista puede tener `src/vistas/<vista>/mock.ts` con `export const mocks: MockRuta[]` (importar el tipo con `import type { MockRuta } from "../../api/mock"`; nunca valores, para evitar ciclos). `api/mock.ts` los agrega solo con `import.meta.glob`.

```ts
{ metodo: "GET", ruta: "/api/casos", respuesta: [...] }                       // string: coincide exacto, ignora ?consulta
{ metodo: "POST", ruta: /^\/api\/casos\/([^/]+)\/run$/, respuesta: (p) => ({ job_id: "j1" }) }
```
- `ruta` string se compara con la ruta sin `?consulta`; `RegExp` se prueba contra la ruta completa (con consulta).
- `respuesta` puede ser un valor (se clona en cada llamada) o `(peticion: {metodo, ruta, cuerpo}) => valor | Promise`. Para simular un error lanzar `new ErrorApi(estado, detalle, mensaje)`.
- Gana el primer mock que coincide: los de las vistas van antes que el de `/api/estado-servidor` por defecto, así que una vista puede sobrescribirlo.
- Las peticiones sin mock caen al `fetch` real (proxy a `127.0.0.1:8000`).
