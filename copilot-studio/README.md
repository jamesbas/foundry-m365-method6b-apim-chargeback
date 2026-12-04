# Copilot Studio agent and custom connector

Placeholder. Milestone M6 (BUILD-SPEC section 8) fills this in:

- `connector/`: the custom connector. `apiDefinition.swagger.json` is generated from a template
  with the APIM gateway host; `apiProperties.json` holds the Entra ID OAuth settings. The client
  secret never goes into this folder.
- `solution/`: the unpacked Copilot Studio solution (`pac solution unpack`) with the
  `Ask Foundry` topic and the C1 custom events (`foundry.call.start`, `foundry.call.end`; IDs
  only, no message text).
