import { useLayoutEffect, useState } from "react";
import { Check, ChevronDown, Monitor, Moon, Sun } from "lucide-react";
import { Button, Menu, MenuItem } from "../components/ui/Controls";

const themes = { System: Monitor, Light: Sun, Dark: Moon };
type Theme = keyof typeof themes;
const key = "autocruise.studio.theme";

function initialTheme(): Theme {
  try {
    const value = localStorage.getItem(key);
    if (value === "Dark" || value === "Light") return value;
  } catch { /* Storage is optional. */ }
  return "System";
}

export function Appearance() {
  const [theme, setTheme] = useState(initialTheme);
  const Icon = themes[theme];

  useLayoutEffect(() => {
    const dark = matchMedia("(prefers-color-scheme: dark)");
    function apply() {
      const useDark = theme === "Dark" || (theme === "System" && dark.matches);
      document.documentElement.dataset.theme = useDark ? "dark" : "light";
    }
    apply();
    dark.addEventListener("change", apply);
    return () => dark.removeEventListener("change", apply);
  }, [theme]);

  function select(value: Theme) {
    setTheme(value);
    try { localStorage.setItem(key, value); } catch { /* Keep the in-memory choice. */ }
  }

  return (
    <Menu trigger={<Button aria-label={`Appearance: ${theme}`}><Icon />{theme}<ChevronDown /></Button>}>
      {(Object.keys(themes) as Theme[]).map((name) => {
        const Symbol = themes[name];
        return (
          <MenuItem key={name} onSelect={() => select(name)}>
            <Symbol />{name}{name === theme && <Check aria-label="Selected" />}
          </MenuItem>
        );
      })}
    </Menu>
  );
}
