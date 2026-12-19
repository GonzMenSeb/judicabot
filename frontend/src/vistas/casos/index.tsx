import { Aviso, Boton, Cargando, Migas, Vacio } from "../../ui";
import type { PropsVista } from "../tipos";
import { IconoProceso } from "./iconos";
import { ListaCasos } from "./ListaCasos";
import { NuevoCaso } from "./NuevoCaso";
import { useCasos } from "./useCasos";
import "./estilos.css";

const MIGAS = [{ texto: "Inicio", href: "#/" }, { texto: "Fallo de tutela de segunda instancia" }];

export default function Casos(_props: PropsVista) {
  const { casos, error, desactualizada, recargar, quitar } = useCasos();

  return (
    <div data-vista="casos">
      <Migas items={MIGAS} />
      <header class="cabeza-proceso">
        <span class="ico" aria-hidden="true">
          <IconoProceso tipo="segunda" />
        </span>
        <h1 class="titulo">Fallos de tutela de segunda instancia</h1>
        <p class="sub">De la carpeta de primera instancia al fallo, con su decisión en el medio.</p>
      </header>
      <NuevoCaso />
      <ListaCasos
        casos={casos ?? []}
        proceso="segunda"
        aviso={
          error ? (
            <Aviso tipo="error" titulo="No se pudieron cargar los casos" acciones={<Boton onClick={recargar}>Reintentar</Boton>}>
              {error}
            </Aviso>
          ) : casos === null ? (
            <Cargando texto="Cargando casos…" />
          ) : undefined
        }
        vacio={<Vacio titulo="Aún no hay casos">Cree uno soltando la carpeta 01PrimeraInstancia.</Vacio>}
        alEliminado={quitar}
        desactualizada={desactualizada}
        alActualizar={recargar}
      />
    </div>
  );
}
