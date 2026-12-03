// App-wide state: who is signed in, and which project + S3 connection (or PVC) the user works with.
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { api } from "./api";
import type { AppConfig, Connection, Project, Pvc, User } from "./types";

// ---- session -------------------------------------------------------------------------

export interface Session {
  user: User;
  config: AppConfig;
}

export const SessionContext = createContext<Session | null>(null);

export function useSession(): Session {
  const s = useContext(SessionContext);
  if (!s) throw new Error("useSession outside SessionContext");
  return s;
}

// ---- target: project + connection (or PVC) ----------------------------------------------------

export type Destination = "s3" | "pvc";

export interface Target {
  projects: Project[] | null;           // null while loading
  connections: Connection[] | null;
  project: Project | null;
  connection: Connection | null;
  /** PVCs can be chosen only when the kweights operator runs imports. */
  pvcsAvailable: boolean;
  destination: Destination;
  pvcs: Pvc[] | null;                   // null while loading
  pvc: Pvc | null;
  error: string | null;
  setProject: (name: string) => void;
  setConnection: (name: string) => void;
  setDestination: (d: Destination) => void;
  setPvc: (name: string) => void;
  reload: () => void;
}

const TargetContext = createContext<Target | null>(null);
const STORE = "kweights.target";

function remembered(): { project?: string; connection?: string; destination?: Destination; pvc?: string } {
  try {
    return JSON.parse(localStorage.getItem(STORE) || "{}");
  } catch {
    return {};
  }
}

export function TargetProvider({ children }: { children: ReactNode }) {
  const { config } = useSession();
  const pvcsAvailable = config.import_runner === "kweights" && config.connections_source === "kubernetes";
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [pvcLoaded, setPvcLoaded] = useState<{ project: string; list: Pvc[] } | null>(null);
  const [pvcName, setPvcName] = useState<string | null>(remembered().pvc ?? null);
  const [destination, setDestination] = useState<Destination>(remembered().destination ?? "s3");
  const [loaded, setLoaded] = useState<{ project: string; list: Connection[] } | null>(null);
  const [projectName, setProjectName] = useState<string | null>(remembered().project ?? null);
  const [connectionName, setConnectionName] = useState<string | null>(remembered().connection ?? null);
  const [error, setError] = useState<string | null>(null);
  const [generation, setGeneration] = useState(0);

  useEffect(() => {
    let live = true;
    api.projects()
      .then((list) => {
        if (!live) return;
        setProjects(list);
        setError(null);
        setProjectName((current) => (list.some((p) => p.name === current) ? current : list[0]?.name ?? null));
      })
      .catch((e: Error) => live && setError(e.message));
    return () => { live = false; };
  }, [generation]);

  useEffect(() => {
    if (!projectName) return;
    let live = true;
    api.connections(projectName)
      .then((list) => {
        if (!live) return;
        setLoaded({ project: projectName, list });
        setConnectionName((current) => {
          const usable = list.filter((c) => c.usable);
          return usable.some((c) => c.name === current) ? current : usable[0]?.name ?? null;
        });
      })
      .catch((e: Error) => live && setError(e.message));
    return () => { live = false; };
  }, [projectName, projects, generation]);

  useEffect(() => {
    if (!projectName || !pvcsAvailable) return;
    let live = true;
    api.pvcs(projectName)
      .then((list) => {
        if (!live) return;
        setPvcLoaded({ project: projectName, list });
        setPvcName((current) => {
          const usable = list.filter((p) => p.usable);
          return usable.some((p) => p.name === current) ? current : usable[0]?.name ?? null;
        });
      })
      .catch((e: Error) => live && setError(e.message));
    return () => { live = false; };
  }, [projectName, projects, pvcsAvailable, generation]);

  useEffect(() => {
    localStorage.setItem(STORE, JSON.stringify(
      { project: projectName, connection: connectionName, destination, pvc: pvcName }));
  }, [projectName, connectionName, destination, pvcName]);

  const setProject = useCallback((name: string) => {
    setProjectName(name);
    setConnectionName(null);
    setPvcName(null);
  }, []);
  const reload = useCallback(() => setGeneration((g) => g + 1), []);

  const value = useMemo<Target>(() => {
    // Connections of the chosen project; null while they load (a stale list never shows).
    const connections = !projectName ? (projects ? [] : null)
      : loaded?.project === projectName ? loaded.list : null;
    const pvcs = !projectName || !pvcsAvailable ? [] : pvcLoaded?.project === projectName ? pvcLoaded.list : null;
    return {
      projects,
      connections,
      project: projects?.find((p) => p.name === projectName) ?? null,
      connection: connections?.find((c) => c.name === connectionName) ?? null,
      pvcsAvailable,
      destination: pvcsAvailable ? destination : "s3",
      pvcs,
      pvc: pvcs?.find((p) => p.name === pvcName) ?? null,
      error,
      setProject,
      setConnection: setConnectionName,
      setDestination,
      setPvc: setPvcName,
      reload,
    };
  }, [projects, loaded, projectName, connectionName, pvcsAvailable, destination, pvcLoaded, pvcName, error,
    setProject, reload]);

  return <TargetContext.Provider value={value}>{children}</TargetContext.Provider>;
}

export function useTarget(): Target {
  const t = useContext(TargetContext);
  if (!t) throw new Error("useTarget outside TargetProvider");
  return t;
}

// ---- theme -------------------------------------------------------------------------------

const THEME = "kweights.theme";

export function initialDark(): boolean {
  const saved = localStorage.getItem(THEME);
  if (saved) return saved === "dark";
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;
}

export function applyTheme(dark: boolean, remember = false): void {
  document.documentElement.classList.toggle("pf-v6-theme-dark", dark);
  if (remember) localStorage.setItem(THEME, dark ? "dark" : "light");
}
