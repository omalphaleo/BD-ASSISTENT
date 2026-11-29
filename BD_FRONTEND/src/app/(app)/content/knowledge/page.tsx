/**
 * Knowledge base route (task M4-A5).
 *
 * Needed so the menu link "Knowledge base" opens the list of items the AI may draw on. The page
 * only renders the client component; every rule and permission is enforced by the server.
 */
import KnowledgeScreen from "@/components/content/KnowledgeScreen";

/** Renders the knowledge base screen. */
export default function KnowledgeBasePage() {
  return <KnowledgeScreen />;
}
