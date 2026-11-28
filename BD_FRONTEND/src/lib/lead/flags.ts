/**
 * Display helpers for the lead status flags control (task M3-B2).
 *
 * Needed so the flag names and their order live in one tested place instead of inside the
 * component. Presentation only: the server decides who may set a flag, rejects a flag set twice
 * and applies the effect on eligibility (Qualified and Handed Off make a lead ineligible), so
 * nothing here checks a role or a rule.
 */
import type { LeadStatusFlagType } from "@/lib/api-client";

/** The six flags of D-101 in display order, with their readable names. */
export const FLAG_OPTIONS: ReadonlyArray<{ value: LeadStatusFlagType; label: string }> = [
  { value: "qualified", label: "Qualified" },
  { value: "handed_off_to_sales", label: "Handed off to sales" },
  { value: "existing_customer", label: "Existing customer" },
  { value: "in_conversation", label: "In conversation" },
  { value: "partner", label: "Partner" },
  { value: "competitor", label: "Competitor" },
];

/** Returns the readable name of a flag, or the raw value if the server sends one this build does not know. */
export function flagLabel(flagType: string): string {
  return FLAG_OPTIONS.find((option) => option.value === flagType)?.label ?? flagType;
}
