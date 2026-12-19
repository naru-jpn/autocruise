import { useEffect, useState, type ReactNode } from "react";
import { Group, Panel, Separator, useDefaultLayout } from "react-resizable-panels";
import { ChevronDown, ChevronUp, Folder, PanelBottom, PanelLeft, PanelRight, Smartphone } from "lucide-react";
import { Appearance } from "../../app/Appearance";
import { IconButton } from "../ui/Controls";
import css from "./Workbench.module.css";

type Slots = {
  navigator: ReactNode;
  editor: ReactNode;
  details: ReactNode;
  inspector: ReactNode;
};

type Props = Slots & {
  detailsBar?: ReactNode;
  reading?: boolean;
  revealEditor?: object;
  revealPanel?: { pane: keyof Slots };
  project: string;
  device: ReactNode;
  status: ReactNode;
  runs: boolean;
  onNavigate: (runs: boolean) => void;
};

const storage = {
  getItem(key: string) {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  },
  setItem(key: string, value: string) {
    try {
      localStorage.setItem(key, value);
    } catch {
      /* Private browsing */
    }
  },
};

function useMedia(query: string) {
  const [matches, update] = useState(() => matchMedia(query).matches);
  useEffect(() => {
    const media = matchMedia(query);
    const sync = () => update(media.matches);
    sync();
    media.addEventListener("change", sync);
    return () => media.removeEventListener("change", sync);
  }, [query]);
  return matches;
}

function Stack({ editor, details }: Pick<Slots, "editor" | "details">) {
  const { defaultLayout, onLayoutChanged } = useDefaultLayout({
    id: "studio.stack",
    storage,
    onlySaveAfterUserInteractions: true,
  });
  return (
    <Group orientation="vertical" defaultLayout={details ? defaultLayout : undefined} onLayoutChanged={onLayoutChanged}>
      <Panel id="editor" minSize="180px">
        {editor}
      </Panel>
      {details && <Separator className={css.horizontal} aria-label="Resize details" />}
      {details && (
        <Panel id="details" defaultSize="216px" minSize="115px" maxSize="55%">
          {details}
        </Panel>
      )}
    </Group>
  );
}

function Columns({ navigator, editor, inspector }: Omit<Slots, "details">) {
  const id = `studio.columns.${Boolean(navigator)}.${Boolean(inspector)}`;
  const { defaultLayout, onLayoutChanged } = useDefaultLayout({ id, storage });
  return (
    <Group key={id} orientation="horizontal" defaultLayout={defaultLayout} onLayoutChanged={onLayoutChanged}>
      {navigator && (
        <Panel
          id="navigator"
          minSize="180px"
          defaultSize="232px"
          maxSize="30%"
          groupResizeBehavior="preserve-pixel-size"
        >
          {navigator}
        </Panel>
      )}
      {navigator && <Separator className={css.vertical} aria-label="Resize navigator" />}
      <Panel id="center" minSize="432px">
        {editor}
      </Panel>
      {inspector && <Separator className={css.vertical} aria-label="Resize inspector" />}
      {inspector && (
        <Panel
          id="inspector"
          minSize="300px"
          defaultSize="370px"
          maxSize="48%"
          groupResizeBehavior="preserve-pixel-size"
        >
          {inspector}
        </Panel>
      )}
    </Group>
  );
}

export function Workbench({
  detailsBar,
  reading,
  revealEditor,
  revealPanel,
  project,
  device,
  status,
  runs,
  onNavigate,
  ...slots
}: Props) {
  const compact = useMedia("(max-width: 1023px)");
  const short = useMedia("(max-height: 480px)");
  const narrow = useMedia("(max-width: 1439px)");
  const [open, setOpen] = useState(() => ({
    navigator: storage.getItem("studio.navigator") !== "false",
    inspector: storage.getItem("studio.inspector") !== "false",
    details: runs || !detailsBar,
  }));
  const [override, setOverride] = useState(() => storage.getItem("studio.narrowNavigator") === "true");
  const [active, setActive] = useState<keyof Slots>("editor");
  const single = compact || short;
  const showNav = narrow ? override : open.navigator;
  useEffect(() => {
    setActive("editor");
    setOpen((old) => ({ ...old, details: runs || !detailsBar }));
  }, [runs]);
  useEffect(() => {
    if (reading && !runs) setOpen((old) => ({ ...old, details: false }));
  }, [reading, runs]);
  useEffect(() => {
    if (revealEditor) setActive("editor");
  }, [revealEditor]);
  useEffect(() => {
    if (!revealPanel) return;
    setActive(revealPanel.pane);
    if (!single && revealPanel.pane !== "editor") setOpen((old) => ({ ...old, [revealPanel.pane]: true }));
  }, [revealPanel]);
  const toggles = [
    ["navigator", PanelLeft, runs ? "History" : "Project"],
    ["details", PanelBottom, "Details"],
    ["inspector", PanelRight, "Inspector"],
  ] as const;

  function toggle(key: keyof typeof open) {
    if (single) setActive(active === key ? "editor" : key);
    else if (key === "navigator" && narrow) {
      storage.setItem("studio.narrowNavigator", String(!showNav));
      setOverride(!showNav);
    } else {
      if (key !== "details") storage.setItem("studio." + key, String(!open[key]));
      setOpen({ ...open, [key]: !open[key] });
    }
  }

  const panes = {
    navigator: (
      <aside
        className={css.navigator}
        aria-label={runs ? "Run history" : "Project"}
        onClick={(event) => {
          if (single && (event.target as Element).closest("button[aria-pressed]")) setActive("editor");
        }}
      >
        {slots.navigator}
      </aside>
    ),
    editor: (
      <section
        className={css.scroll}
        aria-label={runs ? "Run" : "Editor"}
        onKeyDownCapture={(event) => {
          if (event.key === "Escape" && !single && open.details &&
              (event.target as HTMLElement).matches("[data-row]")) {
            event.preventDefault();
            toggle("details");
          }
        }}
      >
        {slots.editor}
      </section>
    ),
    details: (
      <section
        className={css.details}
        aria-label="Details"
        onKeyDown={(event) => {
          if (event.key === "Escape" && !event.defaultPrevented &&
            !(event.target as HTMLElement).closest("input,textarea,select,[role=dialog],[role=menu]")) {
            toggle("details");
          }
        }}
      >
        <IconButton className={css.collapse} label="Collapse details" onClick={() => toggle("details")}>
          <ChevronDown />
        </IconButton>
        {slots.details}
      </section>
    ),
    inspector: (
      <aside className={css.scroll} aria-label="Inspector">
        {slots.inspector}
      </aside>
    ),
  };

  return (
    <div className={css.shell}>
      <header className={css.head}>
        <strong aria-label="autocruise">
          <span>autocruise</span>
        </strong>
        <nav aria-label="Studio">
          {["Workspace", "Runs"].map((name, i) => (
            <button
              key={name}
              aria-current={runs === Boolean(i) ? "page" : undefined}
              onClick={() => {
                setActive("editor");
                onNavigate(Boolean(i));
              }}
            >
              {name}
            </button>
          ))}
        </nav>
        <span className={css.project}>
          <Folder />
          {project}
        </span>
        <span className={css.device}>
          {typeof device === "string" && <Smartphone />}
          {device}
        </span>
        <Appearance />
      </header>
      <div className={css.tools}>
        {toggles.map(([key, Icon, label]) => (
          <IconButton
            key={key}
            label={label}
            onClick={() => toggle(key)}
            aria-pressed={single ? active === key : key === "navigator" ? showNav : open[key]}
          >
            <Icon />
          </IconButton>
        ))}
        <span>
          {single
            ? active === "editor"
              ? runs
                ? "Run"
                : "Editor"
              : toggles.find(([key]) => key === active)?.[2]
            : "Layout"}
        </span>
      </div>
      <main className={css.main}>
        {single ? (
          panes[active]
        ) : (
          <Columns
            navigator={showNav && panes.navigator}
            inspector={open.inspector && panes.inspector}
            editor={
              <div className={css.stack}>
                <Stack editor={panes.editor} details={open.details && panes.details} />
                {!open.details && (
                  <div className={css.bar}>
                    {detailsBar}
                    <IconButton label="Expand details" onClick={() => toggle("details")}>
                      <ChevronUp />
                    </IconButton>
                  </div>
                )}
              </div>
            }
          />
        )}
      </main>
      <footer className={css.status}>{status}</footer>
    </div>
  );
}
