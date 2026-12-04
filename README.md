# Foundry agents in Microsoft 365 Copilot and Teams through Copilot Studio and a private APIM (Method 6B)

Users in Microsoft 365 Copilot and Teams talk to a Copilot Studio agent that calls a **private**
Foundry agent through a **private APIM** over Power Platform virtual network support. APIM
validates each user's token, enforces per-user token limits and logs user-level usage for
showback and chargeback. No part of the path is reachable from the public internet.

This repo is the sibling of the Method 2 companion repo,
[foundry-m365-chargeback](https://github.com/jamesbas/foundry-m365-chargeback). It discovers the
Azure resources the companion created, reuses them, and creates only what's missing.

> **Status:** milestone M0 (scaffold). Nothing is deployed yet. The full README follows
> [docs/BUILD-SPEC.md](docs/BUILD-SPEC.md) Appendix B in milestone M10.

**Teardown order:** tear down this repo first, then the companion repo
([docs/reuse-and-ownership.md](docs/reuse-and-ownership.md)).

## License

[MIT](LICENSE)
