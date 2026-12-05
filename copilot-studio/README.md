# Copilot Studio agent and custom connector (BUILD-SPEC 8)

| Path | What it is |
|---|---|
| `connector/apiDefinition.swagger.json` | Swagger 2.0 template: one action, `InvokeAgent` (`POST /agents/{agentName}/responses`), body `{ input, previous_response_id }`, response `{ id, status, output_text, usage }`. `agentName` is internal, so makers can't change it |
| `connector/apiProperties.json` | Microsoft Entra ID OAuth settings, from `pac connector init --connection-template OAuthAAD`, with the per-connector redirect URI (`redirectMode: GlobalPerConnector`) |
| `topics/ask-foundry.yaml` | Starting YAML for the **Ask Foundry** topic (code editor) |
| `solution/` | The unpacked solution, exported from the environment with `scripts/35-import-solution.ps1 -Export` once the agent works. From then on this folder is the source of truth |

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

1. **Solution.** In Power Apps (make.powerapps.com), **Solutions > New solution**: display name
   `Method 6B chargeback`, name `Method6BChargeback`. (Or set `PP_SOLUTION_NAME` to your own.)
2. **Connector.** `./scripts/30-build-connector.ps1 -Deploy` creates `Foundry Agent Gateway (6B)`
   in that solution. In **Custom connectors > Foundry Agent Gateway (6B) > Security**, paste the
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
6. **Connector call.** Add **Call an action** > **Foundry Agent Gateway (6B)** > **Ask the Foundry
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
