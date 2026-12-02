import { MOCK_PROJECTS } from "@/lib/mockProjects";

export type MockProject = {
  name: string;
  hasValidation: boolean;
};

/**
 * Validation-form view of the shared mock dataset, keyed by project ID so the
 * "Open validation form" links from My Projects resolve to a known project.
 */
export const mockProjects: Record<string, MockProject> = Object.fromEntries(
  MOCK_PROJECTS.map((project) => [
    project.projectId,
    { name: project.projectName, hasValidation: project.hasValidation ?? false },
  ]),
);
