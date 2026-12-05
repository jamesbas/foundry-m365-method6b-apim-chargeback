# Copilot Studio agent and custom connector (BUILD-SPEC 8)

| Path | What it is |
|---|---|
| `connector/apiDefinition.swagger.json` | Swagger 2.0 template: one action, `InvokeAgent` (`POST /agents/{agentName}/responses`), body `{ input, previous_response_id }`, response `{ id, status, output_text, usage }`. `agentName` is internal, so makers can't change it |
| `connector/apiProperties.json` | Microsoft Entra ID OAuth settings, from `pac connector init --connection-template OAuthAAD`, with the per-connector redirect URI (`redirectMode: GlobalPerConnector`) |
| `topics/ask-foundry.yaml` | Starting YAML for the **Ask Foundry** topic (code editor) |
| `solution/` | The unpacked solution, exported from the environment with `scripts/35-import-solution.ps1 -Export` once the agent works. From then on this folder is the source of truth |
| `connector/mock/script.csx` | Test only: custom code for the **Foundry Gateway 6B Mock** connector, which answers like the gateway without calling anything ([Try it with the mock](#try-it-with-the-mock-no-azure)) |
| `solution-mock/` | Test only: the solution built against the mock, exported with `scripts/35-import-solution.ps1 -Mock -Export` |

The templates hold placeholders only. `scripts/30-build-connector.ps1` fills in the APIM host,
agent name, connector app, tenant and audience from the azd environment and writes the result to
`out/connector/` (git-ignored). No client secret is ever in this folder, `out/` or the azd
environment.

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
   Microsoft. Turn off generative orchestration so the demo topic's path is deterministic.
4. **Topic.** **Topics > Add a topic > From blank**, then **More (...) > Open code editor** and paste
   `topics/ask-foundry.yaml`. Save.
5. **Start event.** After *setQuestion*, add a **Log custom event** node named
   `foundry.call.start` with properties `userId` = `System.User.Id`, `conversationId` =
   `System.Conversation.Id` and `agentName`. No message text. `System.User.Id` is the token's `sub`
   claim, not the Entra object ID, so chargeback joins Copilot Studio events to gateway calls on
   the response ID, not the user.
6. **Connector call.** Add **Call an action** > **Foundry Agent Gateway 6B** > **Ask the Foundry
   agent**: Message = `Topic.Question`, Previous response id = `Global.FoundryResponseId`, output
   `Topic.AgentReply`. Use **end user credentials**, so each user signs in to the connector on first
   use and the gateway sees their own token.
7. **End event.** Before *sendReply*, add **Log custom event** `foundry.call.end` with the same IDs
   plus `responseId` = `Topic.AgentReply.id` and `status` = `Topic.AgentReply.status`.
8. **Token limit (429).** When the gateway returns 429, tell the user they've reached their token
   limit and to try again in a minute. If the action node offers error handling (continue on
   error), branch on it in the topic; otherwise add the message to the **On Error** system topic.
   <!-- VERIFY: how a Copilot Studio connector action exposes a 429 to the topic. -->
9. **Telemetry settings.** Leave **Log conversation details** and **Log sensitive Activity
   properties** off. The Application Insights connection is set in M7 (BUILD-SPEC 7.8).
10. **Publish and share** (manual): publish, add the Teams and Microsoft 365 Copilot channel, share
    with the test user group, and have a Teams admin approve it if your tenant requires that.
11. **Export.** `./scripts/35-import-solution.ps1 -Export`, review `git diff copilot-studio/solution`
    and commit.

## Try it with the mock (no Azure)

Build and test the agent and topic in any Power Platform environment, with no Azure, VNet link,
enterprise policy or Entra app. The **Foundry Gateway 6B Mock** connector has the same action and
schemas as the real one, no authentication, and custom code that answers like the gateway:

- **200** with `id`, `status`, `output_text` and `usage`. The reply says whether
  `previous_response_id` arrived, so you can see multi-turn wiring work. It never echoes the
  message.
- **429** with `Retry-After: 45` when the message contains `#throttle`.
- **400** for `stream: true`.

The environment's data policies must allow custom connectors. A Microsoft corporate developer
environment's default policy blocked the connection in December 2026. A tenant where you're a
Power Platform admin (for example a demo tenant) avoids that.

It doesn't test the private network path, the per-user sign-in to the gateway app, or
attribution. Those need the real connector in an environment linked to the enterprise policy.

1. **Connector and solution.** Run
   `./scripts/30-build-connector.ps1 -Mock -Deploy -PowerPlatformEnvironmentId <id> -SolutionName fm6bMethod6bMock`.
   It creates the solution if needed, then creates or updates the connector.
2. **Agent.** In Copilot Studio (copilotstudio.microsoft.com), pick the environment, then
   **Create > New agent**:
   - Skip the description and **Configure** it directly. Name: `Foundry Assistant 6B Mock`.
   - Select **Create**.
   - In **Settings**: turn off **generative orchestration** (classic mode), so the topic's path
     is deterministic.
   - **Settings > Advanced** (or the agent's solution setting): put the agent in the
     `fm6bMethod6bMock` solution.
3. **Topic.** **Topics > Add a topic > From blank**, then **More (...) > Open code editor**. Paste
   `topics/ask-foundry.yaml` and save.
4. **Connector call.** After *setQuestion*, add **Add a tool / Call an action > Connector**, search
   for **Foundry Gateway 6B Mock**, and pick **Ask the Foundry agent**.
   - Create the connection when asked. It needs no sign-in.
   - Inputs: Message = `Topic.Question`, Previous response id = `Global.FoundryResponseId`.
   - Output: `Topic.AgentReply`.
5. **Telemetry events (optional).** Add the two **Log custom event** nodes (steps 5 and 7 above).
   They only reach Application Insights if the agent has a connection string. Without one,
   they're still saved in the topic.
6. **Test** in the test pane:
   1. `Ask Foundry what is my budget`: a "First turn" reply.
   2. `Ask Foundry and next month?`: "Follow-up turn: previous response id resp_mock_... received".
   3. `Ask Foundry #throttle`: the 429 path. Note what the topic does: an error message, the
      **On Error** topic, or a branch you can test. That answers step 8's VERIFY.
7. **Export.** `./scripts/35-import-solution.ps1 -Mock -Export -PowerPlatformEnvironmentId <id>`
   writes the solution, including the topic as Copilot Studio saved it, to `solution-mock/`.
   Review `git diff` and commit.

To clean up, delete the agent, the connection and the `fm6bMethod6bMock` solution in the maker
portal. Nothing in Azure was involved.
