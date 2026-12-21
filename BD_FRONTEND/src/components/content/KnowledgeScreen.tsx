"use client";

/**
 * The Knowledge base screen: items the AI may draw on (task M4-A5, D-088, D-113).
 *
 * Needed so every BD user can read the approved facts the AI writes from, and so an admin can
 * create, edit, approve and retire items and see whether each approved item is embedded (the AI
 * uses only items that are approved and embedded). The status tabs call the server's status
 * filter; type, size, industry and title filters run in the browser on the loaded items. Admins
 * get the action buttons; everyone else gets a read-only list. The role only chooses the
 * layout: the server enforces the lifecycle and who may act, and a refusal appears as a message.
 * T-610: admins also get an "Add" menu (upload a document or paste text) and the tabs Items (this
 * list, unchanged), Review (approve proof points) and Sources; reps see the list only.
 * T-613: the Add menu also offers "Import from website" (a dialog; success opens Sources).
 * T-619 (layout only): ONE "Add" menu (Write an item, Upload document, Add text, Import from
 * website); the item form opens in a dialog instead of inline; underline page tabs and light Status
 * chips; a banner (Items and Sources) and the Review badge show the waiting proof points; separate
 * empty states for "no items at all" and "filters matched nothing".
 */
import { Fragment, useEffect, useState } from "react";

import styles from "./KnowledgeScreen.module.css";

import KnowledgeAddMenu from "@/components/content/KnowledgeAddMenu";
import KnowledgeItemForm, { type ItemFormValues } from "@/components/content/KnowledgeItemForm";
import KnowledgeReviewPanel from "@/components/content/KnowledgeReviewPanel";
import KnowledgeSourcesPanel from "@/components/content/KnowledgeSourcesPanel";
import KnowledgeTextDialog from "@/components/content/KnowledgeTextDialog";
import KnowledgeUploadDialog from "@/components/content/KnowledgeUploadDialog";
import KnowledgeWebsiteDialog from "@/components/content/KnowledgeWebsiteDialog";
import Notice, { type NoticeMessage } from "@/components/content/Notice";
import { useCurrentUser } from "@/lib/auth-context";
import {
  approveKnowledgeItemKnowledgeItemsItemIdApprovePost,
  createKnowledgeItemKnowledgeItemsPost,
  listKnowledgeItemsKnowledgeItemsGet,
  retireKnowledgeItemKnowledgeItemsItemIdRetirePost,
  updateKnowledgeItemKnowledgeItemsItemIdPatch,
  type IndustryProfileKey,
  type KnowledgeItemResponse,
  type KnowledgeItemStatus,
  type KnowledgeItemType,
  type SizeProfileKey,
} from "@/lib/content/api";
import { changedFields, formatDateTime } from "@/lib/content/config";
import {
  EMPTY_KNOWLEDGE_FILTERS,
  embeddingLabel,
  embeddingNote,
  filterKnowledgeItems,
  INDUSTRY_LABELS,
  SIZE_LABELS,
  STATUS_LABELS,
  STATUS_TABS,
  TYPE_LABELS,
  type KnowledgeFilters,
} from "@/lib/content/knowledge";
import { describeContentFailure } from "@/lib/content/messages";
import { listKnowledgeCandidatesKnowledgeCandidatesGet } from "@/lib/content/knowledgeSources";
import { useLoad, type LoadResult } from "@/lib/content/useLoad";
import Button from "@/components/ui/Button";
import EmptyState from "@/components/ui/EmptyState";
import SegmentedControl from "@/components/ui/SegmentedControl";
import Tabs from "@/components/ui/Tabs";
import { useToast } from "@/components/ui/Toast";

type Tab = KnowledgeItemStatus | "all";
/** The string "new" while creating, an item id while editing, null when the form is closed. */
type Editing = string | null;

/** The page tabs an admin sees (T-610). */
type PageTab = "items" | "review" | "sources";
type AddDialog = "upload" | "text" | "website" | null;

/** Renders the status tabs, the filters, the item list and (for admins) the actions. */
export default function KnowledgeScreen() {
  const isAdmin = useCurrentUser().role === "admin";
  const [tab, setTab] = useState<Tab>("all");
  const [filters, setFilters] = useState<KnowledgeFilters>(EMPTY_KNOWLEDGE_FILTERS);
  const [editing, setEditing] = useState<Editing>(null);
  const [retiringId, setRetiringId] = useState<string | null>(null);
  const [expandedItemId, setExpandedItemId] = useState<string | null>(null);
  const [notice, setNotice] = useState<NoticeMessage | null>(null);
  const [busy, setBusy] = useState(false);
  const notify = useToast();
  const [pageTab, setPageTab] = useState<PageTab>("items");
  const [addDialog, setAddDialog] = useState<AddDialog>(null);
  // Bumped when a source is added or a decision is made, so the other tabs and the count reload.
  const [sourcesVersion, setSourcesVersion] = useState(0);
  const [highlightId, setHighlightId] = useState<string | null>(null);

  useEffect(() => {
    if (notice?.kind !== "success") return;
    const timeout = window.setTimeout(() => setNotice(null), 15000);
    return () => window.clearTimeout(timeout);
  }, [notice]);

  const { data, error, loading, reload } = useLoad(
    () =>
      listKnowledgeItemsKnowledgeItemsGet({
        query: { item_status: tab === "all" ? undefined : tab },
      }),
    tab,
  );
  // Waiting proof points for the Review badge. Reps never call the endpoint.
  const waiting = useLoad<{ total: number }>(
    async () => (isAdmin ? listKnowledgeCandidatesKnowledgeCandidatesGet({ query: { limit: 1 } }) : {}),
    `waiting${sourcesVersion}`,
  );
  const waitingCount = waiting.data?.total;
  const showItems = !isAdmin || pageTab === "items";
  const waitingTotal = waitingCount ?? 0;

  /** A source was added: say so and show it on the Sources tab. */
  function handleSourceAdded(name: string, isWebsite = false) {
    setAddDialog(null);
    notify(
      isWebsite
        ? "Website import started"
        : `"${name}" was added. It is being processed; proof points will appear under Review.`,
    );
    setHighlightId(null);
    setSourcesVersion((version) => version + 1);
    setPageTab("sources");
  }

  /** The "Already added" link: open the Sources tab with that source marked. */
  function showExistingSource(sourceId: string) {
    setAddDialog(null);
    setHighlightId(sourceId);
    setSourcesVersion((version) => version + 1);
    setPageTab("sources");
  }

  const items = filterKnowledgeItems(data?.items ?? [], filters);
  const editedItem = data?.items.find((item) => item.id === editing) ?? null;

  /** Runs one write call, shows the result and reloads the list on success. */
  async function perform(call: Promise<LoadResult<KnowledgeItemResponse>>, success: string) {
    setBusy(true);
    setNotice(null);
    const result = await call;
    setBusy(false);
    if (!result.data) {
      setNotice({ kind: "error", text: describeContentFailure(result.response?.status, result.error) });
      // The item may have changed or gone meanwhile: show the server's current list.
      if (result.response?.status === 404 || result.response?.status === 409) reload();
      return false;
    }
    setNotice({ kind: "success", text: success });
    reload();
    return true;
  }

  async function handleSave(values: ItemFormValues) {
    if (editedItem) {
      const changes = changedFields(
        {
          title: editedItem.title,
          body: editedItem.body,
          size_tags: editedItem.size_tags,
          industry_tags: editedItem.industry_tags,
        },
        {
          title: values.title,
          body: values.body,
          size_tags: values.size_tags,
          industry_tags: values.industry_tags,
        },
      );
      if (Object.keys(changes).length === 0) {
        setEditing(null);
        return;
      }
      const saved = await perform(
        updateKnowledgeItemKnowledgeItemsItemIdPatch({ path: { item_id: editedItem.id }, body: changes }),
        editedItem.status === "approved"
          ? "Saved. The item is a draft again and must be approved."
          : "Item saved.",
      );
      if (saved) setEditing(null);
      return;
    }
    const created = await perform(
      createKnowledgeItemKnowledgeItemsPost({ body: values }),
      "Item saved as a draft. Approve it to make it available to the AI.",
    );
    if (created) setEditing(null);
  }

  async function handleRetire(item: KnowledgeItemResponse) {
    setRetiringId(null);
    await perform(
      retireKnowledgeItemKnowledgeItemsItemIdRetirePost({ path: { item_id: item.id } }),
      "Item retired. The AI no longer uses it.",
    );
  }

  return (
    <section className="fit-page">
      <h1>Knowledge base</h1>
      <p>
        These are the facts the AI may draw on when it writes emails. It uses only items
        that are approved and embedded.{" "}
        {isAdmin ? "You can create, edit, approve and retire items." : "Only an admin can change them."}
      </p>

      {isAdmin && (
        <div className={styles.pageTabsRow}>
          <Tabs
            variant="tablist"
            label="Knowledge sections"
            flush
            className={styles.pageTabs}
            look="filter"
            activeId={pageTab}
            tabs={[
              { id: "items", label: "Items" },
              {
                id: "review",
                label: "Review",
                badge: waitingCount && waitingCount > 0 ? waitingCount : undefined,
                ariaLabel: waitingCount ? `Review, ${waitingCount} waiting` : "Review",
              },
              { id: "sources", label: "Sources" },
            ]}
            onSelect={(id) => {
              setPageTab(id as PageTab);
              if (id === "items") reload();
            }}
          />
          <KnowledgeAddMenu
            onWrite={() => {
              setNotice(null);
              setEditing("new");
            }}
            onUpload={() => setAddDialog("upload")}
            onAddText={() => setAddDialog("text")}
            onImportWebsite={() => setAddDialog("website")}
          />
        </div>
      )}
      {isAdmin && pageTab !== "review" && waitingTotal > 0 && (
        <div className={styles.banner} role="status">
          <span>
            {waitingTotal === 1
              ? "1 proof point is waiting for review."
              : `${waitingTotal} proof points are waiting for review.`}
          </span>
          <Button variant="primary" size="sm" onClick={() => setPageTab("review")}>
            Review now
          </Button>
        </div>
      )}
      {isAdmin && pageTab === "review" && (
        <KnowledgeReviewPanel
          refreshKey={sourcesVersion}
          onChanged={() => setSourcesVersion((version) => version + 1)}
          onItemsChanged={reload}
        />
      )}
      {isAdmin && pageTab === "sources" && (
        <KnowledgeSourcesPanel
          refreshKey={sourcesVersion}
          highlightId={highlightId}
          onChanged={() => setSourcesVersion((version) => version + 1)}
        />
      )}
      {isAdmin && addDialog === "upload" && (
        <KnowledgeUploadDialog
          onClose={() => setAddDialog(null)}
          onAdded={(source) => handleSourceAdded(source.name)}
          onShowSource={showExistingSource}
        />
      )}
      {isAdmin && addDialog === "text" && (
        <KnowledgeTextDialog
          onClose={() => setAddDialog(null)}
          onAdded={(source) => handleSourceAdded(source.name)}
          onShowSource={showExistingSource}
        />
      )}

      {isAdmin && addDialog === "website" && (
        <KnowledgeWebsiteDialog
          onClose={() => setAddDialog(null)}
          onAdded={(source) => handleSourceAdded(source.name, true)}
          onShowSource={showExistingSource}
        />
      )}

      {showItems && (<>
      <div className={styles.statusRow}>
        <span className={styles.caption} aria-hidden="true">
          Status
        </span>
        <SegmentedControl
          label="Item status"
          value={tab}
          options={STATUS_TABS.map((option) => ({ id: option.value, label: option.label }))}
          onChange={(id) => setTab(STATUS_TABS.find((option) => option.value === id)!.value)}
        />
      </div>

      <form className={`toolbar ${styles.filterForm}`} aria-label="Filter items" onSubmit={(event) => event.preventDefault()}>
        <label className="field">
          <span>Title contains</span>
          <input
            type="text"
            value={filters.search}
            onChange={(event) => setFilters({ ...filters, search: event.target.value })}
          />
        </label>
        <label className="field">
          <span>Type</span>
          <select
            value={filters.type}
            onChange={(event) => setFilters({ ...filters, type: event.target.value as KnowledgeItemType | "" })}
          >
            <option value="">Any type</option>
            {Object.entries(TYPE_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Company size</span>
          <select
            value={filters.size}
            onChange={(event) => setFilters({ ...filters, size: event.target.value as SizeProfileKey | "" })}
          >
            <option value="">Any size</option>
            {Object.entries(SIZE_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Industry</span>
          <select
            value={filters.industry}
            onChange={(event) =>
              setFilters({ ...filters, industry: event.target.value as IndustryProfileKey | "" })
            }
          >
            <option value="">Any industry</option>
            {Object.entries(INDUSTRY_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
      </form>

      {/* While the item dialog is open a refusal is shown inside it, not behind it. */}
      {!(isAdmin && editing !== null) && <Notice message={notice} onClose={() => setNotice(null)} />}
      {isAdmin && editing !== null && (editing === "new" || editedItem) && (
        <KnowledgeItemForm
          // A different item (or a new one) starts a fresh form.
          key={editing}
          item={editedItem}
          busy={busy}
          error={notice?.kind === "error" ? notice.text : null}
          onSave={(values) => void handleSave(values)}
          onCancel={() => setEditing(null)}
        />
      )}

      {loading && <p aria-live="polite">Loading…</p>}
      {error && (
        <p className="notice notice-error" role="alert">
          {error}
        </p>
      )}
      {!loading && data && data.items.length === 0 && tab === "all" && (
        <div className={styles.emptyCard}>
          <EmptyState
            title={isAdmin ? "No approved items yet." : "No knowledge base items yet."}
            description={
              !isAdmin
                ? undefined
                : waitingTotal > 0
                  ? `${waitingTotal} proof point${waitingTotal === 1 ? " is" : "s are"} waiting for your review.`
                  : "Use Add to upload a document or import your website."
            }
            action={
              isAdmin && waitingTotal > 0 ? (
                <Button variant="primary" onClick={() => setPageTab("review")}>
                  Go to Review
                </Button>
              ) : undefined
            }
          />
        </div>
      )}
      {!loading && data && !(data.items.length === 0 && tab === "all") && (
        <div className={`fit-scroll fit-scroll-snug ${styles.tableCard}`}>
        <table className={`data-table ${styles.table}`}>
          <caption className="visually-hidden">Knowledge items</caption>
          <thead>
            <tr>
              <th scope="col">Title</th>
              <th scope="col">Type</th>
              <th scope="col">Status</th>
              <th scope="col">Tags</th>
              <th scope="col">Embedding</th>
              <th scope="col">Updated</th>
              {isAdmin && <th scope="col">Actions</th>}
            </tr>
          </thead>
          <tbody>
            {items.length === 0 ? (
              <tr>
                <td className={`table-empty ${styles.emptyCell}`} colSpan={isAdmin ? 7 : 6}>
                  No knowledge base items match these filters.
                </td>
              </tr>
            ) : items.map((item) => {
              const note = embeddingNote(item);
              const isExpanded = expandedItemId === item.id;
              const tags = [
                ...item.size_tags.map((tag) => SIZE_LABELS[tag] ?? tag),
                ...item.industry_tags.map((tag) => INDUSTRY_LABELS[tag] ?? tag),
              ];
              return (
                <Fragment key={item.id}>
                  <tr>
                    <td>
                      <strong>{item.title}</strong>
                      <button
                        className={styles.textToggle}
                        type="button"
                        aria-expanded={isExpanded}
                        onClick={() => setExpandedItemId(isExpanded ? null : item.id)}
                      >
                        {isExpanded ? "▾ Hide text" : "▸ Show text"}
                      </button>
                    </td>
                  <td>{TYPE_LABELS[item.type] ?? item.type}</td>
                  <td>
                    <span
                      className={`badge ${
                        item.status === "draft"
                          ? "badge-warn"
                          : item.status === "approved"
                            ? "badge-ok"
                            : "badge-info"
                      }`}
                    >
                      {STATUS_LABELS[item.status] ?? item.status}
                    </span>
                  </td>
                  <td>
                    <div className={styles.tags}>
                      {tags.length > 0 ? (
                        tags.map((tag) => (
                          <span className={`${styles.tag} badge badge-info`} key={tag}>
                            {tag}
                          </span>
                        ))
                      ) : (
                        <span>—</span>
                      )}
                    </div>
                  </td>
                  <td>
                    {embeddingLabel(item)}
                    {note && <p className="field-hint">{note}</p>}
                  </td>
                  <td className={styles.updated}>{formatDateTime(item.updated_at)}</td>
                  {isAdmin && (
                    <td>
                      <div className={styles.actionsCell}>
                        {item.status !== "retired" && (
                          <button
                            className="button button-secondary"
                            type="button"
                            aria-label={`Edit ${item.title}`}
                            onClick={() => setEditing(item.id)}
                          >
                            Edit
                          </button>
                        )}
                        {item.status === "draft" && (
                          <button
                            className="button"
                            type="button"
                            aria-label={`Approve ${item.title}`}
                            disabled={busy}
                            onClick={() =>
                              void perform(
                                approveKnowledgeItemKnowledgeItemsItemIdApprovePost({
                                  path: { item_id: item.id },
                                }),
                                "Item approved. Its embedding is being created.",
                              )
                            }
                          >
                            Approve
                          </button>
                        )}
                        {item.status !== "retired" && retiringId !== item.id && (
                          <button
                            className="button button-secondary"
                            type="button"
                            aria-label={`Retire ${item.title}`}
                            onClick={() => setRetiringId(item.id)}
                          >
                            Retire
                          </button>
                        )}
                        {retiringId === item.id && (
                          <span role="group" aria-label={`Confirm retiring ${item.title}`}>
                            <span>Retiring cannot be undone.</span>
                            <button
                              className="button"
                              type="button"
                              disabled={busy}
                              onClick={() => void handleRetire(item)}
                            >
                              Confirm retire
                            </button>
                            <button
                              className="button button-secondary"
                              type="button"
                              onClick={() => setRetiringId(null)}
                            >
                              Keep item
                            </button>
                          </span>
                        )}
                      </div>
                    </td>
                  )}
                  </tr>
                  {isExpanded && (
                    <tr className={styles.expandedRow}>
                      <td colSpan={isAdmin ? 7 : 6}>
                        <div className={styles.expandedContent}>
                          {item.body.replace(/\*\*(.*?)\*\*/g, "$1")}
                        </div>
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
        </div>
      )}
      </>)}
    </section>
  );
}
