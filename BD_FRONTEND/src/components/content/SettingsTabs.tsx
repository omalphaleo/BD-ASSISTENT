/**
 * Horizontal sub-tabs of the Settings area: Voice & Profiles and Email structures (T-180).
 *
 * Needed so the two writing-settings screens read as one Settings section, drawn by the shared
 * Tabs component (T-262). Links only: every rule and permission stays on the server (every
 * role may view these settings, D-113).
 */
import PageBreadcrumb from "@/components/ui/PageBreadcrumb";
import Tabs from "@/components/ui/Tabs";

export type SettingsTabId = "voice" | "structures";

const SETTINGS_TABS: readonly { id: SettingsTabId; label: string; path: string }[] = [
  { id: "voice", label: "Voice & Profiles", path: "/content/voice" },
  { id: "structures", label: "Email structures", path: "/content/structures" },
];

/** Renders the tab row; `active` is the tab of the page that shows it. */
export default function SettingsTabs({ active }: Readonly<{ active: SettingsTabId }>) {
  const activeLabel = SETTINGS_TABS.find((tab) => tab.id === active)?.label ?? "Voice & Profiles";
  return (
    <>
      {/* Breadcrumb heading first (it is the page h1), then the tab bar. */}
      <PageBreadcrumb
        plain
        items={[
          { label: "Settings" },
          { label: "Email Settings", href: "/content/voice" },
          { label: activeLabel },
        ]}
      />
      <Tabs
        label="Settings sections"
        activeId={active}
        tabs={SETTINGS_TABS.map((tab) => ({ id: tab.id, label: tab.label, href: tab.path }))}
      />
    </>
  );
}
