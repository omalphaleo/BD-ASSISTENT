/**
 * Unit tests of the execution monitor's display helpers.
 *
 * Needed so the countdown arithmetic (which must ignore a wrong browser clock), the status
 * wording and the failure messages cannot regress unnoticed. Pure functions: no network, no DOM.
 */
import { describe, expect, it } from "vitest";

import {
  countdownText,
  describeMonitorFailure,
  displayStatus,
  displayStatuses,
  hasSendingRows,
  monitorStatusClass,
  monitorStatusLabel,
  percentSent,
  nextCountdownIndex,
  queueCountdown,
  secondsUntilNext,
} from "@/lib/monitor/monitor";

describe("secondsUntilNext", () => {
  const serverNow = "2026-12-07T10:00:00Z";

  it("counts down from the server clock, not the browser clock", () => {
    // Server says 10:00:00, next send 10:00:22; 5 s have passed since the answer arrived.
    expect(
      secondsUntilNext("2026-12-07T10:00:22Z", serverNow, 1_000, 6_000),
    ).toBe(17);
  });

  it("never goes below zero once the send is due", () => {
    expect(secondsUntilNext("2026-12-07T10:00:22Z", serverNow, 0, 60_000)).toBe(
      0,
    );
  });

  it("is null when nothing is scheduled or a date is unreadable", () => {
    expect(secondsUntilNext(null, serverNow, 0, 0)).toBeNull();
    expect(secondsUntilNext("not a date", serverNow, 0, 0)).toBeNull();
  });
});

describe("countdownText", () => {
  it("shows the live countdown only while running", () => {
    expect(countdownText("running", 22)).toBe("Next email sending in 22s…");
    expect(countdownText("running", 0)).toBe("Sending the next email now…");
    expect(countdownText("running", null)).toBe(
      "Waiting for the next scheduler pass…",
    );
    expect(countdownText("running", 25, true)).toBe(
      "Starting sending window — first email sends in 25s…",
    );
    expect(countdownText("paused", 22)).toBe("Sending is not active.");
  });
});

describe("status wording", () => {
  it("names each campaign state and gives each its own style", () => {
    expect(monitorStatusLabel("pending_admin_approval")).toBe(
      "Waiting for Admin Approval",
    );
    const classes = [
      "running",
      "paused",
      "pending_admin_approval",
      "completed",
    ].map(monitorStatusClass);
    expect(new Set(classes).size).toBe(4);
  });

  it("rounds the sent percentage and handles an empty queue", () => {
    expect(percentSent(10, 100)).toBe(10);
    expect(percentSent(1, 3)).toBe(33);
    expect(percentSent(0, 0)).toBe(0);
  });
});

describe("describeMonitorFailure", () => {
  it("maps the server's fixed codes to plain sentences", () => {
    expect(describeMonitorFailure(409, { code: "approval_pending" })).toContain(
      "admin must approve",
    );
    expect(
      describeMonitorFailure(409, { code: "message_not_editable" }),
    ).toContain("unsent");
    expect(describeMonitorFailure(403, undefined)).toContain("not allowed");
    expect(describeMonitorFailure(undefined, undefined)).toContain(
      "Cannot reach",
    );
  });
});

describe("displayStatus and hasSendingRows", () => {
  const now = Date.parse("2026-12-07T10:00:00Z");

  it("a scheduled email whose time has come reads sending, a future one stays queued", () => {
    expect(
      displayStatus({ status: "scheduled", when: "2026-12-07T09:59:59Z" }, now),
    ).toBe("sending");
    expect(
      displayStatus({ status: "scheduled", when: "2026-12-07T10:00:20Z" }, now),
    ).toBe("scheduled");
  });

  it("only the email going out reads Sending; waiting ones stay Queued, delivered ones Sent", () => {
    const rows = [
      { status: "sent", when: "2026-12-07T09:59:00Z" },
      { status: "planned", when: "2026-12-07T09:59:50Z" },
      { status: "planned", when: "2026-12-07T09:59:55Z" },
      { status: "planned", when: "2026-12-10T09:00:00Z" },
    ];
    expect(displayStatuses(rows, now)).toEqual([
      "sent",
      "sending",
      "planned",
      "planned",
    ]);
  });

  it("a queued email counts down on the server clock and reads Sending at zero", () => {
    const row = { status: "scheduled", when: "2026-12-07T10:00:21Z" };
    expect(queueCountdown(row, "scheduled", now)).toBe(21);
    expect(queueCountdown(row, "scheduled", now + 20_500)).toBe(1);
    // Time reached: no countdown, and the row now displays as sending.
    expect(queueCountdown(row, "scheduled", now + 21_000)).toBeNull();
    expect(displayStatus(row, now + 21_000)).toBe("sending");
  });

  it("no countdown for far-off follow-ups or for rows that are not queued", () => {
    const far = { status: "planned", when: "2026-12-10T09:00:00Z" };
    expect(queueCountdown(far, "planned", now)).toBeNull();
    expect(queueCountdown({ status: "sent", when: "2026-12-07T10:00:20Z" }, "sent", now)).toBeNull();
  });

  it("only the next email shows a countdown, not every queued row inside the window (T-343)", () => {
    const rows = [
      { status: "planned", when: "2026-12-07T10:00:34Z" }, // second in line
      { status: "planned", when: "2026-12-07T10:00:09Z" }, // next to go
      { status: "planned", when: "2026-12-10T09:00:00Z" }, // days away
      { status: "sent", when: "2026-12-07T09:50:00Z" },
    ];
    const shown = displayStatuses(rows, now);
    expect(nextCountdownIndex(rows, shown, now)).toBe(1);
    expect(nextCountdownIndex([rows[2], rows[3]], ["planned", "sent"], now)).toBe(-1);
  });

  it("a scheduled email already sending keeps the planned ones queued", () => {
    const rows = [
      { status: "scheduled", when: "2026-12-07T09:59:58Z" },
      { status: "planned", when: "2026-12-07T09:59:50Z" },
    ];
    expect(displayStatuses(rows, now)).toEqual(["sending", "planned"]);
  });

  it("other statuses are shown as the server says", () => {
    for (const status of ["planned", "held", "sent", "failed", "sending"]) {
      expect(displayStatus({ status, when: "2026-12-07T09:00:00Z" }, now)).toBe(
        status,
      );
    }
  });

  it("asks for faster refreshes only while something is being or about to be sent", () => {
    const soon = { status: "scheduled", when: "2026-12-07T10:00:02Z" };
    const later = { status: "scheduled", when: "2026-12-07T10:00:25Z" };
    expect(hasSendingRows([soon], now)).toBe(true);
    expect(hasSendingRows([later], now)).toBe(false);
    expect(hasSendingRows([{ status: "sending" }], now)).toBe(true);
    expect(hasSendingRows([{ status: "sent" }], now)).toBe(false);
  });
});
