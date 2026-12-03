import "@patternfly/react-core/dist/styles/base.css";
import "./app.css";

import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import { App } from "./App";
import { applyTheme, initialDark } from "./context";

applyTheme(initialDark());

createRoot(document.getElementById("root")!).render(
  <BrowserRouter>
    <App />
  </BrowserRouter>,
);
