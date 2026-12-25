import type { ArchitectureFeature, ArchitectureGrid, BuildStatus } from "../../api/types";
import { STATUS, StatusBadge } from "./DetailPanel";

/** What is built and what isn't, grouped by status. */
export function FeatureList({ title, features }: { title: string; features: ArchitectureFeature[] }) {
  const statuses = (Object.keys(STATUS) as BuildStatus[]).filter((s) => features.some((f) => f.status === s));
  if (statuses.length === 0) return null;
  return (
    <section className="panel-card">
      <h3>{title}</h3>
      <div className="arch-features">
        {statuses.map((status) => (
          <div key={status}>
            <StatusBadge status={status} />
            <ul>
              {features
                .filter((feature) => feature.status === status)
                .map((feature) => (
                  <li key={feature.name}>
                    <strong>{feature.name}</strong>
                    {feature.note}
                  </li>
                ))}
            </ul>
          </div>
        ))}
      </div>
    </section>
  );
}

export function Grids({ grids }: { grids: ArchitectureGrid[] }) {
  return grids.map((grid) => (
    <section className="panel-card" key={grid.title}>
      <h3>{grid.title}</h3>
      <div className="arch-grid-scroll">
        <table className="arch-grid" aria-label={grid.title}>
          <thead>
            <tr>
              {grid.columns.map((column) => (
                <th key={column} scope="col">{column}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {grid.rows.map(([name, ...cells]) => (
              <tr key={name}>
                <th scope="row">{name}</th>
                {cells.map((cell, index) => (
                  <td key={grid.columns[index + 1]}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  ));
}
