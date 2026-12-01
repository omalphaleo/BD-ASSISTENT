/**
 * Old Source profiles route, kept as a redirect (task M2-A6 UI, T-192).
 *
 * Needed so bookmarks to /admin/source-profiles still work now that source profiles are the
 * first tab of the Mappings page.
 */
import { redirect } from "next/navigation";

/** Sends the visitor to the Mappings page. */
export default function SourceProfilesPage(): never {
  redirect("/admin/mappings");
}
