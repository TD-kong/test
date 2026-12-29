# Architecture
`index.html` is the static shell. `js/app.js` owns application state and view transitions. `parser.js` decodes files and extracts DOM data using DOMParser. `storage.js` manages bounded localStorage history. `io-handler.js` handles JSON/CSV and a dependency-free ZIP Store writer. `gas-client.js` provides GAS transport and merge helpers. `ui.js` renders untrusted values using createElement/textContent. Assets use `./` relative paths for GitHub Pages subpaths.

## Security
Parsed documents are never inserted into the active document. Scripts, iframes and event attributes are inspected as inert strings/DOM nodes only. Result UI uses textContent; unsafe URLs are shown as text, not links. GAS URLs are HTTPS script.google.com only.
