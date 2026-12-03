import {
  Bullseye, EmptyState, EmptyStateBody, Nav, NavItem, NavList, Page, PageSidebar, PageSidebarBody, SkipToContent,
  Spinner,
} from "@patternfly/react-core";
import { ExclamationCircleIcon, LockIcon } from "@patternfly/react-icons";
import { useEffect, useState } from "react";
import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";

import { api } from "./api";
import { AppMasthead } from "./components/AppMasthead";
import { ToastProvider } from "./components/Toasts";
import { applyTheme, initialDark, SessionContext, TargetProvider, type Session } from "./context";
import { ActivityPage } from "./pages/ActivityPage";
import { ImportPage } from "./pages/ImportPage";
import { ModelsPage } from "./pages/ModelsPage";

const MAIN_ID = "ml-main";
const PAGES = [["/import", "Import"], ["/models", "Models"], ["/activity", "Activity"]];

export function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [notAllowed, setNotAllowed] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dark, setDark] = useState(initialDark);
  const { pathname } = useLocation();

  useEffect(() => {
    (async () => {
      try {
        const user = await api.me();
        if (!user.allowed) {
          setNotAllowed(user.username);
          return;
        }
        setSession({ user, config: await api.config() });
      } catch (e) {
        setError((e as Error).message);
      }
    })();
  }, []);

  const toggleTheme = () => {
    applyTheme(!dark, true);
    setDark(!dark);
  };

  if (error) {
    return (
      <Bullseye>
        <EmptyState titleText="kweights is not available" icon={ExclamationCircleIcon} status="danger">
          <EmptyStateBody>{error}</EmptyStateBody>
        </EmptyState>
      </Bullseye>
    );
  }
  if (notAllowed) {
    return (
      <Bullseye>
        <EmptyState titleText="No access to kweights" icon={LockIcon}>
          <EmptyStateBody>
            You are signed in as <strong>{notAllowed}</strong>, but your account is not in a group that may
            use kweights. Ask your platform team to add you.
          </EmptyStateBody>
        </EmptyState>
      </Bullseye>
    );
  }
  if (!session) {
    return <Bullseye><Spinner aria-label="Loading kweights" /></Bullseye>;
  }

  const sidebar = (
    <PageSidebar>
      <PageSidebarBody>
        <Nav aria-label="Pages">
          <NavList>
            {PAGES.map(([to, label]) => (
              <NavItem key={to} itemId={to} to={to} isActive={pathname.startsWith(to)}
                component={(props) => <Link {...props} to={to} />}>
                {label}
              </NavItem>
            ))}
          </NavList>
        </Nav>
      </PageSidebarBody>
    </PageSidebar>
  );

  return (
    <SessionContext.Provider value={session}>
      <ToastProvider>
        <TargetProvider>
          <Page
            masthead={<AppMasthead dark={dark} onToggleTheme={toggleTheme} />}
            sidebar={sidebar}
            isManagedSidebar
            skipToContent={<SkipToContent href={`#${MAIN_ID}`}>Skip to content</SkipToContent>}
            mainContainerId={MAIN_ID}
          >
            <Routes>
              <Route path="/" element={<Navigate to="/import" replace />} />
              <Route path="/import" element={<ImportPage />} />
              <Route path="/models" element={<ModelsPage />} />
              <Route path="/activity" element={<ActivityPage />} />
              <Route path="*" element={<Navigate to="/import" replace />} />
            </Routes>
          </Page>
        </TargetProvider>
      </ToastProvider>
    </SessionContext.Provider>
  );
}
