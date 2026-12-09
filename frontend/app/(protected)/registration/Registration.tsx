"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { fetchAuthSession } from "aws-amplify/auth";
import "../../../lib/auth/amplify-config";
import styles from "./Registration.module.css";
import {
  projectsEndpoint,
  registrationPayload,
  validateRegistration,
  validateFounderTarget,
  isSuccessfulRegistrationResponse,
  type RegistrationErrors,
  type RegistrationField,
  type RegistrationValues,
  type FounderTarget,
  type FounderTargetErrors,
} from "./registration-utils";
import { canRegisterProject, canRegisterForFounder } from "@/lib/roles";

const emptyValues: RegistrationValues = {
  projectName: "",
  description: "",
  linkedInUrl: "",
  supportType: "human_capital",
  needs: "",
  minimum: "",
  maximum: "",
};

type Gate = "checking" | "founder" | "staff" | "viewer";
type FounderMode = "existing" | "prospective";

function gateForGroups(groups: unknown): Gate {
  // Staff capabilities take precedence if a user belongs to multiple groups.
  if (canRegisterForFounder(groups)) return "staff";
  if (canRegisterProject(groups)) return "founder";
  return "viewer";
}

export default function Registration() {
  const router = useRouter();
  const [gate, setGate] = useState<Gate>("checking");
  const [values, setValues] = useState<RegistrationValues>(emptyValues);
  const [errors, setErrors] = useState<RegistrationErrors>({});
  const [status, setStatus] = useState("");
  const [pending, setPending] = useState(false);
  const [success, setSuccess] = useState(false);
  const [lastSuccessfulValues, setLastSuccessfulValues] = useState("");
  const submittingRef = useRef(false);

  const [founderMode, setFounderMode] = useState<FounderMode>("existing");
  const [founderEmail, setFounderEmail] = useState("");
  const [founderName, setFounderName] = useState("");
  const [founderErrors, setFounderErrors] = useState<FounderTargetErrors>({});

  const canSubmit = gate === "founder" || gate === "staff";
  const founderTarget: FounderTarget | undefined =
    gate !== "staff" ? undefined : founderMode === "existing" ? {
      kind: "existing",
      email: founderEmail.trim().toLowerCase(),
    } : {
      kind: "prospective",
      email: founderEmail.trim().toLowerCase(),
      name: founderName.trim(),
    };

  const formFingerprint = JSON.stringify({ values, founderTarget });

  useEffect(() => {
    let active = true;

    void fetchAuthSession().then((session) => {
      if (!active) return;
      if (!session.tokens?.accessToken || !session.tokens.idToken) {
        router.replace("/sign-in");
        return;
      }
      setGate(gateForGroups(session.tokens.idToken.payload["cognito:groups"]));
    }).catch(() => {
      if (active) router.replace("/sign-in");
    });

    return () => {
      active = false;
    };
  }, [router]);

  function change<K extends RegistrationField>(field: K, value: RegistrationValues[K]) {
    setValues((current) => ({
      ...current,
      [field]: value,
      ...(field === "supportType" && value === "human_capital"
        ? { minimum: "", maximum: "" }
        : {}),
    }));
    setStatus("");
    setSuccess(false);
    setErrors((current) => {
      const next = { ...current };
      delete next[field];
      if (field === "supportType" && value === "human_capital") {
        delete next.minimum;
        delete next.maximum;
      }
      return next;
    });
  }

  function validateField(field: RegistrationField) {
    const validation = validateRegistration(values);
    setErrors((current) => ({ ...current, [field]: validation[field] }));
  }

  function changeFounderMode(nextMode: FounderMode) {
    setFounderMode(nextMode);
    setFounderErrors({});
    setStatus("");
    setSuccess(false);
  }

  function changeFounderEmail(email: string) {
    setFounderEmail(email);
    setFounderErrors((current) => ({ ...current, email: undefined }));
    setStatus("");
    setSuccess(false);
  }

  function changeFounderName(name: string) {
    setFounderName(name);
    setFounderErrors((current) => ({ ...current, name: undefined }));
    setStatus("");
    setSuccess(false);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSubmit || submittingRef.current || pending) return;

    const nextErrors = validateRegistration(values);
    const nextFounderErrors: FounderTargetErrors = founderTarget
      ? validateFounderTarget(founderTarget)
      : {};
    setErrors(nextErrors);
    setFounderErrors(nextFounderErrors);

    const firstFounderError = Object.keys(nextFounderErrors)[0];
    const firstProjectError = Object.keys(nextErrors)[0] as RegistrationField | undefined;
    if (firstFounderError || firstProjectError) {
      const fieldId = firstFounderError ? firstFounderError === "name" ? "founderName" : "founderEmail" : firstProjectError;
      if (fieldId) document.getElementById(fieldId)?.focus();
      setStatus("Review the highlighted fields and try again.");
      return;
    }

    const baseUrl = process.env.NEXT_PUBLIC_PROJECT_API_URL?.trim();
    if (!baseUrl) {
      setStatus("Project registration is not configured yet. Please try again later.");
      return;
    }

    submittingRef.current = true;
    setPending(true);
    setSuccess(false);
    setStatus("Submitting your project details…");

    try {
      const session = await fetchAuthSession();
      const idToken = session.tokens?.idToken;
      if (!session.tokens?.accessToken || !idToken) {
        router.replace("/sign-in");
        return;
      }

      const currentGate = gateForGroups(idToken.payload["cognito:groups"]);
      if (currentGate !== gate) {
        setGate(currentGate);
        setStatus(
          currentGate === "viewer" ? "Your account does not have permission to register projects."
            : "Your registration permissions changed. Review the form and submit again.",
        );
        return;
      }

      const expected = registrationPayload(values, founderTarget);
      const response = await fetch(projectsEndpoint(baseUrl), {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: idToken.toString(),
        },
        body: JSON.stringify(expected),
      });

      const contentType = response.headers.get("content-type") ?? "";
      const body: unknown = contentType.includes("application/json")
        ? await response.json().catch(() => null)
        : null;

      if (response.status === 201) {
        if (isSuccessfulRegistrationResponse(body, expected)) {
          setErrors({});
          setFounderErrors({});
          setSuccess(true);
          setLastSuccessfulValues(formFingerprint);
          // The current Registration Lambda returns a temporary draft; it does
          // not yet persist the project or its Founder association to RDS.
          setStatus("Your request was processed. The project has not been saved yet.");
        } else {
          setStatus("The server returned an invalid registration response. Please try again.");
        }
      } else if (response.status === 401) {
        setStatus("Your sign-in has expired. Please sign in again.");
      } else if (response.status === 403) {
        setGate("viewer");
        setStatus("Your account does not have permission to submit projects.");
      } else if (response.status === 400 && isRecord(body)) {
        const apiErrors = isRecord(body.errors) ? body.errors : {};
        const serverErrors: RegistrationErrors = {};
        const serverFounderErrors: FounderTargetErrors = {};

        for (const field of Object.keys(emptyValues) as RegistrationField[]) {
          const message = safeMessage(apiErrors[field]);
          if (message) serverErrors[field] = message;
        }
        for (const bound of ["minimum", "maximum"] as const) {
          const message = safeMessage(apiErrors[`fundingRange.${bound}`]);
          if (message) serverErrors[bound] = message;
        }
        const rangeError = safeMessage(apiErrors.fundingRange);
        if (rangeError) {
          serverErrors.minimum = rangeError;
          serverErrors.maximum = rangeError;
        }

        const emailError = safeMessage(apiErrors["founder.email"]);
        const nameError = safeMessage(apiErrors["founder.name"]);
        if (emailError) serverFounderErrors.email = emailError;
        if (nameError) serverFounderErrors.name = nameError;

        setErrors(serverErrors);
        setFounderErrors(serverFounderErrors);
        setStatus(
          safeMessage(apiErrors.founder) ??
          safeMessage(body.message) ??
          "Check the form fields and try again.",
        );

        const firstFounderField = Object.keys(serverFounderErrors)[0];
        const firstProjectField = Object.keys(serverErrors)[0];
        const fieldId = firstFounderField
          ? firstFounderField === "name" ? "founderName" : "founderEmail"
          : firstProjectField;
        if (fieldId) {
          requestAnimationFrame(() => document.getElementById(fieldId)?.focus());
        }
      } else if (!response.ok) {
        setStatus(
          isRecord(body)
            ? safeMessage(body.message) ?? "We could not process your request. Please try again."
            : "We could not process your request. Please try again.",
        );
      } else {
        setStatus("The server returned an unexpected response. Please try again.");
      }
    } catch {
      setStatus("We could not reach the registration service. Check your connection and try again.");
    } finally {
      submittingRef.current = false;
      setPending(false);
    }
  }

  if (gate === "checking") {
    return (
      <main className={styles.page} aria-live="polite">
        Checking your sign-in…
      </main>
    );
  }

  return (
    <main className={styles.page}>
      <section className={styles.content} aria-labelledby="register-heading">
        <header className={styles.header}>
          <h1 id="register-heading">Register your project</h1>
          <p>Share what you are building and the support you need.</p>
        </header>

        {gate === "viewer" && (
          <div className={styles.placeholder} role="status">
            <strong>Read-only preview</strong>
            <span>
              Your account does not have permission to submit project registrations.
            </span>
          </div>
        )}

        <form className={styles.form} noValidate onSubmit={submit}>
          <fieldset className={styles.formFields} disabled={pending || !canSubmit}>
            {gate === "staff" && (
              <fieldset className={styles.funding}>
                <legend>Register on behalf of a Founder</legend>
                <div className={styles.formFields}>
                  <div className={styles.field}>
                    <label htmlFor="founderMode">Founder registration status</label>
                    <select
                      id="founderMode"
                      value={founderMode}
                      onChange={(event) =>
                        changeFounderMode(event.target.value as FounderMode)
                      }
                    >
                      <option value="existing">Existing Founder</option>
                      <option value="prospective">Prospective Founder</option>
                    </select>
                  </div>

                  {founderMode === "prospective" && (
                    <div className={styles.field}>
                      <label htmlFor="founderName">Founder name</label>
                      <input
                        id="founderName"
                        type="text"
                        value={founderName}
                        onChange={(event) => changeFounderName(event.target.value)}
                        required
                        aria-invalid={Boolean(founderErrors.name)}
                        aria-describedby={founderErrors.name ? "founderName-error" : undefined}
                      />
                      {founderErrors.name && (
                        <p id="founderName-error" className={styles.error}>
                          {founderErrors.name}
                        </p>
                      )}
                    </div>
                  )}

                  <div className={styles.field}>
                    <label htmlFor="founderEmail">Founder email</label>
                    <input
                      id="founderEmail"
                      type="email"
                      value={founderEmail}
                      onChange={(event) => changeFounderEmail(event.target.value)}
                      required
                      aria-invalid={Boolean(founderErrors.email)}
                      aria-describedby={founderErrors.email ? "founderEmail-error" : undefined}
                    />
                    {founderErrors.email && (
                      <p id="founderEmail-error" className={styles.error}>
                        {founderErrors.email}
                      </p>
                    )}
                  </div>

                  <p>
                    The Founder must verify their account and accept the project
                    association before receiving ownership access.
                  </p>
                </div>
              </fieldset>
            )}

            <div className={styles.field}>
              <label htmlFor="projectName">Project name</label>
              <input
                id="projectName"
                required
                value={values.projectName}
                onChange={(event) => change("projectName", event.target.value)}
                onBlur={() => validateField("projectName")}
                aria-invalid={Boolean(errors.projectName)}
                aria-describedby={errors.projectName ? "projectName-error" : undefined}
              />
              {errors.projectName && (
                <p id="projectName-error" className={styles.error}>{errors.projectName}</p>
              )}
            </div>

            <div className={styles.field}>
              <label htmlFor="description">Project description</label>
              <textarea
                id="description"
                required
                rows={4}
                value={values.description}
                onChange={(event) => change("description", event.target.value)}
                onBlur={() => validateField("description")}
                aria-invalid={Boolean(errors.description)}
                aria-describedby={errors.description ? "description-error" : undefined}
              />
              {errors.description && (
                <p id="description-error" className={styles.error}>{errors.description}</p>
              )}
            </div>

            <div className={styles.field}>
              <label htmlFor="linkedInUrl">Project or company URL <span>(optional)</span></label>
              <input
                id="linkedInUrl"
                type="url"
                inputMode="url"
                value={values.linkedInUrl}
                onChange={(event) => change("linkedInUrl", event.target.value)}
                onBlur={() => validateField("linkedInUrl")}
                aria-invalid={Boolean(errors.linkedInUrl)}
                aria-describedby={errors.linkedInUrl ? "linkedInUrl-error" : undefined}
              />
              {errors.linkedInUrl && (
                <p id="linkedInUrl-error" className={styles.error}>{errors.linkedInUrl}</p>
              )}
            </div>

            <div className={styles.field}>
              <label htmlFor="supportType">Support type</label>
              <select
                id="supportType"
                required
                value={values.supportType}
                onChange={(event) =>
                  change("supportType", event.target.value as RegistrationValues["supportType"])
                }
                onBlur={() => validateField("supportType")}
                aria-invalid={Boolean(errors.supportType)}
                aria-describedby={errors.supportType ? "supportType-error" : undefined}
              >
                <option value="human_capital">Human capital</option>
                <option value="funding">Funding</option>
                <option value="both">Funding and human capital</option>
              </select>
              {errors.supportType && (
                <p id="supportType-error" className={styles.error}>{errors.supportType}</p>
              )}
            </div>

            <div className={styles.field}>
              <label htmlFor="needs">What assistance do you need?</label>
              <textarea
                id="needs"
                required
                rows={3}
                value={values.needs}
                onChange={(event) => change("needs", event.target.value)}
                onBlur={() => validateField("needs")}
                aria-invalid={Boolean(errors.needs)}
                aria-describedby={errors.needs ? "needs-error" : undefined}
              />
              {errors.needs && (
                <p id="needs-error" className={styles.error}>{errors.needs}</p>
              )}
            </div>

            {values.supportType !== "human_capital" && (
              <fieldset className={styles.funding}>
                <legend>Requested funding (USD)</legend>
                <div className={styles.fundingFields}>
                  {(["minimum", "maximum"] as const).map((field) => (
                    <div className={styles.field} key={field}>
                      <label htmlFor={field}>
                        {field === "minimum" ? "Minimum" : "Maximum"} amount (USD)
                      </label>
                      <input
                        id={field}
                        required
                        type="number"
                        min="0"
                        step="any"
                        inputMode="decimal"
                        value={values[field]}
                        onChange={(event) => change(field, event.target.value)}
                        onBlur={() => validateField(field)}
                        aria-invalid={Boolean(errors[field])}
                        aria-describedby={errors[field] ? `${field}-error` : undefined}
                      />
                      {errors[field] && (
                        <p id={`${field}-error`} className={styles.error}>{errors[field]}</p>
                      )}
                    </div>
                  ))}
                </div>
              </fieldset>
            )}

            <div className={styles.placeholder}>
              <strong>Vision document</strong>
              <span>Document upload will be available later.</span>
            </div>
          </fieldset>

          <p
            className={styles.formStatus}
            role={success ? "status" : "alert"}
            aria-live="polite"
            aria-atomic="true"
          >
            {status}
          </p>

          {canSubmit && (
            <button
              className={styles.submit}
              type="submit"
              disabled={pending || (success && formFingerprint === lastSuccessfulValues)}
            >
              {pending ? "Submitting…" : "Submit registration"}
            </button>
          )}
        </form>

        <p className={styles.footer}><Link href="/">Return home</Link></p>
      </section>
    </main>
  );
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function safeMessage(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const message = value.trim();
  return message ? message.slice(0, 500) : undefined;
}
