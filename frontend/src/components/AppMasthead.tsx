import {
  Button, Dropdown, DropdownItem, DropdownList, Masthead, MastheadBrand, MastheadContent, MastheadLogo,
  MastheadMain, MastheadToggle, MenuToggle, PageContext, PageToggleButton, Toolbar, ToolbarContent, ToolbarGroup, ToolbarItem,
} from "@patternfly/react-core";
import {
  RhUiDarkModeIcon, RhUiLightModeIcon, RhUiMenuBarsIcon, RhUiPanelCloseIcon, RhUiPanelOpenIcon,
} from "@patternfly/react-icons";
import { useContext, useState } from "react";
import { Link } from "react-router-dom";

import { useSession } from "../context";

export function AppMasthead({ dark, onToggleTheme }: { dark: boolean; onToggleTheme: () => void }) {
  const { user, config } = useSession();
  const [open, setOpen] = useState(false);
  // Like the OpenShift console: menu bars at rest; on hover or focus, an arrow that says what a
  // click does (close the menu, or open it).
  const { isSidebarOpen } = useContext(PageContext);
  return (
    <Masthead>
      <MastheadMain>
        <MastheadToggle>
          <PageToggleButton variant="plain" className="ml-nav-toggle"
            aria-label={isSidebarOpen ? "Hide the side menu" : "Show the side menu"}>
            <span className="ml-nav-icon-rest"><RhUiMenuBarsIcon /></span>
            <span className="ml-nav-icon-hover">{isSidebarOpen ? <RhUiPanelCloseIcon /> : <RhUiPanelOpenIcon />}</span>
          </PageToggleButton>
        </MastheadToggle>
        <MastheadBrand>
          <MastheadLogo component={(props) => <Link {...props} to="/import" />} className="ml-brand">
            <img src="/masthead-icon.svg" alt="" />
            <span>k<span className="ml-accent">weights</span></span>
          </MastheadLogo>
        </MastheadBrand>
      </MastheadMain>
      <MastheadContent>
        <Toolbar isFullHeight isStatic>
          <ToolbarContent>
            <ToolbarGroup align={{ default: "alignEnd" }}>
              <ToolbarItem>
                <Button variant="plain" className="ml-theme-toggle" onClick={onToggleTheme}
                  aria-label={dark ? "Use the light theme" : "Use the dark theme"}
                  icon={dark ? <RhUiLightModeIcon /> : <RhUiDarkModeIcon />} />
              </ToolbarItem>
              <ToolbarItem>
                <Dropdown
                  isOpen={open}
                  onOpenChange={setOpen}
                  popperProps={{ position: "right" }}
                  toggle={(ref) => (
                    <MenuToggle ref={ref} variant="plainText" isExpanded={open} onClick={() => setOpen(!open)}
                      className="ml-masthead-text">
                      {user.name || user.username}
                    </MenuToggle>
                  )}
                >
                  <DropdownList>
                    <DropdownItem key="who" isDisabled description={user.groups.length
                      ? `Groups: ${user.groups.slice(0, 6).join(", ")}${user.groups.length > 6 ? ", …" : ""}`
                      : "No groups"}>
                      Signed in as {user.username}{user.is_admin ? " (admin)" : ""}
                    </DropdownItem>
                    <DropdownItem key="version" isDisabled>kweights {config.version}</DropdownItem>
                    {config.logout_url && (
                      <DropdownItem key="logout" to={config.logout_url}>Sign out</DropdownItem>
                    )}
                  </DropdownList>
                </Dropdown>
              </ToolbarItem>
            </ToolbarGroup>
          </ToolbarContent>
        </Toolbar>
      </MastheadContent>
    </Masthead>
  );
}
