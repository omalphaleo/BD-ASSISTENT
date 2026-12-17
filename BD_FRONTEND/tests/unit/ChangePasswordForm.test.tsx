/**
 * Component tests for the forced change-password form and the expired-invite login message (A7).
 *
 * Needed so the first-login flow cannot regress: the two new passwords must match before anything
 * is sent, the server's refusal sentences are shown, success enters the app, and an expired
 * temporary password gets its own login message while a wrong password keeps the fixed one.
 * The API client and router are faked; every password below is a synthetic value.
 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ChangePasswordForm from "@/components/ChangePasswordForm";
import LoginForm from "@/components/LoginForm";
import { STATUS_PRESENTATION, resendActionLabel } from "@/lib/admin/users";

const { changeMock, loginMock, replaceMock, refreshMock } = vi.hoisted(() => ({
  changeMock: vi.fn(),
  loginMock: vi.fn(),
  replaceMock: vi.fn(),
  refreshMock: vi.fn(),
}));

vi.mock("@/lib/api-client", () => ({
  changePasswordAuthChangePasswordPost: changeMock,
  loginAuthLoginPost: loginMock,
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: replaceMock, refresh: refreshMock }),
}));

const TEMP = "fake-temp-password";
const NEW = "a-new-fake-password-1";

async function fillAndSubmit(confirm: string) {
  const user = userEvent.setup();
  render(<ChangePasswordForm />);
  await user.type(screen.getByLabelText("Temporary password"), TEMP);
  await user.type(screen.getByLabelText(/^New password/), NEW);
  await user.type(screen.getByLabelText("Confirm new password"), confirm);
  await user.click(screen.getByRole("button", { name: "Save new password" }));
}

beforeEach(() => {
  vi.resetAllMocks();
});

describe("ChangePasswordForm", () => {
  it("mismatched confirmation: shows a message and sends nothing", async () => {
    await fillAndSubmit("something-else-entirely");
    expect(await screen.findByRole("alert")).toHaveTextContent("do not match");
    expect(changeMock).not.toHaveBeenCalled();
  });

  it("success: sends current and new password, then enters the app", async () => {
    changeMock.mockResolvedValue({ response: { ok: true, status: 204 } });
    await fillAndSubmit(NEW);
    await waitFor(() =>
      expect(changeMock).toHaveBeenCalledWith({
        body: { current_password: TEMP, new_password: NEW },
      }),
    );
    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/leads"));
    expect(refreshMock).toHaveBeenCalled();
  });

  it("400: shows the server's own sentence and stays on the page", async () => {
    changeMock.mockResolvedValue({
      error: { detail: "Current password is incorrect" },
      response: { ok: false, status: 400 },
    });
    await fillAndSubmit(NEW);
    expect(await screen.findByRole("alert")).toHaveTextContent("Current password is incorrect");
    expect(replaceMock).not.toHaveBeenCalled();
  });

  it("422: joins the validation messages", async () => {
    changeMock.mockResolvedValue({
      error: { detail: [{ msg: "String should have at least 12 characters" }] },
      response: { ok: false, status: 422 },
    });
    await fillAndSubmit(NEW);
    expect(await screen.findByRole("alert")).toHaveTextContent("at least 12 characters");
  });

  it("no answer (network error): shows the unreachable message", async () => {
    changeMock.mockRejectedValue(new Error("network"));
    await fillAndSubmit(NEW);
    expect(await screen.findByRole("alert")).toHaveTextContent("Cannot reach the server");
  });
});

describe("LoginForm 401 messages", () => {
  async function signIn() {
    const user = userEvent.setup();
    render(<LoginForm />);
    await user.type(screen.getByLabelText("Email"), "someone@example.test");
    await user.type(screen.getByLabelText("Password"), TEMP);
    await user.click(screen.getByRole("button", { name: /sign in/i }));
  }

  it("expired temporary password: shows the server's sentence", async () => {
    loginMock.mockResolvedValue({
      error: { detail: "Your temporary password has expired. Ask an admin to resend your invite." },
      response: { status: 401 },
    });
    await signIn();
    expect(await screen.findByRole("alert")).toHaveTextContent("temporary password has expired");
  });

  it("generic 401 detail: keeps the one fixed message", async () => {
    loginMock.mockResolvedValue({
      error: { detail: "Invalid email or password" },
      response: { status: 401 },
    });
    await signIn();
    expect((await screen.findByRole("alert")).textContent).toBe("Incorrect email or password.");
  });
});

describe("users helpers", () => {
  it("every server status has a label and the resend wording follows the status", () => {
    expect(Object.keys(STATUS_PRESENTATION).sort()).toEqual(["active", "expired", "inactive", "pending"]);
    expect(resendActionLabel("pending")).toBe("Resend invite");
    expect(resendActionLabel("expired")).toBe("Resend invite");
    expect(resendActionLabel("active")).toBe("Reset password");
  });
});
