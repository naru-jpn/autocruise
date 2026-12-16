import { useState } from "react";
import { Check, CircleCheck, CircleX, ListRestart, MousePointer2, Play, RotateCcw, StepForward, TriangleAlert, Type } from "lucide-react";
import { Appearance } from "../app/Appearance";
import { Button, IconButton, Row, Tabs } from "../components/ui/Controls";
import css from "./Preview.module.css";

export const steps = [
  { action: "Tap", icon: MousePointer2, target: "destination", time: "124 ms" },
  { action: "Type", icon: Type, target: "Kyoto", time: "318 ms" },
  { action: "Tap", icon: MousePointer2, target: "search_button", time: "149 ms" },
  { action: "Expect", icon: CircleCheck, target: "results_header", time: "5.00 s" },
];

export function Preview() {
  const [selected, select] = useState(2);
  const [review, setReview] = useState(false);
  const step = steps[selected]!;
  const failed = review && selected === 3;
  function reset() {
    select(2);
    setReview(false);
  }

  return (
    <div className={css.preview}>
      <header>
        <strong>autocruise</strong><span>/</span>Design system
        <div className={css.push}><Appearance /></div>
      </header>
      <main>
        <section>
          <div className={css.toolbar}>
            <h1>Search for a stay</h1>
            <IconButton label="Reset preview" onClick={reset}><RotateCcw /></IconButton>
            <Button disabled={selected === 3} onClick={() => select(selected + 1)}>
              <StepForward />Step
            </Button>
            <Button variant="primary" onClick={() => { setReview(true); select(3); }}>
              <Play />Run sample
            </Button>
          </div>
          <div className={css.rows}>
            {steps.map(({ action, icon, target, time }, index) => {
              const Icon = review ? (index === 3 ? CircleX : CircleCheck) : icon;
              const status = index === 3 ? "Failed" : "Passed";
              return (
                <Row key={index} selected={index === selected} onClick={() => select(index)}>
                  <span>{index + 1}</span>
                  <Icon className={review ? (index === 3 ? css.fail : css.pass) : css.muted}
                    aria-label={review ? status : undefined} />
                  <span>{action}</span><code>{target}</code>
                  {review && <code className={index === 3 ? css.fail : css.muted}>{time}</code>}
                </Row>
              );
            })}
          </div>
          <Tabs label="Step details" defaultValue="properties" items={[
            { label: "Properties", value: "properties", content:
              <div className={css.detail}>
                <h2>Step {selected + 1} · {step.action}</h2>
                <code>{step.action === "Type" ? "text" : "id"}: {step.target}</code>
              </div> },
            { label: "Output", value: "output", content:
              <div className={css.detail} role="status">
                {!review ? "Run the sample to see its output." : failed ?
                  <span className={css.fail}>Timed out waiting for results_header.</span> :
                  <span className={css.pass}>Passed in {step.time}</span>}
              </div> },
          ]} />
        </section>
        <aside>
          <h2>Run status</h2>
          <div className={css.pass}><Check />Passed</div>
          <div className={css.warn}><TriangleAlert />Recovered</div>
          <div className={css.fail}><CircleX />Failed</div>
          <div className={css.muted}><ListRestart />Pending</div>
          <h2>Controls</h2>
          <div><Button onClick={reset}>Reset</Button><Button disabled>Pause</Button></div>
          <p>Sample data only. No device connected.</p>
        </aside>
      </main>
    </div>
  );
}
