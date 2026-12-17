# Security policy

## Report a vulnerability privately

Use **Security → Report a vulnerability** on the [repository's Security
page](https://github.com/naru-jpn/autocruise/security) when available. If the form
is unavailable, contact a maintainer through an existing private channel.
Keep vulnerability details out of issues, pull requests and public discussions.

Include the affected version or commit, your environment, the steps needed
to reproduce the problem and its potential impact. Use synthetic data or a
test account. Remove credentials, device identifiers and personal information
from any examples or logs.

## Supported versions

Before the first release, security fixes target `main`. After the first
release, fixes target the latest release line. Backports to older versions
are not guaranteed.

## Running autocruise safely

- Review scenarios and AI-generated actions before running them. Use a test
  account and confirm the target device before granting control in Studio.
- Keep Studio and device services on loopback. Store provider credentials
  outside the project and keep them out of scenario files.
- Check [provider settings](docs/ai-providers.md) before sending screen
  content to a remote service. Text redaction does not mask screenshots.
- Review [run evidence](docs/evidence-and-logs.md) before sharing it.
  Screenshots, UI trees and logs can contain private app data.
