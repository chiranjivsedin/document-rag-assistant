import { useRef, useState } from "react";

import type { ArchitectureFlow } from "../../api/types";
import { DetailPanel, reveal } from "./DetailPanel";
import { FeatureList, FolderGuide, Grids } from "./parts";

/** A process as numbered steps, with the selected step explained beside them. */
export function Flow({ flow }: { flow: ArchitectureFlow }) {
  const [current, setCurrent] = useState(0);
  const panel = useRef<HTMLElement>(null);
  const step = flow.steps[current];

  return (
    <>
      <div className="arch-intro">
        <p>{flow.intro}</p>
      </div>

      <div className="arch-split">
        <div className="arch-diagram">
          <p className="hint">Select a step to see what happens in it, or go through them with Next.</p>
          <ol className="arch-steps">
            {flow.steps.map((s, index) => (
              <li key={s.id}>
                <button
                  type="button"
                  className="arch-node arch-step"
                  aria-pressed={index === current}
                  aria-controls="arch-detail"
                  onClick={() => {
                    setCurrent(index);
                    reveal(panel.current);
                  }}
                >
                  <span className="arch-step-number">{index + 1}</span>
                  <span className="arch-node-name">{s.name}</span>
                  <span className="arch-node-tagline">{s.tagline}</span>
                </button>
              </li>
            ))}
          </ol>
        </div>
        {step && (
          <DetailPanel
            item={step}
            panelRef={panel}
            lead={
              <>
                <div className="arch-example">
                  <h4>In the example</h4>
                  <p>{step.example}</p>
                </div>
                <div className="arch-step-buttons">
                  <button
                    type="button"
                    className="button button-small"
                    disabled={current === 0}
                    onClick={() => setCurrent(current - 1)}
                  >
                    Previous
                  </button>
                  <button
                    type="button"
                    className="button button-small"
                    disabled={current === flow.steps.length - 1}
                    onClick={() => setCurrent(current + 1)}
                  >
                    Next
                  </button>
                </div>
              </>
            }
          />
        )}
      </div>

      {flow.folders && <FolderGuide folders={flow.folders} />}
      <Grids grids={flow.grids} />

      <section className="panel-card">
        <h3>When something goes wrong</h3>
        <dl className="arch-safeguards">
          {flow.safeguards.map(({ problem, handling }) => (
            <div key={problem}>
              <dt>{problem}</dt>
              <dd>{handling}</dd>
            </div>
          ))}
        </dl>
      </section>

      <FeatureList title="Still missing" features={flow.features} />
    </>
  );
}
