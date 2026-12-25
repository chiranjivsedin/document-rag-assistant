import { Fragment, type CSSProperties } from "react";

import type { ArchitectureComponent, ArchitectureLayer } from "../../api/types";

interface Props {
  layers: ArchitectureLayer[];
  selected: string;
  now: Record<string, string | undefined>; // what a component is running at the moment, by its id
  onSelect: (id: string) => void;
}

/** The system as rows of buttons, joined by lines from each component to the ones it uses in the next row. */
export function Diagram({ layers, selected, now, onSelect }: Props) {
  const all = layers.flatMap((layer) => layer.components);
  const linked = new Set(
    all.flatMap((c) => c.connections.flatMap(({ to }) => (c.id === selected ? [to] : to === selected ? [c.id] : []))),
  );
  return (
    <div className="arch-diagram">
      <p className="hint">Select a box to see what it does. The boxes it works with are outlined.</p>
      {layers.map((layer, index) => (
        <Fragment key={layer.name}>
          {index > 0 && <Links from={layers[index - 1].components} to={layer.components} selected={selected} />}
          <section className="arch-layer" aria-label={layer.name}>
            <h3>{layer.name}</h3>
            <div className="arch-row" style={{ "--columns": layer.components.length } as CSSProperties}>
              {layer.components.map((component) => (
                <button
                  key={component.id}
                  type="button"
                  className={linked.has(component.id) ? "arch-node arch-node-linked" : "arch-node"}
                  aria-pressed={component.id === selected}
                  aria-controls="arch-detail"
                  onClick={() => onSelect(component.id)}
                >
                  <span className="arch-node-name">{component.name}</span>
                  <span className="arch-node-tagline">{component.tagline}</span>
                  {now[component.id] && <span className="arch-node-now">Now: {now[component.id]}</span>}
                </button>
              ))}
            </div>
          </section>
        </Fragment>
      ))}
    </div>
  );
}

/** Lines between two neighbouring rows. Both rows have equal columns, so a box's middle is known without measuring. */
function Links({ from, to, selected }: {
  from: ArchitectureComponent[];
  to: ArchitectureComponent[];
  selected: string;
}) {
  const middle = (index: number, row: ArchitectureComponent[]) => ((index + 0.5) / row.length) * 100;
  const lines = from.flatMap((source, i) =>
    to.flatMap((target, j) =>
      source.connections.some((connection) => connection.to === target.id)
        ? [{
            key: `${source.id}-${target.id}`,
            on: source.id === selected || target.id === selected,
            path: `M${middle(i, from)} 0C${middle(i, from)} 25 ${middle(j, to)} 15 ${middle(j, to)} 40`,
          }]
        : [],
    ),
  );
  lines.sort((a, b) => Number(a.on) - Number(b.on)); // the selected box's lines are drawn over the others
  return (
    <svg className="arch-links" viewBox="0 0 100 40" preserveAspectRatio="none" aria-hidden="true" focusable="false">
      {lines.map((line) => (
        <path key={line.key} d={line.path} className={line.on ? "arch-link-on" : undefined} />
      ))}
    </svg>
  );
}
