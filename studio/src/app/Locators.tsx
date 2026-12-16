import {combine} from "../documents/conditions";
import {map} from "../documents/structure";
import {NewDefinition} from "../editor/Library";
import {pickedTarget} from "./locatorView";
import { createContext, useContext, useEffect, useState } from "react";
import { Check, Copy } from "lucide-react";
import { client, unwrap, type Schema } from "../api/client";
import { Button, IconButton } from "../components/ui/Controls";
import { relativePoint, type Item, type Point } from "./hitTest";
import { AddStep } from "../editor/AddStep";
import type { Steps } from "../editor/useSteps";
import { title } from "../documents/outline";
import { actionsFor, count, locatorView, reason, type PickAction } from "./locatorView";
import css from "./Picker.module.css";

export const InspectorSteps = createContext<Steps | undefined>(undefined);

type Candidate = Schema["Candidate"];
type Result = { item: Item; candidates?: Candidate[]; failed?: boolean };

export function useLocators(item: Item | undefined, elements: Item[]) {
  const [result, set] = useState<Result>();
  const [attempt, retry] = useState(0);
  const [preview, show] = useState<Candidate>();
  const [feedback, report] = useState<{ candidate: Candidate; failed: boolean }>();
  useEffect(() => {
    set(undefined);
    show(undefined);
    report(undefined);
    if (!item) return;
    const controller = new AbortController();
    const signal = controller.signal;
    client.POST("/locators", { body: { selected: item.index, elements }, signal })
      .then(response => {
        if (!signal.aborted) set({ item, candidates: unwrap(response) });
      }).catch(() => {
        if (!signal.aborted) set({ item, failed: true });
      });
    return () => controller.abort();
  }, [item, elements, attempt]);

  useEffect(() => {
    if (!feedback) return;
    const timer = setTimeout(() => report(undefined), feedback.failed ? 4500 : 1500);
    return () => clearTimeout(timer);
  }, [feedback]);

  async function copy(candidate: Candidate) {
    try {
      await navigator.clipboard.writeText(candidate.yaml);
      report({ candidate, failed: false });
    } catch {
      report({ candidate, failed: true });
    }
  }
  const current = result?.item === item ? result : undefined;
  const candidates = current?.candidates;
  return { candidates, ...locatorView(candidates, preview), show, copy, feedback,
    failed: current?.failed, retry: () => retry(n => n + 1) };
}

type State = ReturnType<typeof useLocators>;
export function Locators({ state, item, point }: { state: State; item: Item; point?: Point }) {
  const { candidates, primary, feedback, show } = state;
  const steps = useContext(InspectorSteps);
  const author=steps?.model&&!steps.v.source?steps:undefined;
  const editable = author?.model?.root.has("fail")?undefined:author;
  const [pick, setPick] = useState<{
    candidate: Candidate; verb: PickAction; model: Steps["model"];
  }>();
  function row(candidate: Candidate) {
    const { yaml, target } = candidate;
    const status = feedback?.candidate === candidate ? feedback : undefined;
    return <div className={css.locator} key={yaml}
      onMouseEnter={() => show(candidate)} onMouseLeave={() => show(undefined)}
      onFocus={() => show(candidate)} onBlur={() => show(undefined)}>
      <div className={css.summary}>
        <strong>{candidate.recommended ? "Recommended" : target.index != null ? "Position-based" :
          candidate === primary ? "No recommendation" : "Alternative"}</strong>
        <span>{count(candidate)}</span>
      </div>
      <div className={css.snippet}>
        <code>{yaml}</code>
        <IconButton label={status && !status.failed ? "Copied" : "Copy locator"}
          onClick={() => void state.copy(candidate)}>{status && !status.failed ? <Check /> : <Copy />}</IconButton>
      </div>
      <span role="status">{status?.failed ? "Copy failed. Select the YAML and copy it manually." : reason(candidate, item.text)}</span>
      {editable && <div className={css.actions} role="group" aria-label="Add step from locator">
        <span>Add step</span>
        {actionsFor(candidate, item).map(verb =>
          <Button key={verb} onClick={() => setPick({ candidate, verb, model: editable.model })}>{title(verb)}</Button>)}
      </div>}
      {author&&<details>
        <summary>Use as condition</summary>
        {author.current?.verb==="expect"&&<Button variant="quiet" onClick={()=>{
          const previous=map(author.current!.node.get("expect",true)?.toJSON());
          author.patch({expect:combine(previous,{visible:pickedTarget(candidate)})},author.index);
        }}>Add to Expect {author.index!+1}</Button>}
        {author.doc.base.kind==="handler"&&<Button variant="quiet" onClick={()=>{
          const previous=map(author.model!.root.get("when",true)?.toJSON());
          author.patch({when:combine(previous,{visible:pickedTarget(candidate)})});
        }}>Add to When</Button>}
        <NewDefinition target={pickedTarget(candidate)}/>
      </details>}
    </div>;
  }
  return <section aria-label="Locator" className={css.locators}>
    {state.failed ? <>Could not check locators. <Button onClick={state.retry}>Retry</Button></> :
      !candidates ? "Checking locators…" : !primary ? "No usable locator on this screen." : <>
        {primary.target.index != null && <strong>No recommended locator</strong>}
        {row(primary)}
        {steps?.model && steps.v.source &&
          <Button variant="quiet" onClick={() => steps.mode(false)}>Switch to Steps to insert</Button>}
        {editable && pick && pick.model === editable.model && candidates.includes(pick.candidate) &&
          <AddStep steps={editable} at={editable.v.insertion ?? editable.rows.length}
            picked={{ ...pick, at: relativePoint(item.frame, point) }} close={() => setPick(undefined)} />}
        {item.disabled && <div>This element is disabled. Tap and Type cannot use it now.</div>}
        {candidates.length > 1 && <details onToggle={e => { if (!e.currentTarget.open) show(undefined); }}>
          <summary>Other locators ({candidates.length - 1})</summary>
          {candidates.filter(c => c !== primary).map(row)}
        </details>}
      </>}
  </section>;
}
