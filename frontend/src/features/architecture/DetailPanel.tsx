import { useEffect, type ReactNode, type RefObject } from "react";

import type { ArchitectureComponent, BuildStatus, Explained } from "../../api/types";

export const STATUS: Record<BuildStatus, { label: string; className: string }> = {
  built: { label: "Built", className: "status-indexed" },
  partial: { label: "Partly built", className: "status-processing" },
  planned: { label: "Planned", className: "status-pending" },
  not_built: { label: "Not built", className: "status-pending" },
};

export function StatusBadge({ status }: { status: BuildStatus }) {
  return <span className={`status-badge ${STATUS[status].className}`}>{STATUS[status].label}</span>;
}

/** On a narrow screen the explanation is under the diagram, out of sight: bring it into view. */
export function reveal(panel: HTMLElement | null) {
  if (panel && panel.getBoundingClientRect().top > window.innerHeight * 0.7) panel.scrollIntoView?.({ block: "start" });
}

interface ShellProps {
  name: string;
  badge?: ReactNode;
  files: string[];
  panelRef: RefObject<HTMLElement | null>;
  children: ReactNode;
}

/** The panel beside a diagram: the selected item's name, its explanation, and where it is in the code. */
export function DetailShell({ name, badge, files, panelRef, children }: ShellProps) {
  useEffect(() => {
    if (panelRef.current) panelRef.current.scrollTop = 0; // beside the diagram it scrolls by itself: start at its top
  }, [name, panelRef]);

  return (
    <section
      className="panel-card arch-detail"
      id="arch-detail"
      aria-label="Explanation"
      aria-live="polite"
      ref={panelRef}
    >
      <div className="arch-detail-head">
        <h3>{name}</h3>
        {badge}
      </div>
      {children}
      <div>
        <h4>In the code</h4>
        <ul className="arch-files">
          {files.map((file) => (
            <li key={file}>
              <code>{file}</code>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

interface Props {
  item: Explained;
  panelRef: RefObject<HTMLElement | null>;
  lead?: ReactNode; // right under the first sentence
  children?: ReactNode; // between what it produces and its files
}

/** The explanation of the component or step that is selected. */
export function DetailPanel({ item, panelRef, lead, children }: Props) {
  return (
    <DetailShell name={item.name} badge={<StatusBadge status={item.status} />} files={item.files} panelRef={panelRef}>
      <p>{item.what}</p>
      {lead}
      <div>
        <h4>Why we use it</h4>
        <p>{item.why}</p>
      </div>
      <div>
        <h4>How it works here</h4>
        <ul>
          {item.how.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      </div>
      <div>
        <h4>Receives</h4>
        <p>{item.receives}</p>
      </div>
      <div>
        <h4>Produces</h4>
        <p>{item.produces}</p>
      </div>
      {children}
    </DetailShell>
  );
}

/** What a component works with, from both sides; each name leads to that component. */
export function Connections({ component, all, onSelect }: {
  component: ArchitectureComponent;
  all: ArchitectureComponent[];
  onSelect: (id: string) => void;
}) {
  const connections = [
    ...component.connections.map(({ to, how }) => ({ id: to, how })),
    ...all.flatMap((other) =>
      other.connections.filter(({ to }) => to === component.id).map(({ how }) => ({ id: other.id, how })),
    ),
  ];
  return (
    <div>
      <h4>Works with</h4>
      <ul className="arch-connections">
        {connections.map(({ id, how }) => {
          const other = all.find((c) => c.id === id);
          const outgoing = component.connections.some(({ to }) => to === id);
          return (
            <li key={id}>
              <button type="button" className="arch-connection" onClick={() => onSelect(id)}>
                {other?.name ?? id}
              </button>
              {/* The text describes what the calling side does, so from the other side it needs a subject. */}
              {outgoing ? `: ${how}` : ` uses it: ${how}`}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
