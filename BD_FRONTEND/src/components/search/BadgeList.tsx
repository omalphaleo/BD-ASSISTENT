/**
 * The status badges and flags of one result row (task M3-A3, shared Badge since T-207).
 *
 * Needed so each lead shows the five approved badges (cooling off, replied, possible duplicate,
 * unverified email, opted out; D-067, D-106) and its status flags in the shared status colours:
 * danger for opted out, warning for cooling off, replied and possible duplicate (a person should
 * look), neutral for an unverified email, success for the flags. The server decides which apply;
 * this only turns them into words and colours. A lead with none shows nothing (no dash).
 */
import Badge, { type BadgeTone } from "@/components/ui/Badge";
import type { Badge as LeadBadge, LeadStatusFlagType } from "@/lib/api/types.gen";
import { FLAG_LABELS } from "@/lib/search/filters";
import { BADGE_LABELS, BADGE_TITLES, COOLING_EXPLANATION } from "@/lib/search/format";

/** Status colour family per badge (lib/status.ts tones). */
const BADGE_TONE: Record<LeadBadge, BadgeTone> = {
  opted_out: "danger",
  replied: "warning",
  possible_duplicate: "warning",
  unverified_email: "neutral",
  cooling_off: "warning",
};

/** Renders the flags and badges; renders nothing when there are none. */
export default function BadgeList({
  badges,
  flags,
  coolingUntil,
}: Readonly<{
  badges: readonly LeadBadge[];
  flags: readonly LeadStatusFlagType[];
  /** Formatted end of the cooling period, for the Cooling off explanation. */
  coolingUntil?: string;
}>) {
  if (badges.length === 0 && flags.length === 0) return null;
  return (
    <>
      {flags.map((flag) => (
        <Badge tone="success" key={flag}>
          {FLAG_LABELS[flag]}
        </Badge>
      ))}
      {badges.map((badge) => (
        <Badge
          tone={BADGE_TONE[badge]}
          key={badge}
          title={badge === "cooling_off" ? COOLING_EXPLANATION(coolingUntil) : BADGE_TITLES[badge]}
        >
          {BADGE_LABELS[badge]}
        </Badge>
      ))}
    </>
  );
}
