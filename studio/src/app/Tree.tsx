import { ChevronDown, FileText, Folder } from "lucide-react";
import type { Schema } from "../api/client";
import { Row } from "../components/ui/Controls";
import css from "./App.module.css";

type Props = {
  files: Schema["Entry"][];
  current: string;
  issues: Map<string, Schema["Diagnostic"][]>;
  select: (path: string) => void;
  prefix?: string;
  dirty: Set<string>;
};

export function Tree({ issues, files, current, select, dirty, prefix = "" }: Props) {
  const groups = new Map<string, Props["files"]>();
  for (const file of files) {
    const key = file.path.slice(prefix.length).split("/")[0]!;
    const children = groups.get(key) ?? [];
    children.push(file);
    groups.set(key, children);
  }
  return Array.from(groups, ([name, entries]) => {
    const path = prefix + name;
    if (entries[0]?.path === path) {
      const list = issues.get(path)?.filter((d) => d.severity !== "info");
      return (
        <Row key={path} selected={path === current} onClick={() => select(path)}>
          <FileText />
          <span>{name}</span>
          {list?.length ? (
            <small data-severity={list[0]!.severity} aria-label={list.length + " problems"}>
              {list.length}
            </small>
          ) : null}
          {dirty.has(path) && <small aria-label="Unsaved changes">●</small>}
        </Row>
      );
    }
    return (
      <details key={path} open>
        <summary className={css.folder}>
          <ChevronDown />
          <Folder />
          {name}
        </summary>
        <div className={css.indent}>
          <Tree
            issues={issues}
            dirty={dirty}
            files={entries}
            current={current}
            select={select}
            prefix={path + "/"}
          />
        </div>
      </details>
    );
  });
}
