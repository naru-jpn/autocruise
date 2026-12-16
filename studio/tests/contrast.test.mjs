import { readFileSync } from "node:fs";
import { test } from "node:test";
import assert from "node:assert/strict";

const css = readFileSync(new URL("../src/styles/tokens.css", import.meta.url), "utf8");

function luminance(hex) {
  const [r, g, b] = hex.match(/../g).map(pair => {
    const v = parseInt(pair, 16) / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  return r * 0.2126 + g * 0.7152 + b * 0.0722;
}

for (const theme of ["light", "dark"]) {
  test(`${theme} text contrast`, () => {
    const block = css.split(`[data-theme="${theme}"]`)[1].split("}")[0];
    const colors = Object.fromEntries(
      [...block.matchAll(/--([a-z-]+):\s*#([0-9a-f]{6});/gi)].map(([, key, value]) => [key, luminance(value)])
    );
    function check(text, background) {
      const a = colors[text], b = colors[background];
      const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      assert.ok(ratio >= 4.5, `${text} on ${background}: ${ratio}`);
    }
    for (const bg of ["surface", "panel", "hover", "selected"]) {
      for (const fg of ["ink", "secondary", "accent", "success", "warning", "danger"]) check(fg, bg);
    }
    check("on-accent", "accent");
  });
}
