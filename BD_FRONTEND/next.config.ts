/**
 * Next.js build configuration for the Alphaleo BD frontend.
 *
 * Needed so the production build is self-contained (the Dockerfile copies `.next/standalone`,
 * which only exists with `output: "standalone"`) and so the dev server can be opened from a
 * LAN address, not only localhost.
 */
import type { NextConfig } from "next";

// Dev only: hosts (comma-separated, for example "10.53.1.149") allowed to load /_next/* dev
// resources. Without this the browser cannot hydrate the page when opened via a LAN IP, so forms
// fall back to a native GET submit and put the email and password in the URL.
const devOrigins = (process.env.DEV_ALLOWED_ORIGINS ?? "")
  .split(",")
  .map((host) => host.trim())
  .filter(Boolean);

const nextConfig: NextConfig = {
  output: "standalone",
  allowedDevOrigins: devOrigins,
};

export default nextConfig;
