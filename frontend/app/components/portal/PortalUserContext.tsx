"use client";

import { createContext, useContext, type ReactNode } from "react";
import type { CurrentUser } from "../../hooks/useCurrentUser";

const PortalUserContext = createContext<CurrentUser | null>(null);

/** Makes the signed-in user available to every component rendered inside the portal shell. */
export function PortalUserProvider({ user, children }: { user: CurrentUser | null; children: ReactNode }) {
  return <PortalUserContext.Provider value={user}>{children}</PortalUserContext.Provider>;
}

/**
 * The signed-in user, or `null` while the session is loading or outside the portal shell.
 * Role checks should treat `null` as "no privileges yet".
 */
export function usePortalUser(): CurrentUser | null {
  return useContext(PortalUserContext);
}
