import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { fetchAuthSession, replace } = vi.hoisted(() => ({
  fetchAuthSession: vi.fn(),
  replace: vi.fn(),
}));
vi.mock("aws-amplify/auth", () => ({ fetchAuthSession }));
vi.mock("next/navigation", () => {
  const router = { replace };
  return { useRouter: () => router };
});

import ValidationForm from "./ValidationForm";

const project = {
  projectId: "project-123",
  name: "Persisted project",
  description: "A project from PostgreSQL",
  supportType: "funding",
  needs: "Equipment",
  fundingMin: 100,
  fundingMax: 200,
  status: "pending",
  submittedAt: "2026-11-23T12:00:00Z",
  hasValidation: false,
  validation: null,
};
const savedValidation = {
  validationId: "validation-id",
  decision: "needs-changes",
  feedback: "Saved feedback",
  questions: "Saved question",
  nextSteps: "Saved next step",
  reviewerId: "reviewer-id",
  updatedBy: null,
  createdAt: "2026-11-23T12:00:00Z",
  updatedAt: "2026-11-23T12:00:00Z",
};
const fetchMock = vi.fn();
function projectResponse(value: Omit<typeof project, "validation"> & { validation: typeof savedValidation | null } = project) {
  return new Response(JSON.stringify({ project: value }), { status: 200 });
}

describe("ValidationForm", () => {
  beforeEach(() => {
    fetchAuthSession.mockReset();
    fetchMock.mockReset();
    fetchMock.mockImplementation((_url, options) => Promise.resolve(
      options?.method === "GET" ? projectResponse() : new Response("{}", { status: 201 }),
    ));
    vi.stubGlobal("fetch", fetchMock);
    vi.stubEnv("NEXT_PUBLIC_PROJECT_API_URL", "https://api.example.test/dev");
    fetchAuthSession.mockResolvedValue({
      tokens: {
        idToken: { payload: { "cognito:groups": ["TechnicalStaff"] }, toString: () => "staff-token" },
      }
    });
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it("redirects unauthenticated users without showing the form", async () => {
    fetchAuthSession.mockResolvedValue({ tokens: undefined });
    render(<ValidationForm projectId="project-123" />);
    expect(await screen.findByText("Checking your sign-in…")).toBeVisible();
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/sign-in"));
    expect(screen.queryByRole("button", { name: "Submit validation" })).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it.each(["Founders", "Other"])(
    "denies an authenticated %s-only user",
    async (group) => {
      fetchAuthSession.mockResolvedValue({
        tokens: {
          idToken: { payload: { "cognito:groups": [group] }, toString: () => "token" },
        },
      });
      render(<ValidationForm projectId="project-123" />);
      expect(await screen.findByRole("heading", { name: "Validation access required" })).toBeVisible();
      expect(screen.queryByRole("button", { name: "Submit validation" })).not.toBeInTheDocument();
      expect(fetchMock).not.toHaveBeenCalled();
    },
  );

  it.each([
    { name: "Admin only", groups: ["Admin"] },
    { name: "TechnicalStaff only", groups: ["TechnicalStaff"] },
    { name: "Mentors only", groups: ["Mentors"] },
    { name: "Admin and TechnicalStaff", groups: ["Admin", "TechnicalStaff"] },
    { name: "Founders and Admin", groups: ["Founders", "Admin"] },
  ])("allows $name to view the validation form", async ({ groups }) => {
    fetchAuthSession.mockResolvedValue({
      tokens: {
        idToken: { payload: { "cognito:groups": groups }, toString: () => "allowed-token" },
      },
    });
    render(<ValidationForm projectId="project-123" />);
    expect(await screen.findByRole("button", { name: "Submit validation" })).toBeVisible();
  });

  it("does not submit when the session expires after the form opens", async () => {
    render(<ValidationForm projectId="project-123" />);
    await screen.findByRole("button", { name: "Submit validation" });
    fetchAuthSession.mockResolvedValueOnce({ tokens: undefined });
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("Validation decision"), "approved");
    await user.type(screen.getByLabelText("Reviewer feedback"), "Feedback");
    await user.type(screen.getByLabelText("Questions"), "Question");
    await user.type(screen.getByLabelText("Next steps"), "Next");
    await user.click(screen.getByRole("button", { name: "Submit validation" }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/sign-in"));
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("does not submit when the allowed group is removed", async () => {
    render(<ValidationForm projectId="project-123" />);
    await screen.findByRole("button", { name: "Submit validation" });
    fetchAuthSession.mockResolvedValueOnce({ tokens: { idToken: { payload: { "cognito:groups": ["Founders"] }, toString: () => "founder-token" } } });
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("Validation decision"), "approved");
    await user.type(screen.getByLabelText("Reviewer feedback"), "Feedback");
    await user.type(screen.getByLabelText("Questions"), "Question");
    await user.type(screen.getByLabelText("Next steps"), "Next");
    await user.click(screen.getByRole("button", { name: "Submit validation" }));
    expect(await screen.findByRole("heading", { name: "Validation access required" })).toBeVisible();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it.each([[401, "/sign-in"], [403, null]])("handles API %i without reporting success", async (status, redirect) => {
    vi.stubEnv("NEXT_PUBLIC_PROJECT_API_URL", "https://api.example.test/dev");
    fetchMock.mockResolvedValueOnce(projectResponse())
      .mockResolvedValueOnce(new Response("{}", { status }));
    render(<ValidationForm projectId="project-123" />);
    await screen.findByRole("button", { name: "Submit validation" });
    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("Validation decision"), "approved");
    await user.type(screen.getByLabelText("Reviewer feedback"), "Feedback");
    await user.type(screen.getByLabelText("Questions"), "Question");
    await user.type(screen.getByLabelText("Next steps"), "Next");
    await user.click(screen.getByRole("button", { name: "Submit validation" }));
    if (redirect) await waitFor(() => expect(replace).toHaveBeenCalledWith(redirect));
    else expect(await screen.findByRole("heading", { name: "Validation access required" })).toBeVisible();
    expect(screen.queryByText(/Validation created successfully/)).not.toBeInTheDocument();
  });

  it("allows an Admin-only account to submit a project validation", async () => {
    fetchAuthSession.mockResolvedValue({
      tokens: {
        idToken: {
          payload: { "cognito:groups": ["Admin"] },
          toString: () => "admin-token",
        },
      },
    });
    render(<ValidationForm projectId="project-123" />);
    await screen.findByRole("button", { name: "Submit validation" });

    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("Validation decision"), "approved");
    await user.type(screen.getByLabelText("Reviewer feedback"), "Approved by Admin");
    await user.type(screen.getByLabelText("Questions"), "No questions");
    await user.type(screen.getByLabelText("Next steps"), "Proceed");
    await user.click(screen.getByRole("button", { name: "Submit validation" }));

    expect(fetchMock).toHaveBeenCalledWith(
      "https://api.example.test/dev/validation/projects/project-123",
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: "admin-token",
        },
        body: JSON.stringify({
          decision: "approved",
          feedback: "Approved by Admin",
          questions: "No questions",
          nextSteps: "Proceed",
        }),
      },
    );
    expect(await screen.findByText("Validation created successfully.")).toBeVisible();
  });

  it("submits the validation object to the project validation endpoint", async () => {
    vi.stubEnv("NEXT_PUBLIC_PROJECT_API_URL", "https://api.example.test/dev/");
    const user = userEvent.setup();

    render(<ValidationForm projectId="project-123" />);
    await screen.findByRole("button", { name: "Submit validation" });

    await user.selectOptions(screen.getByLabelText("Validation decision"), "approved");
    await user.type(screen.getByLabelText("Reviewer feedback"), "Project appears feasible.");
    await user.type(screen.getByLabelText("Questions"), "What is the delivery date?");
    await user.type(screen.getByLabelText("Next steps"), "Proceed to review.");
    await user.click(screen.getByRole("button", { name: "Submit validation" }));

    expect(fetchMock).toHaveBeenCalledWith(
      "https://api.example.test/dev/validation/projects/project-123",
      {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: "staff-token" },
        body: JSON.stringify({
          decision: "approved",
          feedback: "Project appears feasible.",
          questions: "What is the delivery date?",
          nextSteps: "Proceed to review.",
        }),
      },
    );
    expect(await screen.findByText("Validation created successfully.")).toBeVisible();
    expect(screen.getByLabelText("Validation decision")).toHaveValue("");
    expect(screen.getByLabelText("Reviewer feedback")).toHaveValue("");
    expect(screen.getByLabelText("Questions")).toHaveValue("");
    expect(screen.getByLabelText("Next steps")).toHaveValue("");
  });

  it("shows a loading state and an error when the request fails", async () => {
    vi.stubEnv("NEXT_PUBLIC_PROJECT_API_URL", "https://api.example.test/dev");
    let rejectRequest: (reason: Error) => void;
    fetchMock.mockResolvedValueOnce(projectResponse()).mockReturnValueOnce(
      new Promise((_resolve, reject) => {
        rejectRequest = reject;
      }),
    );
    const user = userEvent.setup();

    render(<ValidationForm projectId="project-123" />);
    await screen.findByRole("button", { name: "Submit validation" });

    await user.selectOptions(screen.getByLabelText("Validation decision"), "approved");
    await user.type(screen.getByLabelText("Reviewer feedback"), "Project appears feasible.");
    await user.type(screen.getByLabelText("Questions"), "What is the delivery date?");
    await user.type(screen.getByLabelText("Next steps"), "Proceed to review.");
    await user.click(screen.getByRole("button", { name: "Submit validation" }));

    expect(screen.getByRole("button", { name: "Submitting validation…" })).toBeDisabled();
    rejectRequest!(new Error("Network unavailable"));

    expect(await screen.findByText("Unable to submit validation. Please try again.")).toBeVisible();
  });

  it("shows an error when the validation endpoint returns an error response", async () => {
    vi.stubEnv("NEXT_PUBLIC_PROJECT_API_URL", "https://api.example.test/dev");
    fetchMock.mockResolvedValueOnce(projectResponse())
      .mockResolvedValueOnce(new Response("{}", { status: 500 }));
    const user = userEvent.setup();

    render(<ValidationForm projectId="project-123" />);
    await screen.findByRole("button", { name: "Submit validation" });

    await user.selectOptions(screen.getByLabelText("Validation decision"), "approved");
    await user.type(screen.getByLabelText("Reviewer feedback"), "Project appears feasible.");
    await user.type(screen.getByLabelText("Questions"), "What is the delivery date?");
    await user.type(screen.getByLabelText("Next steps"), "Proceed to review.");
    await user.click(screen.getByRole("button", { name: "Submit validation" }));

    expect(await screen.findByText("Unable to submit validation. Please try again.")).toBeVisible();
  });

  it("pre-fills a saved validation and updates it with PATCH", async () => {
    vi.stubEnv("NEXT_PUBLIC_PROJECT_API_URL", "https://api.example.test/dev");
    fetchMock.mockResolvedValueOnce(projectResponse({
      ...project, hasValidation: true, validation: savedValidation,
    }));
    const user = userEvent.setup();

    render(<ValidationForm projectId="project-456" />);
    await screen.findByRole("button", { name: "Submit validation" });

    expect(screen.getByLabelText("Validation decision")).toHaveValue("needs-changes");
    expect(screen.getByLabelText("Reviewer feedback")).toHaveValue("Saved feedback");
    expect(screen.getByLabelText("Questions")).toHaveValue("Saved question");
    expect(screen.getByLabelText("Next steps")).toHaveValue("Saved next step");
    await user.selectOptions(screen.getByLabelText("Validation decision"), "approved");
    await user.type(screen.getByLabelText("Reviewer feedback"), "Project appears feasible.");
    await user.type(screen.getByLabelText("Questions"), "What is the delivery date?");
    await user.type(screen.getByLabelText("Next steps"), "Proceed to review.");
    await user.click(screen.getByRole("button", { name: "Submit validation" }));

    expect(fetchMock).toHaveBeenCalledWith(
      "https://api.example.test/dev/validation/projects/project-456",
      expect.objectContaining({ method: "PATCH", headers: { "Content-Type": "application/json", Authorization: "staff-token" } }),
    );
    expect(await screen.findByText("Validation updated successfully.")).toBeVisible();
  });

  it("shows a not-found state when GET returns 404", async () => {
    fetchMock.mockResolvedValueOnce(new Response("{}", { status: 404 }));
    render(<ValidationForm projectId="missing-project" />);

    expect(await screen.findByRole("heading", { name: "Project not found" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Submit validation" })).not.toBeInTheDocument();
  });

  it("loads the project with the ID token and a normalized API URL", async () => {
    vi.stubEnv("NEXT_PUBLIC_PROJECT_API_URL", " https://api.example.test/dev/ ");
    render(<ValidationForm projectId="real/project" />);
    expect(await screen.findByText("Submit a validation decision for Persisted project.")).toBeVisible();
    expect(fetchMock).toHaveBeenCalledWith(
      "https://api.example.test/dev/validation/projects/real%2Fproject",
      { method: "GET", headers: { Authorization: "staff-token" } },
    );
  });

  it("shows loading until GET completes", async () => {
    let resolveRequest!: (value: Response) => void;
    fetchMock.mockReturnValueOnce(new Promise<Response>((resolve) => { resolveRequest = resolve; }));
    render(<ValidationForm projectId="project-123" />);
    expect(await screen.findByText("Loading project…")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Submit validation" })).not.toBeInTheDocument();
    await act(async () => { resolveRequest(projectResponse()); });
    expect(await screen.findByRole("button", { name: "Submit validation" })).toBeVisible();
  });

  it.each(["server", "network", "configuration"])("shows a clear GET error for a %s failure", async (failure) => {
    if (failure === "server") fetchMock.mockResolvedValueOnce(new Response("{}", { status: 503 }));
    if (failure === "network") fetchMock.mockRejectedValueOnce(new Error("Network unavailable"));
    if (failure === "configuration") vi.stubEnv("NEXT_PUBLIC_PROJECT_API_URL", "");
    render(<ValidationForm projectId="project-123" />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Unable to load project. Please try again later.");
    expect(screen.queryByRole("button", { name: "Submit validation" })).not.toBeInTheDocument();
    if (failure === "configuration") expect(fetchMock).not.toHaveBeenCalled();
  });

  it.each([401, 403])("handles GET %i before showing the form", async (status) => {
    fetchMock.mockResolvedValueOnce(new Response("{}", { status }));
    render(<ValidationForm projectId="project-123" />);
    if (status === 401) await waitFor(() => expect(replace).toHaveBeenCalledWith("/sign-in"));
    else expect(await screen.findByRole("heading", { name: "Validation access required" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Submit validation" })).not.toBeInTheDocument();
  });

  it("uses PATCH after a successful POST without reloading", async () => {
    render(<ValidationForm projectId="project-123" />);
    await screen.findByRole("button", { name: "Submit validation" });
    const user = userEvent.setup();
    for (const outcome of ["created", "updated"]) {
      await user.selectOptions(screen.getByLabelText("Validation decision"), "rejected");
      await user.type(screen.getByLabelText("Reviewer feedback"), "Feedback");
      await user.type(screen.getByLabelText("Questions"), "Question");
      await user.type(screen.getByLabelText("Next steps"), "Next");
      await user.click(screen.getByRole("button", { name: "Submit validation" }));
      expect(await screen.findByText(`Validation ${outcome} successfully.`)).toBeVisible();
    }
    expect(fetchMock.mock.calls.map(([, options]) => options.method)).toEqual(["GET", "POST", "PATCH"]);
  });
});
