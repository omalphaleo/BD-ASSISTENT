/**
 * The shared header of the three Dev Testing pages (T-205).
 *
 * Needed so Test Recipients, Test Clock and Simulate Reply open with the same title and
 * description now that each is its own sidebar page (the tab row is gone). Holds no logic.
 */
import PageHeader from "@/components/ui/PageHeader";

/** Renders the Dev Testing title and description. */
export default function DevTestingHeader() {
  return (
    <PageHeader
      title="Dev Testing"
      description="Test email delivery, manage campaign timing, and simulate prospect replies without affecting real prospects."
    />
  );
}
