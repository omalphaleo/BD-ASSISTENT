/**
 * Horizontal sub-tabs of the Settings area: Voice & Profiles and Email Structures (T-180).
 *
 * Needed so the two writing-settings screens read as one Settings section, in the same underline
 * tab style as the Import area. Links only: every rule and permission stays on the server (every
 * role may view these settings, D-113).
 */
import Link from "next/link";

export type SettingsTabId = "voice" | "structures";

const SETTINGS_TABS: readonly { id: SettingsTabId; label: string; path: string }[] = [
  { id: "voice", label: "Voice & Profiles", path: "/content/voice" },
  { id: "structures", label: "Email Structures", path: "/content/structures" },
];

/** Renders the tab row; `active` is the tab of the page that shows it. */
export default function SettingsTabs({ active }: Readonly<{ active: SettingsTabId }>) {
  return (
    <nav className="tabs" aria-label="Settings sections">
      {SETTINGS_TABS.map((tab) => (
        <Link
          key={tab.id}
          href={tab.path}
          className="tab"
          aria-current={tab.id === active ? "page" : undefined}
        >
          {tab.label}
        </Link>
      ))}
    </nav>
  );
}
