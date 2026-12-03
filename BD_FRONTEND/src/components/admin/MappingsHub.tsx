"use client";

/**
 * The "Mappings" admin page body: manual mappings only (industry and state), D-114.
 *
 * Needed because source profiles moved into the import mapping step (ProfileBar) for every
 * role; this admin page keeps only the admin-only value mappings. It just renders the existing
 * screen; every call and rule lives there and on the server.
 */
import MappingsScreen from "@/components/admin/MappingsScreen";

/** Renders the manual mapping screen. */
export default function MappingsHub() {
  return <MappingsScreen />;
}
