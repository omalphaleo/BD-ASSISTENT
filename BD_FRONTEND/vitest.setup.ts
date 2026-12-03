// Vitest setup file, run before every test file (task B4).
// Needed to add the DOM matchers (toBeInTheDocument, toBeDisabled, ...) and to unmount rendered
// components after each test so one test never sees another test's page. Also defines the shared
// empty GET /imports SDK mock used by import tests that mount ImportHistory.
import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

type EmptyImportHistorySdkMock = {
  listImportsImportsGet: () => Promise<{
    data: { items: []; total: number; limit: number; offset: number };
    response: { status: number };
  }>;
};

declare global {
  var createEmptyImportHistorySdkMock: () => EmptyImportHistorySdkMock;
}

globalThis.createEmptyImportHistorySdkMock = () => ({
  listImportsImportsGet: async () => ({
    data: { items: [], total: 0, limit: 50, offset: 0 },
    response: { status: 200 },
  }),
});

// Vitest globals are off, so Testing Library cannot register its automatic cleanup itself.
afterEach(() => {
  cleanup();
});
