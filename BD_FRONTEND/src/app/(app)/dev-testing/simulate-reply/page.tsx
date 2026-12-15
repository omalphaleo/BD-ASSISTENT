/**
 * The Simulate reply route under Dev testing (task M6-B7).
 *
 * Needed so an admin can inject a fake prospect reply at /dev-testing/simulate-reply while the
 * mock sender is active. Holds no logic; the form and the server do the work and the server
 * decides who may simulate.
 */
import SimulateReplyForm from "@/components/simulate-reply/SimulateReplyForm";

/** Renders the Simulate reply form. */
export default function SimulateReplyPage() {
  return <SimulateReplyForm />;
}
