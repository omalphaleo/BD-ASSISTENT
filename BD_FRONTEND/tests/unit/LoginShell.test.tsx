/**
 * Component test for the login page frame (T-538).
 *
 * Needed so the redesigned page keeps its content (brand, headline, three features, footer) and
 * stays free of a "Forgot Password?" link while no password-reset flow exists. The form is
 * replaced by a stand-in; nothing is sent.
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import LoginShell from "@/components/login/LoginShell";

describe("LoginShell", () => {
  it("shows the brand, headline, sub text, three features and the footer around the form", () => {
    render(
      <LoginShell>
        <p>form stand-in</p>
      </LoginShell>,
    );

    expect(screen.getByText("Alphaleo BD")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Smarter Outreach.Stronger Connections.",
    );
    expect(screen.getByText(/Automate, personalize and grow/)).toBeInTheDocument();
    for (const feature of [
      "AI-Powered Email Sequences",
      "Track Performance in Real-Time",
      "Scale Your Outreach Effort",
    ]) {
      expect(screen.getByText(feature)).toBeInTheDocument();
    }
    expect(screen.getByText("Secure & Trusted")).toBeInTheDocument();
    expect(screen.getByText("Powered by Alphaleo BD")).toBeInTheDocument();
    expect(screen.getByText("form stand-in")).toBeInTheDocument();
  });

  it("has no Forgot Password link and no Google button (no such flow exists)", () => {
    render(
      <LoginShell>
        <p>form stand-in</p>
      </LoginShell>,
    );

    expect(screen.queryByText(/forgot password/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/google/i)).not.toBeInTheDocument();
  });
});
