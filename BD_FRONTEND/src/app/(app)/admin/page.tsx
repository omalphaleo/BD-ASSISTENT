/**
 * The Admin landing route: opens Sending limits (task B3 shell, M5-A9, changed in T-213/T-214).
 *
 * Needed so the single "Admin" menu link lands on a real screen instead of an overview list; the
 * other admin screens are reached from the Admin tab row. Holds no logic; the server decides who
 * may open each screen.
 */
import { redirect } from "next/navigation";

/** Sends the visitor to the Sending limits page. */
export default function AdminPage(): never {
  redirect("/admin/limits");
}
