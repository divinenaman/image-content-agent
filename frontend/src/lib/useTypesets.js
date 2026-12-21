import { useEffect, useState } from "react";
import { api } from "../api";

/** The typography presets ([{id, label, about}]), loaded once per component. */
export default function useTypesets() {
  const [list, setList] = useState([]);
  useEffect(() => {
    let alive = true;
    api.typesets()
      .then((x) => alive && setList(x))
      .catch(() => alive && setList([{ id: "brand", label: "Brand fonts", about: "" }]));
    return () => {
      alive = false;
    };
  }, []);
  return list;
}
