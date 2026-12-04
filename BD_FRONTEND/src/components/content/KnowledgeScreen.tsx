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
 */
import { Fragment, useEffect, useState } from "react";

import styles from "./KnowledgeScreen.module.css";

import KnowledgeItemForm, { type ItemFormValues } from "@/components/content/KnowledgeItemForm";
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
import { useLoad, type LoadResult } from "@/lib/content/useLoad";

type Tab = KnowledgeItemStatus | "all";
/** The string "new" while creating, an item id while editing, null when the form is closed. */
type Editing = string | null;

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

      <div className={styles.toolbar}>
        <div role="tablist" aria-label="Item status" className={styles.toolbarGroup}>
          {STATUS_TABS.map((option) => (
            <button
              key={option.value}
              role="tab"
              type="button"
              aria-selected={tab === option.value}
              className={tab === option.value ? "button" : "button button-secondary"}
              onClick={() => setTab(option.value)}
            >
              {option.label}
            </button>
          ))}
        </div>
        <div className={styles.toolbarGroup}>
          {isAdmin && editing === null && (
            <button className="button" type="button" onClick={() => setEditing("new")}>
              New item
            </button>
          )}
        </div>
      </div>

      <form className="toolbar" aria-label="Filter items" onSubmit={(event) => event.preventDefault()}>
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

      <Notice message={notice} onClose={() => setNotice(null)} />
      {isAdmin && editing !== null && (editing === "new" || editedItem) && (
        <KnowledgeItemForm
          // A different item (or a new one) starts a fresh form.
          key={editing}
          item={editedItem}
          busy={busy}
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
      {!loading && data && (
        <div className="fit-scroll fit-scroll-snug">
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
                <td className="table-empty" colSpan={isAdmin ? 7 : 6}>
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
    </section>
  );
}
