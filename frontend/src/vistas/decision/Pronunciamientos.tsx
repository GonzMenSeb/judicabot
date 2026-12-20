import { useState } from "preact/hooks";
import { Boton } from "../../ui";
import { atributos, Campo, Casilla, Seccion } from "./campos";
import type { PropsSeccion } from "./campos";
import { agregarEntidad, agregarPronunciamiento, ALCANCES, alternarEntidad, admiteAmpliado, corregirEntidad, editarPronunciamiento, lineas, SENTIDOS } from "./formulario";
import type { ParteDelCaso } from "./formulario";
import type { EntidadSel, Sentido } from "./tipos";

interface PropsEntidades {
  id: string;
  etiqueta: string;
  partes: ParteDelCaso[];
  seleccion: EntidadSel[];
  onChange: (lista: EntidadSel[]) => void;
}

function Entidades({ id, etiqueta, partes, seleccion, onChange }: PropsEntidades) {
  const [otra, setOtra] = useState("");
  const conocidas = new Set(partes.map((p) => p.nombre));
  const filas = [
    ...partes.map((p) => ({ nombre: p.nombre, rol: p.rol as string })),
    ...seleccion.filter((e) => !conocidas.has(e.nombre)).map((e) => ({ nombre: e.nombre, rol: "No figura entre las partes del caso" })),
  ];
  const agregar = () => {
    onChange(agregarEntidad(seleccion, otra));
    setOtra("");
  };
  return (
    <fieldset class="dec-entidades" aria-describedby={`${id}-ayuda`}>
      <legend>{etiqueta}</legend>
      {filas.length === 0 && <p class="dec-vacio">No se recibieron las partes del caso: escriba la entidad en «Otra entidad».</p>}
      {filas.map((fila, i) => {
        const marcada = seleccion.find((e) => e.nombre === fila.nombre);
        return (
          <div class="dec-entidad" key={fila.nombre}>
            <Casilla id={`${id}-${i}`} checked={Boolean(marcada)} onChange={() => onChange(alternarEntidad(seleccion, fila.nombre))} nota={fila.rol}>
              {fila.nombre}
            </Casilla>
            {marcada && (
              <input
                type="text"
                class="dec-entidad-texto"
                aria-label={`Cómo se nombra «${fila.nombre}» en el RESUELVE`}
                placeholder={fila.nombre}
                value={marcada.texto}
                onInput={(e) => onChange(corregirEntidad(seleccion, fila.nombre, e.currentTarget.value))}
              />
            )}
          </div>
        );
      })}
      <div class="dec-agregar">
        <input
          id={`${id}-otra`}
          type="text"
          placeholder="Otra entidad"
          aria-label={`Otra entidad: ${etiqueta}`}
          value={otra}
          onInput={(e) => setOtra(e.currentTarget.value)}
          onKeyDown={(e) => {
            if (e.key !== "Enter") return;
            e.preventDefault();
            agregar();
          }}
        />
        <Boton onClick={agregar}>Agregar entidad</Boton>
      </div>
      <small id={`${id}-ayuda`}>
        El RESUELVE antepone «el» o «la» según el nombre. Si no concuerda, escriba cómo debe decir en el campo de esa entidad: «la Fuente Beta S.A.».
      </small>
    </fieldset>
  );
}

export function Alcance({ f, cambiar, err }: PropsSeccion) {
  const eCuanto = err("alcance.en_cuanto");
  return (
    <div class="dec-hijo">
      <p class="dec-etiqueta" id="dec-alcance-t">
        Alcance
      </p>
      <div class="dec-seg" role="radiogroup" aria-labelledby="dec-alcance-t" id="dec-alcance">
        {ALCANCES.map(([valor, texto]) => (
          <label key={valor} class={f.alcance === valor ? "activa" : ""}>
            <input type="radio" name="dec-alcance" class="solo-lectura" value={valor} checked={f.alcance === valor} onChange={() => cambiar((x) => ({ ...x, alcance: valor }))} />
            {texto}
          </label>
        ))}
      </div>
      {f.alcance === "PARCIAL" && (
        <div class="dec-hijo dec-pila">
          <Campo
            id="dec-alcance-numeral"
            etiqueta="Numeral o numerales de la sentencia"
            ayuda="Opcional. Escriba «primero» o «primero y tercero»: el RESUELVE dice «el numeral primero» o «los numerales primero y tercero»."
          >
            <input {...atributos("dec-alcance-numeral", undefined, true)} type="text" value={f.numeral} onInput={(e) => cambiar((x) => ({ ...x, numeral: e.currentTarget.value }))} />
          </Campo>
          <Campo
            id="dec-alcance-cuanto"
            etiqueta="Exclusivamente en cuanto…"
            ayuda="Obligatorio. Complete la frase tal como sigue en el RESUELVE: «declaró la configuración de la cosa juzgada respecto del derecho fundamental de petición»."
            error={eCuanto}
          >
            <textarea {...atributos("dec-alcance-cuanto", eCuanto, true)} rows={2} value={f.enCuanto} onInput={(e) => cambiar((x) => ({ ...x, enCuanto: e.currentTarget.value }))} />
          </Campo>
        </div>
      )}
    </div>
  );
}

export function FrenteA({ f, cambiar, partes }: PropsSeccion & { partes: ParteDelCaso[] }) {
  return (
    <div class="dec-hijo">
      <Entidades id="dec-frente" etiqueta="Frente a (opcional)" partes={partes} seleccion={f.frente} onChange={(lista) => cambiar((x) => ({ ...x, frente: lista }))} />
    </div>
  );
}

export function OtrosPronunciamientos({ f, cambiar, partes }: PropsSeccion & { partes: ParteDelCaso[] }) {
  return (
    <div class="dec-hijo">
      <p class="dec-etiqueta" id="dec-otros-t">
        Otros pronunciamientos
      </p>
      <p class="sub">Para decidir de otro modo frente a otra entidad: por ejemplo, negar el amparo frente a una y declarar improcedente la acción frente a otra.</p>
      {f.pronunciamientos.map((p, i) => (
        <div class="dec-orden" role="group" aria-label={`Otro pronunciamiento ${i + 1}`} key={p.id}>
          <Campo id={`dec-pron-${p.id}-sentido`} etiqueta="Qué decide">
            <select id={`dec-pron-${p.id}-sentido`} value={p.sentido} onChange={(e) => cambiar((x) => editarPronunciamiento(x, p.id, { sentido: e.currentTarget.value as Sentido }))}>
              {SENTIDOS.map(([valor, texto]) => (
                <option key={valor} value={valor}>
                  {texto}
                </option>
              ))}
            </select>
          </Campo>
          <Entidades id={`dec-pron-${p.id}`} etiqueta="Frente a" partes={partes} seleccion={p.frente} onChange={(lista) => cambiar((x) => editarPronunciamiento(x, p.id, { frente: lista }))} />
          <div class="dec-orden-pie">
            <Boton variante="fantasma" onClick={() => cambiar((x) => ({ ...x, pronunciamientos: x.pronunciamientos.filter((y) => y.id !== p.id) }))}>
              Quitar pronunciamiento
            </Boton>
          </div>
        </div>
      ))}
      <Boton id="dec-agregar-pronunciamiento" onClick={() => cambiar(agregarPronunciamiento)}>
        Agregar otro pronunciamiento
      </Boton>
    </div>
  );
}

export function Confirmacion({ f, cambiar, partes }: PropsSeccion & { partes: ParteDelCaso[] }) {
  const vinculadas = partes.filter((p) => p.rol === "Vinculada");
  const agregarPunto = (texto: string) =>
    cambiar((x) => (lineas(x.puntos).includes(texto) ? x : { ...x, puntos: [...lineas(x.puntos), texto].join("\n") }));
  return (
    <Seccion
      id="dec-confirma"
      titulo="Lo que se confirma del a quo"
      sub="Con una revocación o modificación parcial: lo que el Despacho deja como lo decidió el juzgado de primera instancia."
      oculta={!admiteAmpliado(f)}
    >
      <Casilla
        id="dec-confirma-resto"
        checked={f.confirmaResto}
        onChange={(v) => cambiar((x) => ({ ...x, confirmaResto: v }))}
        nota="Agrega un numeral «CONFIRMAR en lo demás la providencia impugnada…»."
      >
        Confirmar en lo demás
      </Casilla>
      <Campo
        class="dec-hijo"
        id="dec-puntos"
        etiqueta="Puntos concretos que se confirman"
        ayuda="Uno por línea, con artículo: «la desvinculación de la ADRES», «la abstención de imponer sanciones por temeridad». El RESUELVE dice «singularmente en lo relativo a…». «Desvincular» (en Otras determinaciones) es una decisión nueva de este Despacho; para confirmar la que ya tomó el a quo use este campo."
      >
        <textarea id="dec-puntos" aria-describedby="dec-puntos-ayuda" rows={3} placeholder="Un punto por línea" value={f.puntos} onInput={(e) => cambiar((x) => ({ ...x, puntos: e.currentTarget.value }))} />
      </Campo>
      {vinculadas.length > 0 && (
        <div class="dec-atajos" role="group" aria-label="Atajos para los puntos que se confirman">
          {vinculadas.map((v) => (
            <Boton key={v.nombre} variante="fantasma" onClick={() => agregarPunto(`la desvinculación de ${v.nombre}`)}>
              + Desvinculación de {v.nombre}
            </Boton>
          ))}
        </div>
      )}
    </Seccion>
  );
}
