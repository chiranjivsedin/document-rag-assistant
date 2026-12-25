import { useRef, useState } from "react";

import type { ArchitectureDatabase, ArchitectureTable } from "../../api/types";
import { DetailShell, reveal } from "./DetailPanel";

const LINK = { foreign_key: "Foreign key", same_value: "Same file path" };

/** The tables, grouped, with the selected one explained beside them. */
export function Database({ database }: { database: ArchitectureDatabase }) {
  const all = database.groups.flatMap((group) => group.tables);
  const [selected, setSelected] = useState(all[0]?.name ?? "");
  const table = all.find((t) => t.name === selected);
  const panel = useRef<HTMLElement>(null);

  return (
    <>
      <div className="arch-intro">
        <p>{database.intro}</p>
      </div>

      <div className="arch-split">
        <div className="arch-diagram">
          <p className="hint">
            Select a table to see what it holds. A solid line is a foreign key. A dashed line is a shared value.
          </p>
          <div className="arch-tables">
            {database.groups.map((group) => (
              <section key={group.name} aria-label={group.name}>
                <h3>{group.name}</h3>
                {group.tables.map((t, index) => (
                  <div key={t.name}>
                    {index > 0 && <TableJoin one={group.tables[index - 1]} other={t} />}
                    <button
                      type="button"
                      className="arch-node arch-table"
                      aria-pressed={t.name === selected}
                      aria-controls="arch-detail"
                      onClick={() => {
                        setSelected(t.name);
                        reveal(panel.current);
                      }}
                    >
                      <span className="arch-node-name">{t.name}</span>
                      <span className="arch-node-tagline">{t.tagline}</span>
                    </button>
                  </div>
                ))}
              </section>
            ))}
          </div>
        </div>
        {table && (
          <DetailShell name={table.name} files={table.files} panelRef={panel}>
            <p>{table.what}</p>
            <div>
              <h4>Why we have it</h4>
              <p>{table.why}</p>
            </div>
            <div>
              <h4>Main columns</h4>
              <dl className="arch-columns">
                {table.columns.map(({ name, note }) => (
                  <div key={name}>
                    <dt>{name}</dt>
                    <dd>{note}</dd>
                  </div>
                ))}
              </dl>
            </div>
            <TableLinks table={table} all={all} onSelect={setSelected} />
            <div>
              <h4>Written by</h4>
              <p>{table.written_by}</p>
            </div>
            <div>
              <h4>Read by</h4>
              <p>{table.read_by}</p>
            </div>
          </DetailShell>
        )}
      </div>

      {database.notes.map(({ title, lines }) => (
        <section className="panel-card" key={title}>
          <h3>{title}</h3>
          <ul className="arch-outside">
            {lines.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </section>
      ))}
    </>
  );
}

/** The line between two neighbouring tables, whichever of them holds the link. */
function TableJoin({ one, other }: { one: ArchitectureTable; other: ArchitectureTable }) {
  const link = one.links.find((l) => l.to === other.name) ?? other.links.find((l) => l.to === one.name);
  if (!link) return null;
  return <div className={`arch-join arch-join-${link.kind}`}>{LINK[link.kind]}</div>;
}

/** A table's links from both sides; each name leads to that table. */
function TableLinks({ table, all, onSelect }: {
  table: ArchitectureTable;
  all: ArchitectureTable[];
  onSelect: (name: string) => void;
}) {
  const links = [
    ...table.links.map((link) => ({ ...link, name: link.to })),
    ...all.flatMap((t) => t.links.filter((link) => link.to === table.name).map((link) => ({ ...link, name: t.name }))),
  ];
  if (links.length === 0) return null;
  return (
    <div>
      <h4>Linked to</h4>
      <ul className="arch-connections">
        {links.map(({ name, kind, how }) => (
          <li key={name}>
            <button type="button" className="arch-connection" onClick={() => onSelect(name)}>
              {name}
            </button>
            {` (${LINK[kind].toLowerCase()}): ${how}`}
          </li>
        ))}
      </ul>
    </div>
  );
}
