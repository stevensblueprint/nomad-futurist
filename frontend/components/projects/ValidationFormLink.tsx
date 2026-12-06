"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { usePortalUser } from "@/app/components/portal/PortalUserContext";
import { canValidate } from "@/lib/roles";

interface ValidationFormLinkProps {
  projectId: string;
  className: string;
  children: ReactNode;
  role?: string;
  onClick?: () => void;
}

/**
 * Link to the project validation form. Renders nothing for users outside the
 * validator groups (Admin, TechnicalStaff, Mentors), including Founders.
 */
export function ValidationFormLink({ projectId, className, children, role, onClick }: ValidationFormLinkProps) {
  const user = usePortalUser();
  if (!canValidate(user?.groups)) return null;

  return (
    <Link href={`/validation/${projectId}`} role={role} onClick={onClick} className={className}>
      {children}
    </Link>
  );
}

/** True when the current portal user may open the validation form. */
export function useCanValidate(): boolean {
  const user = usePortalUser();
  return canValidate(user?.groups);
}
