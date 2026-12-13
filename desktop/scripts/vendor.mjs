// Copies xterm.js and its addons from node_modules into src/vendor (the UI has no bundler).
import { copyFileSync, mkdirSync } from "node:fs";

const files = {
  "@xterm/xterm/lib/xterm.js": "xterm.js",
  "@xterm/xterm/css/xterm.css": "xterm.css",
  "@xterm/addon-fit/lib/addon-fit.js": "addon-fit.js",
  "@xterm/addon-web-links/lib/addon-web-links.js": "addon-web-links.js",
  "@xterm/addon-unicode11/lib/addon-unicode11.js": "addon-unicode11.js",
};
mkdirSync("src/vendor", { recursive: true });
for (const [from, to] of Object.entries(files)) copyFileSync(`node_modules/${from}`, `src/vendor/${to}`);
console.log("Vendored xterm.js into src/vendor");
