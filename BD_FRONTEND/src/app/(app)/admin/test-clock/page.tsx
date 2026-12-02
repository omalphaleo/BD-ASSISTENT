/**
 * The Test clock admin screen (shell from task M5-A0, filled in task M5-A9).
 *
 * Needed so an admin can move application time forward for demos and reset it. Holds no logic;
 * the panel and the server do the work.
 */
import TestClockPanel from "@/components/admin/sending/TestClockPanel";

/** Renders the test-clock controls. */
export default function TestClockPage() {
  return (
    <section>
      <h1>Test clock</h1>
      <TestClockPanel />
    </section>
  );
}
