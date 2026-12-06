# Copilot Studio agent and custom connector (BUILD-SPEC 8)

| Path | What it is |
|---|---|
| `connector/apiDefinition.swagger.json` | Swagger 2.0 template: one action, `InvokeAgent` (`POST /agents/{agentName}/responses`), body `{ input, previous_response_id }`, response `{ id, status, output_text, usage }`. `agentName` is internal, so makers can't change it |
| `connector/apiProperties.json` | Microsoft Entra ID OAuth settings, from `pac connector init --connection-template OAuthAAD`, with the per-connector redirect URI (`redirectMode: GlobalPerConnector`) |
| `topics/ask-foundry.yaml` | Starting YAML for the **Ask Foundry** topic (code editor), with the connector node's YAML in its comments |
| `topics/on-error.yaml` | The **On Error** system topic with a token-limit (429) branch |
| `topics/conversational-boosting.yaml` | The **Conversational boosting** system topic, redirected to Ask Foundry so every message reaches the gateway |
| `solution/` | The unpacked solution, exported from the environment with `scripts/35-import-solution.ps1 -Export` once the agent works. From then on this folder is the source of truth |
| `connector/mock/script.csx` | Test only: custom code for the **Foundry Gateway 6B Mock** connector, which answers like the gateway without calling anything ([Try it with the mock](#try-it-with-the-mock-no-azure)) |
| `solution-mock/` | Test only: the solution built against the mock, exported with `scripts/35-import-solution.ps1 -Mock -Export` |

The templates hold placeholders only. `scripts/30-build-connector.ps1` fills in the APIM host,
agent name, connector app, tenant and audience from the azd environment and writes the result to
`out/connector/` (git-ignored). No client secret is ever in this folder, `out/` or the azd
environment.

**Never add custom code to the real connector.** Learn ("Data policies for custom connectors"):
in an environment linked to an Azure virtual network, "requests that custom code sends use a public
endpoint instead of your virtual network". The real connector has no script, so its calls take the
delegated subnet to the private APIM. Only the mock has custom code, and it calls nothing.

## The gateway response

APIM reduces a successful agent response to `id`, `status`, `output_text` (the text of the agent's
message) and `usage`. The raw Foundry response has no `output_text` and also echoes the agent's
instructions and tool configuration, which callers shouldn't see.

## Build the agent (first time, in Copilot Studio)

Do this once in the Power Platform environment linked to the enterprise policy; afterwards the
solution in this folder is imported with `scripts/35-import-solution.ps1`.

1. **Solution.** `./scripts/30-build-connector.ps1 -Deploy` creates the empty solution
   `Method6BChargeback` (or `PP_SOLUTION_NAME`) if it isn't there yet: publisher `Method6B`, prefix
   `NAME_PREFIX`.
2. **Connector.** The same run creates `Foundry Agent Gateway 6B` in that solution. In **Custom connectors > Foundry Agent Gateway 6B > Security**, paste the
   connector app's client secret and select **Update connector**. Copy the **Redirect URL**, then
   `azd env set CONNECTOR_REDIRECT_URI <URL>` and rerun `./scripts/05-entra-apps.ps1`.
3. **Agent.** In Copilot Studio, inside the solution, create the agent
   `Contoso Foundry Assistant (6B)`. **Settings > Security > Authentication**: Authenticate with
   Microsoft. **Settings > Generative AI > Orchestration**: **No** (classic orchestration), so the
   demo topic's path is deterministic. In a demo tenant (December 2026) the agent was left on
   generative orchestration by mistake: plain questions in Teams and Microsoft 365 Copilot Chat
   got answers from the model's general knowledge and never reached the gateway.
4. **Topic.** **Topics > Add a topic > From blank**, then **More (...) > Open code editor**, replace
   everything with `topics/ask-foundry.yaml`, and **Save** as `Ask Foundry`. The file holds the
   trigger and *setQuestion* only, and saves as is. A pasted node can't refer to
   `Topic.AgentReply` before the connector node that creates it exists; the editor reports
   "Identifier not recognized" (PowerFxError). So add the connector node in the designer first
   (step 6), then paste the rest (step 7).
5. **Start event.** After *setQuestion*, add a **Log custom event** node named
   `foundry.call.start` with properties `userId` = `System.User.Id`, `conversationId` =
   `System.Conversation.Id` and `agentName`. No message text. `System.User.Id` is the token's `sub`
   claim, not the Entra object ID, so chargeback joins Copilot Studio events to gateway calls on
   the response ID, not the user.
6. **Connector call.** Select **+** after *setQuestion* (or after the start event, if you added
   it) > **Add a tool** > **Connector** > **Ask
   the Foundry agent - Foundry Agent Gateway 6B**, and create the connection. Keep **End user
   credentials** (the default), so each user signs in to the connector on first use and the
   gateway sees their own token. The designer binds Message and names the output
   `Topic.InvokeAgent`.
7. **Finish in the code editor.** Reopen **Open code editor** and edit the connector node as the
   comments in `topics/ask-foundry.yaml` show:
   - Add `previous_response_id: =Global.FoundryResponseId` under `binding`, next to
     `input: =Topic.Question`.
   - Rename the output variable to `Topic.AgentReply`.
   - Append the *setResponseId* (`Global.FoundryResponseId` = `Topic.AgentReply.id`) and *sendReply*
     (`{Topic.AgentReply.output_text}`) nodes.

   Then, if you want the telemetry events, add **Log custom event** `foundry.call.end` after
   *setResponseId* with the same IDs as step 5 plus `responseId` = `Topic.AgentReply.id` and
   `status` = `Topic.AgentReply.status`.
8. **Token limits (429 and quota 403).** A connector action that gets an HTTP error doesn't return
   to the topic: Copilot Studio stops it and runs the **On Error** system topic. Open **Topics >
   System > On Error > Open code editor**, replace everything with `topics/on-error.yaml`, and
   save. It's the default topic plus two branches at the top. Both were checked with the real
   gateway in a demo tenant (December 2026):
   - **Per-minute limit (429):** "You've reached your token limit for now." `System.Error.Message`
     contains "code 429". Copilot Studio retries a 429 three times before it gives up, so one
     blocked message shows as three 429 rows in `fn6b_GatewayCalls`.
   - **Token quota (403, `TOKEN_QUOTA_PER_USER`):** "You've used your token quota for this
     period." Copilot Studio reports it as `ConnectorAuthorizationError` ("returned an
     authorization error (HTTP 403). The connection may need to be reauthorized") and drops the
     gateway's "Token quota is exceeded" text, so the branch matches the error code. Without this
     branch the user sees that misleading reauthorize message.
9. **Every message to Foundry.** With classic orchestration, a message that doesn't match the
   Ask Foundry trigger runs the **Conversational boosting** system topic, which answers from the
   model's general knowledge. Replace it with `topics/conversational-boosting.yaml` (code editor,
   as in step 8) so it redirects to Ask Foundry. Checked in December 2026: plain questions then
   reached the gateway from the test pane, Teams and Microsoft 365 Copilot Chat.
10. **Telemetry settings.** Leave **Log conversation details** and **Log sensitive Activity
   properties** off. C1 is dropped (Q3): Copilot Studio can't send to the private, Entra-only
   Application Insights, so leave the agent's Application Insights connection string empty
   ([runbook section 7](../docs/demo-runbook.md#7-telemetry-copilot-studio-events-c1-and-foundry-traces-c4-build-spec-78)).
11. **Publish and share** (manual): publish, add the Teams and Microsoft 365 Copilot channel, share
    with the test user group, and have a Teams admin approve it if your tenant requires that. In
    a demo tenant (December 2026) the agent's Teams link said "This app cannot be found" until
    **Channels > Microsoft 365 and Microsoft Teams > Availability options > Show to my teammates and
    shared users** was saved. After that the link opened the app (add `&tenantId=<tenant>` to open
    the right tenant in Teams on the web).
12. **Export.** If the agent was created outside the solution (for example in Default Solution),
    add it first:
    `pac solution add-solution-component --solutionUniqueName Method6BChargeback --component <agent ID> --componentType bot --AddRequiredComponents`.
    Then `./scripts/35-import-solution.ps1 -Export`, review `git diff copilot-studio/solution`
    and commit. The export swaps the tenant ID, the two app IDs and the APIM host in the
    connector for `{{AZURE_TENANT_ID}}`, `{{ENTRA_CONNECTOR_APP_ID}}`, `{{ENTRA_GATEWAY_APP_ID}}`
    and `{{APIM_GATEWAY_HOST}}`; import fills them back in from the azd environment.

**What users see the first time** (December 2026): in Teams and again in Microsoft 365 Copilot
Chat, the first call shows a **Connect to continue** card ("I'll use your credentials to connect
… Foundry Agent Gateway 6B … Ask the Foundry agent") with **Allow** and **Cancel**. A user who
already has a connection (here the maker, from the test pane) only selects **Allow**; there was no
second sign-in. A new user is expected to sign in to the connector there too (not yet run: the
demo tenant had one user).

## Try it with the mock (no Azure)

Build and test the agent and topic in any Power Platform environment, with no Azure, VNet link,
enterprise policy or Entra app. The **Foundry Gateway 6B Mock** connector has the same action and
schemas as the real one, no authentication, and custom code that answers like the gateway:

- **200** with `id`, `status`, `output_text` and `usage`. The reply says whether
  `previous_response_id` arrived, so you can see multi-turn wiring work. It never echoes the
  message.
- **429** with `Retry-After: 45` when the message contains `#throttle`.
- **403** with `Retry-After: 60` and "Token quota is exceeded" when it contains `#quota`.
- **400** for `stream: true`.

Two things in the environment decide whether this works:

- **Data policy.** It must allow custom connectors. In December 2026, a Microsoft corporate
  developer environment's default policy blocked the connection.
- **Copilot Studio licence.** Agents built with the Copilot Studio that comes with Microsoft 365
  Copilot can't call connectors. In December 2026, a demo tenant's **Add a tool** panel offered
  only **Basic tools** (flows), and the agent page offered **Start a trial**. Custom connectors
  need a Copilot Studio licence (or the trial). The same applies to the real connector.

It doesn't test the private network path, the per-user sign-in to the gateway app, or
attribution. Those need the real connector in an environment linked to the enterprise policy.

1. **Connector and solution.** Run
   `./scripts/30-build-connector.ps1 -Mock -Deploy -PowerPlatformEnvironmentId <id> -SolutionName fm6bMethod6bMock`.
   It creates the solution if needed, then creates or updates the connector.
2. **Agent.** In Copilot Studio, pick the environment, then **Agents**:
   - Open the menu next to **New agent** (its default creates an autonomous agent) and choose
     **Agent (Standard)**: the classic agent with topics.
   - Name it `Foundry Assistant 6B Mock`.
   - Under **Agent settings (Optional) > Solution**, pick `fm6bMethod6bMock`. In December 2026
     the list offered only the two default solutions right after the solution was imported. If
     it's missing, create the agent in **Default Solution** and add it to `fm6bMethod6bMock` before
     exporting (step 8). That route worked in both demo runs (mock and real agent), so you don't
     need to wait for the list.
3. **Topic.** As step 4 above.
4. **Connector call.** As steps 6 and 7 above, picking **Ask the Foundry agent - Foundry Gateway 6B
   Mock**. Create the connection when asked; it needs no sign-in. In December 2026 Copilot Studio
   showed "We couldn't enable this connection. Try again." after the connection was created, but
   the topic saved and the calls worked.
5. **Token limit.** As step 8 above (`topics/on-error.yaml`).
6. **Telemetry events (optional).** Add the two **Log custom event** nodes (steps 5 and 7 above).
   They only reach Application Insights if the agent has a connection string. Without one,
   they're still saved in the topic.
7. **Test** in the test pane. Results from December 2026:
   1. `Ask Foundry what is my budget`: "Mock reply from the Method 6B gateway stand-in. First turn:
      no previous response id."
   2. `Ask Foundry and next month?`: "... Follow-up turn: previous response id resp_mock_...
      received." `Global.FoundryResponseId` carried the first reply's ID.
   3. `Ask Foundry #throttle`: with the default On Error topic, the test pane showed
      `ConnectorRequestFailure` and "returned an HTTP error with code 429. Inner Error: Token
      limit is exceeded. Try again in 45 seconds. (mock)". With `topics/on-error.yaml`: "You've
      reached your token limit for now. Please try again in a minute."
8. **Add the agent to the solution** if you created it in Default Solution:
   `pac solution add-solution-component --solutionUniqueName fm6bMethod6bMock --component <agent ID> --componentType bot --AddRequiredComponents`.
   The agent ID is in its Copilot Studio URL (`.../bots/<agent ID>/...`). pac rejected the
   numeric component type; the name `bot` works. `--AddRequiredComponents` brings in the topics
   and the connection reference.
9. **Export.** `./scripts/35-import-solution.ps1 -Mock -Export -PowerPlatformEnvironmentId <id>`
   writes the solution, including the topics as Copilot Studio saved them, to `solution-mock/`.
   Review `git diff` and commit.

To clean up, delete the agent, the connection and the `fm6bMethod6bMock` solution in the maker
portal. Nothing in Azure was involved.
