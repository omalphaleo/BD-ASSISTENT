"use client";

/**
 * The Structures screen: the three email layouts (task M4-A5, D-084, D-112, D-113).
 *
 * Needed so every BD user can see which parts of each email the app inserts (greeting, call to
 * action, signature, footer) and which the AI writes, and so an admin can edit the values and
 * restore the built-in defaults. The role only chooses the layout; the server enforces access.
 * The Company details card (T-526) above the structures holds the email signature's company data.
 */
import Link from "next/link";

import CompanyDetailsCard from "@/components/content/CompanyDetailsCard";
import StructureCard from "@/components/content/StructureCard";
import { useCurrentUser } from "@/lib/auth-context";
import { listStructuresContentStructuresGet } from "@/lib/content/api";
import { useLoad } from "@/lib/content/useLoad";
import SettingsTabs from "@/components/content/SettingsTabs";
import PageHeader from "@/components/ui/PageHeader";

/** Renders the first email and the two follow-ups, in sequence order. */
export default function StructuresScreen() {
  const isAdmin = useCurrentUser().role === "admin";
  const { data, error, loading, reload } = useLoad(() => listStructuresContentStructuresGet());

  return (
    <section>
      {/* Tab bar first, then the header: same order as the Configuration pages. */}
      <SettingsTabs active="structures" />
      <PageHeader
        description={
          <>
            Every email in an email sequence is built from these sections. The app inserts the fixed
            ones; the AI writes the others. Reps can edit only the AI-written parts of a draft.{" "}
            {isAdmin ? "You can edit the values here." : "Only an admin can change them."} See also
            the <Link href="/content/voice">voice</Link>.
          </>
        }
      />
      <CompanyDetailsCard isAdmin={isAdmin} />
      {loading && <p aria-live="polite">Loading…</p>}
      {error && (
        <p className="notice notice-error" role="alert">
          {error}{" "}
          <button className="button button-secondary" type="button" onClick={reload}>
            Try again
          </button>
        </p>
      )}
      {data?.structures.map((structure) => (
        <StructureCard key={structure.id} structure={structure} isAdmin={isAdmin} />
      ))}
    </section>
  );
}
