import { GROUPS, VALIDATOR_GROUPS, hasAnyGroup } from "@/lib/roles";

export interface PortalNavItem {
  href: string;
  label: string;
  /** When true, the item is active for any path that starts with `href`. */
  matchPrefix?: boolean;
  /**
   * Cognito groups that may see this item. Omit for items every signed-in user sees.
   * Items with `allowedGroups` stay hidden until the user's groups are known.
   */
  allowedGroups?: readonly string[];
}

export const PORTAL_NAV: PortalNavItem[] = [
  { href: "/", label: "Portal" },
  { href: "/registration", label: "Register project", matchPrefix: true, allowedGroups: Object.values(GROUPS) },
  { href: "/projects", label: "My projects", matchPrefix: true, allowedGroups: [GROUPS.founders] },
  { href: "/admin/users", label: "Admin", matchPrefix: true, allowedGroups: [GROUPS.admin] },
];

export function isNavItemActive(item: PortalNavItem, pathname: string): boolean {
  if (item.matchPrefix) {
    return pathname === item.href || pathname.startsWith(`${item.href}/`);
  }
  return pathname === item.href;
}

/**
 * Navigation items the given user may see. Pass `null` while the session is still
 * loading; only unrestricted items are returned in that case.
 */
export function visibleNavItems(groups: readonly string[] | null, items: PortalNavItem[] = PORTAL_NAV): PortalNavItem[] {
  return items.filter((item) => {
    if (!item.allowedGroups) return true;
    return groups !== null && hasAnyGroup(groups, item.allowedGroups);
  });
}
