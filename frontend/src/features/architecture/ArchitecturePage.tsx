import { useEffect, useRef, useState } from "react";

import { getArchitecture } from "../../api/client";
import type { Architecture, BuildStatus } from "../../api/types";
import { describeError, ErrorMessage, type ErrorText } from "../../components/ErrorMessage";
import { Connections, DetailPanel, reveal, STATUS, StatusBadge } from "./DetailPanel";
import { Diagram } from "./Diagram";
import { Flow } from "./Flow";

interface Props {
  active: boolean; // the tab is open: the text is only asked for then
  answeringModel?: string;
  embeddingModel?: string;
}

/** How the application works, for administrators. The text comes from the server, which refuses everyone else. */
export function ArchitecturePage({ active, answeringModel, embeddingModel }: Props) {
  const [content, setContent] = useState<Architecture | null>(null);
  const [error, setError] = useState<ErrorText | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [section, setSection] = useState("overview");
  const loaded = content !== null;

  useEffect(() => {
    if (!active || loaded) return;
    const controller = new AbortController();
    setError(null);
    getArchitecture(controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) setContent(result);
      })
      .catch((problem: unknown) => {
        if (!controller.signal.aborted) setError(describeError(problem));
      });
    return () => controller.abort();
  }, [active, loaded, attempt]);

  if (error) {
    return (
      <div className="page">
        <ErrorMessage error={error} />
        <div>
          <button type="button" className="button" onClick={() => setAttempt((n) => n + 1)}>
            Try again
          </button>
        </div>
      </div>
    );
  }
  if (!content) {
    return (
      <div className="page">
        <p className="muted" role="status">Loading…</p>
      </div>
    );
  }
  const flow = content.flows.find((f) => f.id === section);
  return (
    <div className="page arch-page">
      <nav className="arch-menu" aria-label="Architecture sections">
        {[{ id: "overview", name: "Overview" }, ...content.flows].map(({ id, name }) => (
          <button key={id} type="button" aria-current={id === section} onClick={() => setSection(id)}>
            {name}
          </button>
        ))}
      </nav>
      {flow ? (
        <Flow key={flow.id} flow={flow} />
      ) : (
        <Overview
          overview={content.overview}
          now={{ "language-model": answeringModel, embeddings: embeddingModel }}
        />
      )}
    </div>
  );
}

function Overview({ overview, now }: {
  overview: Architecture["overview"];
  now: Record<string, string | undefined>;
}) {
  const all = overview.layers.flatMap((layer) => layer.components);
  const [selected, setSelected] = useState(all[0]?.id ?? "");
  const component = all.find((c) => c.id === selected);
  const panel = useRef<HTMLElement>(null);

  function select(id: string) {
    setSelected(id);
    reveal(panel.current);
  }

  const statuses = (Object.keys(STATUS) as BuildStatus[]).filter((s) => overview.features.some((f) => f.status === s));
  return (
    <>
      <div className="arch-intro">
        {overview.summary.map((paragraph) => (
          <p key={paragraph}>{paragraph}</p>
        ))}
      </div>

      <div className="arch-split">
        <Diagram layers={overview.layers} selected={selected} now={now} onSelect={select} />
        {component && (
          <DetailPanel item={component} panelRef={panel}>
            <Connections component={component} all={all} onSelect={setSelected} />
          </DetailPanel>
        )}
      </div>

      <section className="panel-card">
        <h3>What leaves our server</h3>
        <ul className="arch-outside">
          {overview.outside.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      </section>

      <section className="panel-card">
        <h3>What is built</h3>
        <div className="arch-features">
          {statuses.map((status) => (
            <div key={status}>
              <StatusBadge status={status} />
              <ul>
                {overview.features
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
    </>
  );
}
