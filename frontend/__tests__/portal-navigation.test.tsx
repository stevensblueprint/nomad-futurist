import { describe, it, expect, afterEach, vi } from "vitest";
import { render, screen, within, fireEvent, cleanup } from "@testing-library/react";
import type { ReactNode } from "react";
import type { CurrentUser } from "@/hooks/useCurrentUser";
import { PortalUserProvider } from "@/components/portal/PortalUserContext";
import { PortalNavLinks } from "@/components/portal/Sidebar";
import { visibleNavItems, type PortalNavItem } from "@/components/portal/nav";
import { ProjectActionsMenu } from "@/components/projects/ProjectActionsMenu";
import { ValidationFormLink } from "@/components/projects/ValidationFormLink";
import { GROUPS, canValidate, isAdmin, isFounder, toGroups, canRegisterForFounder, canRegisterProject } from "@/lib/roles";
import type { Project } from "@/lib/project-types";

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn(), push: vi.fn() }), usePathname: () => "/" }));
afterEach(() => cleanup());
function userWith(groups: string[]): CurrentUser { return { name: "Alex Kim", email: "alex@example.com", initials: "AK", groups }; }
function renderAs(user: CurrentUser | null, ui: ReactNode) { return render(<PortalUserProvider user={user}>{ui}</PortalUserProvider>); }
const project: Project = {
  projectId: "proj-edgeloop", projectName: "EdgeLoop", summary: "Summary", description: "Description",
  ownerName: "Alex Kim", ownerEmail: "alex@example.com", supportType: "both", status: "under_review",
  stage: "validation", startedAt: "2026-11-04", updatedAt: "2026-11-14T00:00:00Z",
};

describe("role helpers", () => {
  it("normalises array and comma-separated group claims", () => {
    expect(toGroups(["Founders", 3, "Admin"])).toEqual(["Founders", "Admin"]);
    expect(toGroups("Founders, Admin")).toEqual(["Founders", "Admin"]);
    expect(toGroups(undefined)).toEqual([]);
  });
  it("maps Cognito groups to capabilities", () => {
    expect(isFounder([GROUPS.founders])).toBe(true);
    expect(isFounder([GROUPS.admin])).toBe(false);
    expect(isAdmin([GROUPS.admin])).toBe(true);
    expect(canValidate([GROUPS.mentors])).toBe(true);
    expect(canValidate([GROUPS.technicalStaff])).toBe(true);
    expect(canValidate([GROUPS.admin])).toBe(true);
    expect(canValidate([GROUPS.founders])).toBe(false);
    expect(canValidate(undefined)).toBe(false);
  });
  it("allows all four groups to register projects", () => {
    for (const group of Object.values(GROUPS)) expect(canRegisterProject([group])).toBe(true);
    expect(canRegisterProject([])).toBe(false);
    expect(canRegisterProject(undefined)).toBe(false);
    expect(canRegisterProject(["UnknownGroup"])).toBe(false);
  });
  it("restricts on-behalf-of registration to staff groups", () => {
    for (const group of [GROUPS.admin, GROUPS.technicalStaff, GROUPS.mentors]) expect(canRegisterForFounder([group])).toBe(true);
    expect(canRegisterForFounder([GROUPS.founders])).toBe(false);
    expect(canRegisterForFounder(undefined)).toBe(false);
    expect(canRegisterForFounder([])).toBe(false);
    expect(canRegisterForFounder([GROUPS.founders, GROUPS.admin])).toBe(true);
  });
});

describe("visibleNavItems", () => {
  const items: PortalNavItem[] = [
    { href: "/", label: "Portal" },
    { href: "/registration", label: "Register project", allowedGroups: Object.values(GROUPS) },
    { href: "/admin/users", label: "Admin", allowedGroups: [GROUPS.admin] },
  ];
  const labels = (groups: string[] | null) => visibleNavItems(groups, items).map((item) => item.label);
  it("shows only unrestricted items while unknown or unauthorized", () => {
    expect(labels(null)).toEqual(["Portal"]);
    expect(labels([])).toEqual(["Portal"]);
    expect(labels(["UnknownGroup"])).toEqual(["Portal"]);
  });
  it("shows registration to Founders, Technical Staff, and Mentors", () => {
    for (const group of [GROUPS.founders, GROUPS.technicalStaff, GROUPS.mentors]) expect(labels([group])).toEqual(["Portal", "Register project"]);
  });
  it("shows registration and administration to Admins or mixed-role users", () => {
    expect(labels([GROUPS.admin])).toEqual(["Portal", "Register project", "Admin"]);
    expect(labels([GROUPS.founders, GROUPS.admin])).toEqual(["Portal", "Register project", "Admin"]);
  });
});

describe("PortalNavLinks", () => {
  const linkNames = () => screen.getAllByRole("link").map((link) => link.textContent);
  it("shows registration and My projects to Founders", () => {
    renderAs(userWith([GROUPS.founders]), <PortalNavLinks orientation="vertical" />);
    expect(linkNames()).toEqual(["Portal", "Register project", "My projects"]);
    expect(screen.getByRole("link", { name: "Register project" })).toHaveAttribute("href", "/registration");
    expect(screen.getByRole("link", { name: "My projects" })).toHaveAttribute("href", "/projects");
  });
  it("shows registration and Admin navigation to Admin-only users", () => {
    renderAs(userWith([GROUPS.admin]), <PortalNavLinks orientation="vertical" />);
    expect(linkNames()).toEqual(["Portal", "Register project", "Admin"]);
    expect(screen.getByRole("link", { name: "Admin" })).toHaveAttribute("href", "/admin/users");
    expect(screen.queryByRole("link", { name: "My projects" })).toBeNull();
  });
  it.each([GROUPS.technicalStaff, GROUPS.mentors])("shows registration to %s", (group) => {
    renderAs(userWith([group]), <PortalNavLinks orientation="horizontal" />);
    expect(linkNames()).toEqual(["Portal", "Register project"]);
    expect(screen.getByRole("link", { name: "Register project" })).toHaveAttribute("href", "/registration");
  });
  it("combines navigation for users with Founder and Admin roles", () => {
    renderAs(userWith([GROUPS.founders, GROUPS.admin]), <PortalNavLinks orientation="vertical" />);
    expect(linkNames()).toEqual(["Portal", "Register project", "My projects", "Admin"]);
  });
  it("hides restricted items until the session loads or when no groups are assigned", () => {
    renderAs(null, <PortalNavLinks orientation="vertical" />);
    expect(linkNames()).toEqual(["Portal"]);
    cleanup();
    renderAs(userWith([]), <PortalNavLinks orientation="vertical" />);
    expect(linkNames()).toEqual(["Portal"]);
  });
});

describe("ProjectActionsMenu", () => {
  it("offers the validation form to validator roles", () => {
    renderAs(userWith([GROUPS.mentors]), <ProjectActionsMenu project={project} label="More actions" triggerClassName="" />);
    fireEvent.click(screen.getByRole("button", { name: "More actions" }));
    expect(within(screen.getByRole("menu")).getByRole("menuitem", { name: "Open validation form" })).toHaveAttribute("href", "/validation/proj-edgeloop");
  });
  it("hides validation from Founders and omits empty action menus", () => {
    renderAs(userWith([GROUPS.founders]), <ProjectActionsMenu project={project} label="More actions" triggerClassName="" />);
    expect(screen.queryByRole("button", { name: "More actions" })).toBeNull();
  });
  it("keeps founder-supplied actions without exposing validation", () => {
    const onEdit = vi.fn();
    renderAs(userWith([GROUPS.founders]), <ProjectActionsMenu project={project} label="More actions" triggerClassName="" onEdit={onEdit} />);
    fireEvent.click(screen.getByRole("button", { name: "More actions" }));
    const menu = screen.getByRole("menu");
    expect(within(menu).queryByRole("menuitem", { name: /validation form/i })).toBeNull();
    fireEvent.click(within(menu).getByRole("menuitem", { name: /edit project/i }));
    expect(onEdit).toHaveBeenCalledWith(expect.objectContaining({ projectId: "proj-edgeloop" }));
  });
  it("shows validation and supplied actions to an Admin who is also a Founder", () => {
    renderAs(userWith([GROUPS.founders, GROUPS.admin]), <ProjectActionsMenu project={project} label="Project actions" triggerClassName="" onArchive={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Project actions" }));
    const menu = screen.getByRole("menu");
    expect(within(menu).getByRole("menuitem", { name: "Open validation form" })).toBeInTheDocument();
    expect(within(menu).getByRole("menuitem", { name: "Archive project" })).toBeInTheDocument();
  });
});

describe("ValidationFormLink", () => {
  it("renders for validators but not Founders or unknown users", () => {
    renderAs(userWith([GROUPS.admin]), <ValidationFormLink projectId="proj-thermaliq" className="">Open validation form</ValidationFormLink>);
    expect(screen.getByRole("link", { name: "Open validation form" })).toHaveAttribute("href", "/validation/proj-thermaliq");
    cleanup();
    renderAs(userWith([GROUPS.founders]), <ValidationFormLink projectId="proj-thermaliq" className="">Open validation form</ValidationFormLink>);
    expect(screen.queryByRole("link")).toBeNull();
    cleanup();
    renderAs(null, <ValidationFormLink projectId="proj-thermaliq" className="">Open validation form</ValidationFormLink>);
    expect(screen.queryByRole("link")).toBeNull();
  });
});
