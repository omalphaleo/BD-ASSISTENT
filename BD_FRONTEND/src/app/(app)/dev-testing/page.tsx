/**
 * The Dev testing landing route: opens Test recipients (task T-261).
 *
 * Needed so the single "Dev testing" menu link lands on a real screen. Holds no logic; the
 * server decides who may use each tool.
 */
import { redirect } from "next/navigation";

/** Sends the visitor to the Test recipients page. */
export default function DevTestingPage(): never {
  redirect("/dev-testing/test-recipients");
}
