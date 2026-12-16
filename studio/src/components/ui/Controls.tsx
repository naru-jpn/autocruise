import type { ComponentProps, ReactElement, ReactNode } from "react";
import * as Dropdown from "@radix-ui/react-dropdown-menu";
import * as Hint from "@radix-ui/react-tooltip";
import * as RadixTabs from "@radix-ui/react-tabs";
import styles from "./Controls.module.css";

type ButtonProps = ComponentProps<"button"> & {
  variant?: "standard" | "primary" | "quiet";
};

export function Button({ variant = "standard", className = "", ...props }: ButtonProps) {
  return (
    <button type="button" className={`${styles.button} ${className}`} data-variant={variant} {...props} />
  );
}

export const TooltipProvider = Hint.Provider;

export function Tooltip({ label, children }: { label: string; children: ReactElement }) {
  return (
    <Hint.Root>
      <Hint.Trigger asChild>{children}</Hint.Trigger>
      <Hint.Portal>
        <Hint.Content className={styles.tooltip} sideOffset={6} collisionPadding={8}>
          {label}
        </Hint.Content>
      </Hint.Portal>
    </Hint.Root>
  );
}

export function IconButton({ label, children, ...props }: ButtonProps & { label: string }) {
  return (
    <Tooltip label={label}>
      <Button variant="quiet" aria-label={label} {...props}>{children}</Button>
    </Tooltip>
  );
}

export function Menu({ trigger, children }: { trigger: ReactElement; children: ReactNode }) {
  return (
    <Dropdown.Root>
      <Dropdown.Trigger asChild>{trigger}</Dropdown.Trigger>
      <Dropdown.Portal>
        <Dropdown.Content align="end" sideOffset={6} collisionPadding={8} className={styles.menu}>
          {children}
        </Dropdown.Content>
      </Dropdown.Portal>
    </Dropdown.Root>
  );
}

export function MenuItem(props: ComponentProps<typeof Dropdown.Item>) {
  return <Dropdown.Item className={styles.item} {...props} />;
}

export function Tabs({ label, items, ...props }: ComponentProps<typeof RadixTabs.Root> & {
  label: string;
  items: { value: string; label: string; content: ReactNode; disabled?: boolean }[];
}) {
  return (
    <RadixTabs.Root {...props}>
      <RadixTabs.List className={styles.tabs} aria-label={label}>
        {items.map(({ value, label, disabled }) => (
          <RadixTabs.Trigger className={styles.tab} value={value} disabled={disabled} key={value}>
            {label}
          </RadixTabs.Trigger>
        ))}
      </RadixTabs.List>
      {items.map(({ value, content }) => (
        <RadixTabs.Content key={value} value={value}>{content}</RadixTabs.Content>
      ))}
    </RadixTabs.Root>
  );
}

export function Row({ selected, children, ...props }: ComponentProps<"button"> & { selected: boolean }) {
  return (
    <button type="button" className={styles.row} aria-pressed={selected} {...props}>
      {children}
    </button>
  );
}
