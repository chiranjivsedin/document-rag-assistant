import { useRef, useState } from "react";

import type { ArchitectureLayer } from "../../api/types";
import { Connections, DetailPanel, reveal } from "./DetailPanel";
import { Diagram } from "./Diagram";

/** A diagram with the selected component explained beside it. */
export function Explorer({ layers, now = {} }: {
  layers: ArchitectureLayer[];
  now?: Record<string, string | undefined>;
}) {
  const all = layers.flatMap((layer) => layer.components);
  const [selected, setSelected] = useState(all[0]?.id ?? "");
  const component = all.find((c) => c.id === selected);
  const panel = useRef<HTMLElement>(null);

  return (
    <div className="arch-split">
      <Diagram
        layers={layers}
        selected={selected}
        now={now}
        onSelect={(id) => {
          setSelected(id);
          reveal(panel.current);
        }}
      />
      {component && (
        <DetailPanel item={component} panelRef={panel}>
          <Connections component={component} all={all} onSelect={setSelected} />
        </DetailPanel>
      )}
    </div>
  );
}
