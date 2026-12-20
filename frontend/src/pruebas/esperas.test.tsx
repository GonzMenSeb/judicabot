import { render, screen } from "@testing-library/preact";
import { useEffect, useState } from "preact/hooks";
import { expect, it } from "vitest";

function Tardia() {
  const [lista, setLista] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setLista(true), 1200);
    return () => clearTimeout(t);
  }, []);
  return lista ? <p>Lista</p> : <p>Cargando…</p>;
}

it("las esperas asíncronas aguantan más de un segundo: en un host lento un chunk perezoso tarda en cargar y transformarse", async () => {
  render(<Tardia />);
  expect(await screen.findByText("Lista")).toBeTruthy();
});
