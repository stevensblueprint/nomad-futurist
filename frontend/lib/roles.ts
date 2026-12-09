/**
 * Cognito group names and the role checks derived from them.
 *
 * Every component that shows or hides UI by role should go through these helpers
 * so the group → capability mapping lives in one place.
 */
export const GROUPS = {
  founders: "Founders",
  admin: "Admin",
  technicalStaff: "TechnicalStaff",
  mentors: "Mentors",
} as const;

export type CognitoGroup = (typeof GROUPS)[keyof typeof GROUPS];

/** Groups allowed to open and submit the project validation form. */
export const VALIDATOR_GROUPS: readonly CognitoGroup[] = [
  GROUPS.admin,
  GROUPS.technicalStaff,
  GROUPS.mentors,
];

/** Normalise the raw `cognito:groups` claim (or an already-parsed list) to a string array. */
export function toGroups(value: unknown): string[] {
  if (Array.isArray(value)) return value.filter((group): group is string => typeof group === "string");
  if (typeof value === "string" && value.trim()) {
    return value.split(",").map((group) => group.trim()).filter(Boolean);
  }
  return [];
}

export function hasAnyGroup(groups: unknown, allowed: readonly string[]): boolean {
  const normalised = toGroups(groups);
  return allowed.some((group) => normalised.includes(group));
}

export function isFounder(groups: unknown): boolean {
  return hasAnyGroup(groups, [GROUPS.founders]);
}

export function isAdmin(groups: unknown): boolean {
  return hasAnyGroup(groups, [GROUPS.admin]);
}

export function canRegisterProject(groups: unknown): boolean {
  return hasAnyGroup(groups, Object.values(GROUPS));
}

export function canRegisterForFounder(groups: unknown): boolean {
  return hasAnyGroup(groups, Object.values(VALIDATOR_GROUPS))
}

export function canValidate(groups: unknown): boolean {
  return hasAnyGroup(groups, VALIDATOR_GROUPS);
}