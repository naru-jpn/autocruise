import { useState } from "react";
import { CalendarDays, ChevronDown, ChevronLeft, ChevronRight, CircleCheck, CircleX,
  FileText, FolderOpen, History, MapPin, Play, Scan, StepForward } from "lucide-react";
import { Workbench } from "../components/layout/Workbench";
import { Button, IconButton, Row, Tabs } from "../components/ui/Controls";
import { steps } from "./Preview";
import css from "../app/App.module.css";
import demo from "./WorkbenchPreview.module.css";

const source = `name: Search for a stay
steps:
  - tap: { id: destination }
  - type: { into: { id: destination }, text: Kyoto }
  - tap: { id: search_button }
  - expect:
      visible: { id: results_header }
      timeout: 5s`;

function Screen({ selected, failed }: { selected: number; failed: boolean }) {
  return (
    <div className={demo.stage}>
      <div className={demo.screen}>
        <div className={demo.clock}>9:41</div>
        <strong>roam.</strong>
        <div className={demo.sheet}>
          <b>Find your stay</b>
          <div data-id={selected < 2 ? "destination" : undefined}>
            <MapPin /><span><small>Destination</small>{selected === 0 ? "Where to?" : "Kyoto, Japan"}</span>
          </div>
          <div><CalendarDays /><span><small>Dates</small>Apr 12 – 16</span></div>
          <div className={demo.search} data-id={selected === 2 ? "search_button" : undefined}>Search</div>
        </div>
        {failed && <div className={demo.overlay}>
          <div><b>Travel update</b>Check the latest changes to your trip before booking.
            <div className={demo.search}>Got it</div>
          </div>
        </div>}
      </div>
    </div>
  );
}

export function WorkbenchPreview() {
  const [runs, navigate] = useState(false);
  const [editing, edit] = useState(2);
  const [recorded, review] = useState(3);
  const [raw, showSource] = useState(false);
  const selected = runs ? recorded : editing;
  const step = steps[selected]!;
  const failed = runs && selected === 3;
  const open = () => { edit(selected); showSource(false); navigate(false); };
  const select = runs ? review : edit;

  return (
    <Workbench project="roam-e2e" device="iPhone 16 Pro" runs={runs} onNavigate={navigate}
      status={<><span>Sample project · Read only</span>{runs ? "Recorded" : "Preview"} · Step {selected + 1} of 4</>}
      navigator={<>
        <h2 className={css.strip}>{runs ? "History" : "Project"}</h2>
        <div className={css.files}>
          {runs ? <Row selected onClick={() => review(3)}><History /><span>Search for a stay<small>10:42 · 5.59 s</small></span><CircleX className={demo.fail} /></Row>
            : <details open>
              <summary className={demo.folder}><ChevronDown /><FolderOpen />Scenarios</summary>
              <Row selected onClick={() => showSource(false)}><FileText />stay.yaml</Row>
            </details>}
        </div>
      </>}
      editor={<>
        <div className={css.strip}>{runs ? <History /> : <FileText />}{runs ? "Today, 10:42" : "stay.yaml"}</div>
        <div className={demo.path}>{runs ? "Runs / Today / 10:42" : "Scenarios / stay.yaml"}</div>
        <div className={css.toolbar}>
          <h1>Search for a stay</h1>
          {runs ? <strong className={demo.fail}>Failed</strong> : <>
            <Button variant="primary" onClick={() => { navigate(true); review(3); }}><Play />Run sample</Button>
            <Button disabled={selected === 3} onClick={() => edit(selected + 1)}><StepForward />Step</Button>
          </>}
        </div>
        <div className={css.toolbar}>
          {runs ? <><strong>4 steps · 5.59 s</strong><Button onClick={open}>Open in Workspace</Button></> :
            <><Button variant="quiet" aria-pressed={!raw} onClick={() => showSource(false)}>Visual</Button>
              <Button variant="quiet" aria-pressed={raw} onClick={() => showSource(true)}>Source</Button></>}
        </div>
        {raw && !runs ? <div className={css.pad}><pre>{source}</pre></div> :
          <div className={demo.rows}>
            {steps.map(({ action, icon, target, time }, i) => {
              const Icon = runs ? i === 3 ? CircleX : CircleCheck : icon;
              return <Row key={i} selected={selected === i} onClick={() => select(i)}>
                <span>{i + 1}</span>
                <Icon className={runs ? i === 3 ? demo.fail : demo.pass : undefined}
                  aria-label={runs ? i === 3 ? "Failed" : "Passed" : undefined} />
                <span>{action}</span><code>{target}</code>
                {runs && <code className={i === 3 ? demo.fail : undefined}>{time}</code>}
              </Row>;
            })}
          </div>}
      </>}
      details={<Tabs key={String(runs)} label="Step details" defaultValue="step" items={[
        { value: "step", label: failed ? "Failure" : "Properties", content: <div className={css.pad}>
          {failed ? <><h2 className={demo.fail}>Timed out after 5 seconds</h2>
            <p>Expected <code>results_header</code> to be visible. The recorded screen shows “Travel update”.</p></>
            : <><h2>{step.action} · Step {selected + 1} of 4</h2>
              <pre>{source.split("\n")[selected + 2]?.trim()}{selected === 3 && " visible: { id: results_header }"}</pre></>}
        </div> },
        { value: "output", label: "Output", content: <div className={css.pad}>{runs ?
          `Step ${selected + 1} ${failed ? "failed" : "passed"} in ${step.time}` : "No active session"}</div> },
      ]} />}
      inspector={<div className={demo.inspector}>
        <div className={css.toolbar}>{runs ? <History /> : <Scan />}<strong>{runs ? "Recorded" : "Inspect"}</strong>
          <IconButton label="Previous step" disabled={!selected} onClick={() => select(selected - 1)}><ChevronLeft /></IconButton>
          {selected + 1} / 4
          <IconButton label="Next step" disabled={selected === 3} onClick={() => select(selected + 1)}><ChevronRight /></IconButton>
        </div>
        <Screen selected={selected} failed={failed} />
      </div>}
    />
  );
}
