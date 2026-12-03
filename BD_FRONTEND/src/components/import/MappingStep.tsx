"use client";

/**
 * Column-mapping step of the import wizard (task M2-A2 UI; D-040, D-049, D-069, Q-IMPORT-11).
 *
 * Needed so the uploader can see how each file column maps to a lead field, fix a missing or
 * wrong header by choosing a field for the column, ignore columns (they stay in the raw rows),
 * and save the mapping. The source profile bar above the table (ProfileBar, D-114) lets every
 * role pick or create a profile and store this mapping in it. Field lists, aliases and the
 * mandatory-field rule come from the server; the "used twice" hint is a courtesy and the
 * server's 422 is the source of truth.
 */
import { useEffect, useState, type ReactNode } from "react";

import "@/lib/api-client";
import {
  listTargetFieldsImportsTargetFieldsGet,
  putMappingImportsImportIdMappingPut,
  readMappingImportsImportIdMappingGet,
  saveAsProfileDefaultImportsImportIdMappingSaveAsDefaultPost,
} from "@/lib/api/sdk.gen";
import type { MappingResponse, TargetFieldResponse } from "@/lib/api/types.gen";
import { errorMessage } from "@/lib/import/errors";
import {
  duplicateTargets,
  groupFields,
  selectionFromColumns,
  toEntries,
  type Selection,
} from "@/lib/import/mapping-form";
import { blockingIssueText, originText } from "@/lib/import/messages";

import ProfileBar from "@/components/import/ProfileBar";

// `leave` is the "Leave without importing" link, placed by the host so it sits in the action row.
type Props = Readonly<{
  importId: string;
  onDone: () => void;
  leave?: ReactNode;
  // The import's current profile and default country, so the bar starts on the saved choice.
  initialProfileId?: string | null;
  initialCountry?: string | null;
}>;

const IGNORE_VALUE = "";
const NO_HEADER_LABEL = "(no header)";

/** Renders the profile bar, the mapping table, save and continue. */
export default function MappingStep({
  importId,
  onDone,
  leave,
  initialProfileId = null,
  initialCountry = null,
}: Props) {
  const [mapping, setMapping] = useState<MappingResponse | null>(null);
  const [fields, setFields] = useState<TargetFieldResponse[]>([]);
  const [selection, setSelection] = useState<Selection>({});
  const [saved, setSaved] = useState<MappingResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const [current, targets] = await Promise.all([
        readMappingImportsImportIdMappingGet({ path: { import_id: importId } }),
        listTargetFieldsImportsTargetFieldsGet(),
      ]);
      if (cancelled) return;
      if (current.data && targets.data) {
        setMapping(current.data);
        setFields(targets.data);
        setSelection(selectionFromColumns(current.data.columns));
        if (current.data.is_saved) setSaved(current.data);
      } else {
        const failed = current.data ? targets : current;
        setError(errorMessage(failed.error, failed.response));
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [importId]);

  /** Changes one column's target; any edit invalidates the last save until saved again. */
  function choose(columnIndex: number, value: string) {
    setSelection((current) => ({
      ...current,
      [columnIndex]: value === IGNORE_VALUE ? null : value,
    }));
    setSaved(null);
    setNotice(null);
  }

  /** Sends the mapping; the server answers with what still blocks the import. */
  async function save() {
    setError(null);
    setNotice(null);
    setBusy(true);
    const result = await putMappingImportsImportIdMappingPut({
      path: { import_id: importId },
      body: { columns: toEntries(selection) },
    });
    setBusy(false);
    if (result.data) {
      setSaved(result.data);
      setMapping(result.data);
      return;
    }
    setError(errorMessage(result.error, result.response));
  }

  /**
   * Reloads the server's suggestions after a profile choice, so its saved columns show at once.
   * A mapping already saved for the file wins over a profile (server rule), so say so.
   */
  async function reloadMapping() {
    const current = await readMappingImportsImportIdMappingGet({ path: { import_id: importId } });
    if (!current.data) {
      setError(errorMessage(current.error, current.response));
      return;
    }
    setMapping(current.data);
    setSelection(selectionFromColumns(current.data.columns));
    setSaved(current.data.is_saved ? current.data : null);
    setNotice(
      current.data.is_saved
        ? "Your saved mapping for this file was kept; the profile applies to unsaved files."
        : null,
    );
  }

  /** Saves the table, then stores it as a profile's defaults; resolves to an error or null. */
  async function saveCurrentAs(profileId: string): Promise<string | null> {
    const result = await putMappingImportsImportIdMappingPut({
      path: { import_id: importId },
      body: { columns: toEntries(selection) },
    });
    if (!result.data) return errorMessage(result.error, result.response);
    setSaved(result.data);
    setMapping(result.data);
    const stored = await saveAsProfileDefaultImportsImportIdMappingSaveAsDefaultPost({
      path: { import_id: importId },
      body: { source_profile_id: profileId },
    });
    if (!stored.data) return errorMessage(stored.error, stored.response);
    setNotice(`Saved as the profile default (${stored.data.columns_in_defaults} columns).`);
    return null;
  }

  if (!mapping) {
    return error ? <p role="alert">{error}</p> : <p>Loading the columns…</p>;
  }

  const repeated = duplicateTargets(selection);
  const groups = groupFields(fields);
  const issues = saved?.blocking_issues ?? [];
  const canContinue = saved !== null && issues.length === 0;

  return (
    <section aria-labelledby="mapping-title">
      <h2 id="mapping-title">Map the columns</h2>
      <ProfileBar
        importId={importId}
        suggestions={mapping.profile_suggestions}
        initialProfileId={initialProfileId}
        initialCountry={initialCountry}
        onApplied={reloadMapping}
        saveCurrentAs={saveCurrentAs}
        disabled={busy}
      />
      <p>
        Choose which lead field each column fills. Columns set to &quot;Ignore&quot; stay in the raw
        rows and are not lost.
      </p>
      <div className="table-wrap">
        <table className="data-table mapping-table">
          <colgroup>
            <col className="col-index" />
            <col className="col-header" />
            <col className="col-maps-to" />
            <col />
          </colgroup>
          <thead>
            <tr>
              <th scope="col">#</th>
              <th scope="col">Column header</th>
              <th scope="col">Maps to</th>
              <th scope="col">Source of suggestion</th>
            </tr>
          </thead>
          <tbody>
            {mapping.columns.map((column) => {
              const label = column.source_header || NO_HEADER_LABEL;
              const current = selection[column.column_index];
              return (
                <tr key={column.column_index}>
                  <td>{column.column_index + 1}</td>
                  <td>{label}</td>
                  <td>
                    <select
                      aria-label={`Field for column ${column.column_index + 1}: ${label}`}
                      value={current ?? IGNORE_VALUE}
                      onChange={(event) => choose(column.column_index, event.target.value)}
                    >
                      <option value={IGNORE_VALUE}>Ignore this column</option>
                      {groups.map(([group, groupFields]) => (
                        <optgroup key={group} label={group}>
                          {groupFields.map((field) => (
                            <option key={field.key} value={field.key}>
                              {field.label}
                              {field.required ? " (required)" : ""}
                            </option>
                          ))}
                        </optgroup>
                      ))}
                    </select>
                    {/* Hints are sub-labels under the select, so they wrap inside the fixed
                      column and never change its width. */}
                    {current && repeated.has(current) && (
                      <span className="cell-hint" role="status">
                        Used by more than one column.
                      </span>
                    )}
                    {!column.source_header && current === null && (
                      <span className="cell-hint" role="status">
                        No header: assign a field or ignore it.
                      </span>
                    )}
                  </td>
                  <td>{originText(column.origin)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {issues.length > 0 && (
        <ul role="alert">
          {issues.map((code) => (
            <li key={code}>{blockingIssueText(code)}</li>
          ))}
        </ul>
      )}
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}

      {/* Sticky so the buttons stay in reach below a table of 70+ rows. */}
      <div className="action-bar">
        <button className="button" type="button" disabled={busy} onClick={() => void save()}>
          {busy ? "Saving…" : "Save mapping"}
        </button>
        <button className="button" type="button" disabled={busy || !canContinue} onClick={onDone}>
          Continue
        </button>
        {leave}
      </div>

    </section>
  );
}
