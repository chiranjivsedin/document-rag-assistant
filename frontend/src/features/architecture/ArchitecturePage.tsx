import { useEffect, useState, type ReactNode } from "react";

import { getArchitecture } from "../../api/client";
import type { Architecture } from "../../api/types";
import { describeError, ErrorMessage, type ErrorText } from "../../components/ErrorMessage";
import { Database } from "./Database";
import { Explorer } from "./Explorer";
import { Flow } from "./Flow";
import { FeatureList } from "./parts";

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
  let shown: ReactNode;
  if (flow) shown = <Flow key={flow.id} flow={flow} />;
  else if (section === "database") shown = <Database database={content.database} />;
  else {
    shown = (
      <Overview overview={content.overview} now={{ "language-model": answeringModel, embeddings: embeddingModel }} />
    );
  }
  return (
    <div className="page arch-page">
      <nav className="arch-menu" aria-label="Architecture sections">
        {content.sections.map(({ id, name }) => (
          <button key={id} type="button" aria-current={id === section} onClick={() => setSection(id)}>
            {name}
          </button>
        ))}
      </nav>
      {shown}
    </div>
  );
}

function Overview({ overview, now }: {
  overview: Architecture["overview"];
  now: Record<string, string | undefined>;
}) {
  return (
    <>
      <div className="arch-intro">
        {overview.summary.map((paragraph) => (
          <p key={paragraph}>{paragraph}</p>
        ))}
      </div>
      <Explorer layers={overview.layers} now={now} />
      <section className="panel-card">
        <h3>What leaves our server</h3>
        <ul className="arch-outside">
          {overview.outside.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      </section>
      <FeatureList title="What is built" features={overview.features} />
    </>
  );
}
