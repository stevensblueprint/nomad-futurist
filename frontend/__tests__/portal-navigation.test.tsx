import { describe, it, expect, afterEach, vi } from "vitest";
import { render, screen, within, fireEvent, cleanup } from "@testing-library/react";
import type { ReactNode } from "react";
import type { CurrentUser } from "../app/hooks/useCurrentUser";
import { PortalUserProvider } from "../app/components/portal/PortalUserContext";
import { PortalNavLinks } from "../app/components/portal/Sidebar";
import { visibleNavItems, type PortalNavItem } from "../app/components/portal/nav";
import { ProjectActionsMenu } from "../components/projects/ProjectActionsMenu";
import { ValidationFormLink } from "../components/projects/ValidationFormLink";
import { canValidate, isAdmin, isFounder, toGroups } from "../lib/roles";
import type { Project } from "../lib/project-types";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/",
}));

afterEach(() => cleanup());

function userWith(groups: string[]): CurrentUser {
  return { name: "Alex Kim", email: "alex@example.com", initials: "AK", groups };
}

function renderAs(user: CurrentUser | null, ui: ReactNode) {
  return render(<PortalUserProvider user={user}>{ui}</PortalUserProvider>);
}

const project: Project = {
  projectId: "proj-edgeloop",
  projectName: "EdgeLoop",
  summary: "Summary",
  description: "Description",
  ownerName: "Alex Kim",
  ownerEmail: "alex@example.com",
  supportType: "both",
  status: "under_review",
  stage: "validation",
  startedAt: "2026-11-04",
  updatedAt: "2026-11-14T00:00:00Z",
};

describe("role helpers", () => {
  it("normalises array and comma-separated group claims", () => {
    expect(toGroups(["Founders", 3, "Admin"])).toEqual(["Founders", "Admin"]);
    expect(toGroups("Founders, Admin")).toEqual(["Founders", "Admin"]);
    expect(toGroups(undefined)).toEqual([]);
  });

  it("maps Cognito groups to capabilities", () => {
    expect(isFounder(["Founders"])).toBe(true);
    expect(isFounder(["Admin"])).toBe(false);
    expect(isAdmin(["Admin"])).toBe(true);
    expect(canValidate(["Mentors"])).toBe(true);
    expect(canValidate(["TechnicalStaff"])).toBe(true);
    expect(canValidate(["Founders"])).toBe(false);
    expect(canValidate(undefined)).toBe(false);
  });
});

describe("visibleNavItems", () => {
  const items: PortalNavItem[] = [
    { href: "/", label: "Portal" },
    { href: "/registration", label: "Register project", allowedGroups: ["Founders"] },
    { href: "/admin/users", label: "Admin", allowedGroups: ["Admin"] },
  ];

  it("shows only unrestricted items while the user is unknown", () => {
    expect(visibleNavItems(null, items).map((i) => i.label)).toEqual(["Portal"]);
  });

  it("filters restricted items by group", () => {
    expect(visibleNavItems(["Founders"], items).map((i) => i.label)).toEqual(["Portal", "Register project"]);
    expect(visibleNavItems(["Admin"], items).map((i) => i.label)).toEqual(["Portal", "Admin"]);
    expect(visibleNavItems(["Founders", "Admin"], items).map((i) => i.label)).toEqual([
      "Portal",
      "Register project",
      "Admin",
    ]);
    expect(visibleNavItems(["Mentors"], items).map((i) => i.label)).toEqual(["Portal"]);
  });
});

describe("PortalNavLinks", () => {
  function linkNames() {
    return screen.getAllByRole("link").map((link) => link.textContent);
  }

  it("shows registration and My projects to Founders but not Admin", () => {
    renderAs(userWith(["Founders"]), <PortalNavLinks orientation="vertical" />);
    expect(linkNames()).toEqual(["Portal", "Register project", "My projects"]);
    expect(screen.getByRole("link", { name: "My projects" })).toHaveAttribute("href", "/projects");
  });

  it("shows Admin but hides founder items for an Admin-only user", () => {
    renderAs(userWith(["Admin"]), <PortalNavLinks orientation="vertical" />);
    expect(linkNames()).toEqual(["Portal", "Admin"]);
    expect(screen.getByRole("link", { name: "Admin" })).toHaveAttribute("href", "/admin/users");
  });

  it("shows only the portal link to validators without other roles", () => {
    renderAs(userWith(["TechnicalStaff"]), <PortalNavLinks orientation="horizontal" />);
    expect(linkNames()).toEqual(["Portal"]);
  });

  it("hides restricted items until the session has loaded", () => {
    renderAs(null, <PortalNavLinks orientation="vertical" />);
    expect(linkNames()).toEqual(["Portal"]);
  });
});

describe("ProjectActionsMenu", () => {
  it("offers the validation form to validator roles", () => {
    renderAs(userWith(["Mentors"]), <ProjectActionsMenu project={project} label="More actions" triggerClassName="" />);

    fireEvent.click(screen.getByRole("button", { name: "More actions" }));
    expect(within(screen.getByRole("menu")).getByRole("menuitem", { name: "Open validation form" })).toHaveAttribute(
      "href",
      "/validation/proj-edgeloop",
    );
  });

  it("hides the validation form from Founders and omits the trigger when nothing else applies", () => {
    renderAs(userWith(["Founders"]), <ProjectActionsMenu project={project} label="More actions" triggerClassName="" />);
    expect(screen.queryByRole("button", { name: "More actions" })).toBeNull();
  });

  it("keeps founder-supplied actions without exposing validation", () => {
    const onEdit = vi.fn();
    renderAs(
      userWith(["Founders"]),
      <ProjectActionsMenu project={project} label="More actions" triggerClassName="" onEdit={onEdit} />,
    );

    fireEvent.click(screen.getByRole("button", { name: "More actions" }));
    const menu = screen.getByRole("menu");
    expect(within(menu).queryByRole("menuitem", { name: /validation form/i })).toBeNull();
    fireEvent.click(within(menu).getByRole("menuitem", { name: /edit project/i }));
    expect(onEdit).toHaveBeenCalledWith(expect.objectContaining({ projectId: "proj-edgeloop" }));
  });

  it("shows both validation and supplied actions to an Admin who is also a Founder", () => {
    renderAs(
      userWith(["Founders", "Admin"]),
      <ProjectActionsMenu project={project} label="Project actions" triggerClassName="" onArchive={vi.fn()} />,
    );

    fireEvent.click(screen.getByRole("button", { name: "Project actions" }));
    const menu = screen.getByRole("menu");
    expect(within(menu).getByRole("menuitem", { name: "Open validation form" })).toBeInTheDocument();
    expect(within(menu).getByRole("menuitem", { name: "Archive project" })).toBeInTheDocument();
  });
});

describe("ValidationFormLink", () => {
  it("renders for validators and not for Founders or unknown users", () => {
    renderAs(userWith(["Admin"]), <ValidationFormLink projectId="proj-thermaliq" className="">Open validation form</ValidationFormLink>);
    expect(screen.getByRole("link", { name: "Open validation form" })).toHaveAttribute("href", "/validation/proj-thermaliq");
    cleanup();

    renderAs(userWith(["Founders"]), <ValidationFormLink projectId="proj-thermaliq" className="">Open validation form</ValidationFormLink>);
    expect(screen.queryByRole("link")).toBeNull();
    cleanup();

    renderAs(null, <ValidationFormLink projectId="proj-thermaliq" className="">Open validation form</ValidationFormLink>);
    expect(screen.queryByRole("link")).toBeNull();
  });
});
