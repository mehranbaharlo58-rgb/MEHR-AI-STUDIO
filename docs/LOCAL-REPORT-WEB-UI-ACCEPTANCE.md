# Local Construction Report Web UI — Verification Checklist

This checklist defines the acceptance boundary for the local browser interface.

## Automated acceptance

- [x] The home page responds with Persian RTL HTML and does not load remote assets.
- [x] The daily-report API returns the same Markdown output as the MCP tool for valid inputs.
- [x] Missing required fields and malformed dates return HTTP 400.
- [x] Unknown fields are rejected; callers cannot select a tenant or alter server configuration.
- [x] Non-JSON requests are rejected with HTTP 415.
- [x] Request bodies larger than 64 KiB are rejected while streaming with HTTP 413.
- [x] Security headers include nosniff, frame denial, no-referrer, no-store, and a restrictive CSP.
- [x] The server refuses non-loopback bind addresses.
- [x] Ruff, pytest, package build, clean-wheel installation, and installed self-check all pass.

## Manual acceptance on the target device

1. Install the wheel produced by the successful CI run.
2. Run `mehr-ai-studio-site`.
3. Open `http://127.0.0.1:8765` on the same device.
4. Enter a sample project, date, location, supervisor, and at least one work item.
5. Generate the report and compare its content with the expected Persian sections.
6. Verify copy and Markdown download.
7. Stop the process and confirm the local page is no longer served.

## Explicit non-goals

This local MVP does not provide user accounts, cloud synchronization, persistent report history, PDF export, drawing analysis, quantity takeoff, multi-user access, or public deployment. Do not expose it on a LAN or public interface.