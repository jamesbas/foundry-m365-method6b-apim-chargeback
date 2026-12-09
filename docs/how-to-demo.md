# How to demo Method 6B

A presenter's guide to showing this repo: what to set up, what to click and what to say. It
assumes the demo environment is already built ([README quick start](../README.md#quick-start),
or `/build-demo` with GitHub Copilot) and that `out/findings.md` is up to date.

There are three ways to run it:

| Version | Length | Use it for |
|---|---|---|
| [Short version](#the-5-minute-version) | 5 minutes | A quick look inside a wider meeting |
| [Main track](#the-main-track-2030-minutes) | 20–30 minutes | The standard demo for architects, security and FinOps |
| [Deep dives](#deep-dives-optional) | 5–10 minutes each | Follow-up questions from a technical audience |

In the main track, **Show** is what's on screen and **Say** is a suggested talk track. Put it in
your own words.

## Before the demo

Do these the day before, then again an hour before.

- [ ] **The environment is healthy.** Run `/build-demo status` or read `out/findings.md`. G1–G5
      should match the README's "What the demo proves" table.
- [ ] **Two test users, two browser profiles.** Sign each one in to Teams (and Microsoft 365
      Copilot Chat) in its own profile or InPrivate window. Both must be in the test user group
      and have connected once (the **Connect to continue** card), so nobody sees a sign-in prompt
      live. With only one user, you can show throttling but not "the other user keeps working".
- [ ] **Make the token limit easy to hit.** The default (2,000 tokens a minute per user) is hard
      to reach with short questions. Lower it so two or three questions cross it, then try it:

      ```powershell
      azd env get-value TOKENS_PER_MINUTE_PER_USER     # note the current value
      azd env set TOKENS_PER_MINUTE_PER_USER 500       # an example; test that it trips
      azd provision                                    # works while the policy is linked
      ```

- [ ] **Warm up the path at least 15 minutes before.** Ask each user a question in Teams. The
      first connector call after a quiet period can return 503 from Power Platform; a retry works.
      Gateway and LLM logs take a few minutes to land, so the warm-up calls are what the queries
      and workbook show if the live ones haven't arrived yet.
- [ ] **Open these tabs:**
  1. The architecture diagram ([docs/images/method-06b-observability-chargeback.png](images/method-06b-observability-chargeback.png))
  2. Teams as user A, and Teams as user B
  3. Microsoft 365 Copilot Chat as user A (optional)
  4. Log Analytics on the workspace, with the queries from this page pasted in
  5. The workbook: **Monitor > Workbooks > Method 6B chargeback (\<environment\>)**
  6. `out/findings.md`
  7. A terminal on a laptop **off** VPN, in the repo folder
- [ ] **Hide what shouldn't be on screen:** subscription and tenant IDs, the connector's client
      secret and its **Security** tab, and anyone's real email if you're not in a demo tenant.

## The 5-minute version

1. **The problem** (1 minute, the diagram). Microsoft 365 Copilot and Teams can only call agent
   endpoints on the public internet, so a private Foundry project can't publish to them directly.
   Method 6B keeps the whole path private and puts a gateway in front of the agent.
2. **It just works for the user** (1 minute, Teams as user A). Ask a question and get the
   agent's answer.
3. **The gateway knows who asked** (1 minute, Log Analytics). Run the `fn6b_GatewayCalls` query
   from [step 4](#4-the-gateway-knows-who-asked-4-minutes): the user's object ID comes from the
   token APIM validated, and the caller IP is in a Power Platform delegated subnet.
4. **Per-user limits** (1 minute, Teams). User A asks until the token-limit message appears;
   user B asks and gets an answer.
5. **Chargeback** (1 minute, the workbook's **Per-user chargeback** tab). Every row is priced,
   attributed to a user and cost center, and labeled `GatewayJwt` / `Exact`.

## The main track (20–30 minutes)

### 1. The problem and the options (3 minutes)

**Show:** the architecture diagram.

**Say:**

> Lots of organizations run Foundry Agent Service privately: a private endpoint, public network
> access disabled. Microsoft 365 Copilot and Teams can only call agent endpoints that are
> reachable from the public internet, so you can't just publish the agent. There are about ten
> ways to bridge that gap. Method 2, Foundry's own REST API publishing, is the default, and it
> already gives you observability and chargeback.
>
> Method 6B is for when you need more than tracking: a **gateway** that checks who the user is
> on every call and can **enforce** per-user limits. Users talk to a Copilot Studio agent. Its
> connector runs inside your virtual network through Power Platform virtual network support and
> calls a private APIM. APIM validates the user's token, applies a per-user token limit, logs
> usage, and calls the private Foundry agent with its own managed identity. Nothing on the path
> is reachable from the internet.

Point at each hop on the diagram: Teams, Copilot Studio, the delegated subnets, APIM, Foundry,
and the logs flowing to Log Analytics.

### 2. Nothing is public (2 minutes)

**Show:** the terminal on the laptop off VPN.

```powershell
python scripts/25-smoke-gateway.py --tests S2
```

**Say:**

> This laptop is on the internet, outside the network. The gateway either doesn't resolve, doesn't
> connect, or refuses the call. There's no public way in. The only way in for users is Copilot
> Studio running inside the virtual network.

Optional: show the Foundry account's **Networking** blade in the portal with public network
access disabled.

### 3. The user experience (5 minutes)

**Show:** Teams as user A. Open the agent and ask a question, for example "In two sentences,
what is a cost center?". Then ask a follow-up that depends on the first answer.

**Say:**

> To the user it's just an agent in Teams. Behind it, Copilot Studio called our connector with
> *this user's* Entra token, and the answer came from the private Foundry agent. The follow-up
> kept context: the gateway passes Foundry's response ID back, so the conversation continues
> in Foundry.

If you have it, repeat the question in **Microsoft 365 Copilot Chat** to show the same agent
there.

**If they ask about sign-in:** on first use, each user sees a **Connect to continue** card and
selects **Allow**. That's the per-user OAuth connection, and it's why the gateway sees a real
user, not a shared service account.

### 4. The gateway knows who asked (4 minutes)

**Show:** Log Analytics.

```kusto
fn6b_GatewayCalls(ago(1h), now())
| project TimeGenerated, UserOid, AgentName, ResponseCode, ResponseId, CallerIpAddress
| order by TimeGenerated desc
```

**Say:**

> Here's every call that reached the agent. `UserOid` is the user's Entra object ID, and it comes
> only from the token APIM validated. A caller can't set it in a header. `CallerIpAddress` is in
> one of the Power Platform delegated subnets, which shows the call came through virtual network
> support and not over the internet.
>
> We never log prompts or replies. APIM's LLM message logging is off, and Copilot Studio's
> conversation logging is off too.

Point out your two test users' rows if they're both there.

### 5. Per-user limits (5 minutes)

**Show:** Teams as user A. Ask questions until the agent replies:

> *You've reached your token limit for now. Please try again in a minute.*

Then switch to Teams as user B and ask a question. It gets an answer.

**Say:**

> User A has hit their per-user token limit. APIM keys the limit on the user's object ID, so
> user B isn't affected. The call that crossed the limit still completed; the *next* one was
> refused with HTTP 429 and a `Retry-After`. Copilot Studio turned that into a friendly message.
> Only a gateway in front of the agent can do this. It's the main reason to choose 6B over
> Method 2.

**Show:** the workbook's **Enforcement** tab: the 429s, and the tokens left when each call was
admitted.

**Nuance worth mentioning:** Copilot Studio retries a 429 three times, so one blocked message
shows as three 429 rows. Count blocked messages, not rows. A per-period **quota** (optional) is a
different policy and returns 403 with its own message (see the [deep dive](#quota-vs-rate-limit)).

### 6. Chargeback (5 minutes)

**Show:** the workbook, tab by tab.

| Tab | What to point at |
|---|---|
| **Overview** | Calls, users, tokens and cost by day; 429s and quota 403s by user |
| **Per-user chargeback** | Cost by user, cost center, agent and model. Every row says `AttributionMethod = GatewayJwt`, `Confidence = Exact` |
| **Reconciliation** | Gateway token counts match Foundry's own traces, response by response |
| **Method 2 vs 6B** | The same agent's usage as Method 2 attributes it (shown when the companion's functions exist) |
| **Export** | Cost-center totals with no user IDs: what FinOps receives |

**Say:**

> Because the user's identity comes from a validated token, attribution is exact for every agent
> type, including prompt agents that have no code of their own. We price tokens from a model
> pricing table that FinOps owns, look up each user's cost center, and reconcile against
> Foundry's traces so we know we didn't miss or double count anything. The monthly export checks
> its own totals before it writes the file.

Optional, in the terminal: `python scripts/80-export-chargeback.py --month <yyyy-MM>`.

### 7. Wrap-up (2 minutes)

**Show:** the README's [Method 2 vs Method 6B](../README.md#method-2-vs-method-6b) table.

**Say:**

> Choose Method 2 by default: it already gives you observability, showback and per-user
> chargeback. Choose 6B when you need per-user quotas or throttling, a user identity verified by
> a gateway, or exact per-user chargeback for prompt agents. The trade-offs are Copilot Studio
> capacity, a premium connector, a Managed Environment, delegated subnets in two regions and two
> orchestrators.
>
> Everything you saw is in the repo: Bicep, scripts, KQL, the workbook and a findings report. It
> reuses what you already have (Foundry, APIM, the workspace and DNS) and only creates what's
> missing.

Be clear about what the demo hasn't proven. It ran in a demo tenant without Microsoft 365 Copilot
licences, so the Copilot experience was only partly tested (T2). The Standard v2 APIM private
endpoint paths were checked with a throwaway deployment, not end to end. Copilot Studio's own
telemetry (C1) is dropped; see the [Q&A](#questions-youll-get).

## Deep dives (optional)

### The APIM policy

**Show:** [apim/policies/foundry-agent.xml](../apim/policies/foundry-agent.xml).

Walk through it top to bottom:

1. `validate-azure-ad-token` checks the user's Entra token (tenant and audience) and returns 401
   if it's missing or invalid.
2. The user's `oid` is read from that validated token. Nothing else sets it.
3. Only allow-listed agents get through (404 otherwise), and streaming requests are refused with
   400, because streamed calls can only be estimated.
4. A trace records the validated `oid` for chargeback.
5. `llm-token-limit` uses the `oid` as the counter key, with `estimate-prompt-tokens="false"`, so
   it counts the tokens Foundry actually reports.
6. APIM calls the private Foundry agent with its own managed identity (in the default
   `gatewayAudience` mode).
7. On the way out, a second trace records the response ID, model and token usage, never the
   output text.

### Quota vs rate limit

The per-minute limit returns **429**; a per-period quota returns **403** with "Token quota is
exceeded". Copilot Studio reports the 403 as a connection authorization error, so the On Error
topic replaces it with *"You've used your token quota for this period..."*. The workbook counts
429s (`IsThrottled`) and quota 403s (`IsQuotaExceeded`) separately. See the README's
[Per-user enforcement](../README.md#per-user-enforcement) section.

### Reuse and teardown

**Show:** `./scripts/01-discover.ps1` (read-only) and its reuse table, then
`./scripts/99-teardown.ps1 -WhatIf`.

**Say:** discovery reuses what exists and creates only what's missing. Everything it adds to a
reused resource (an API, a peering, a DNS link) goes in a ledger, so teardown removes exactly that
and never touches the reused resource itself. See [reuse-and-ownership.md](reuse-and-ownership.md).

### The findings report

**Show:** `out/findings.md`. Every test (T1–T8) and check (V1–V10) has PASS, FAIL, PARTIAL,
BLOCKED or NOT RUN, with its evidence. It's the honest scorecard: show what's partial and why.

### Privacy

- No prompts, replies, headers or tokens in any log. APIM LLM message logging and Copilot
  Studio's **Log conversation details** are off.
- The user ID never goes in a metric dimension.
- The FinOps export has cost centers, not user IDs.

### The AI gateway behind the agent (C5)

APIM can also sit *behind* the agent, on its model calls, for per-project limits, load balancing
and content safety. It isn't built here (`enableModelGateway` is a flag only), and it can't see
the user. See [model-gateway.md](model-gateway.md).

### Building it with GitHub Copilot

Type `/build-demo status` in Copilot chat to show how the repo's agent skill runs the runbook one
step at a time and stops for approvals and manual steps.

## Questions you'll get

**Can a caller fake the user ID?** No. The gateway reads the `oid` only from the token it
validated. It ignores any header the caller sets.

**Do you log prompts or answers?** No. Only IDs, token counts, status codes and timings.

**Does it work in Microsoft 365 Copilot?** Yes: calls from Microsoft 365 Copilot Chat reached the
gateway with the user's validated ID. The demo tenant had no Microsoft 365 Copilot licences, so
the licensed experience is only partly tested (T2).

**Why isn't Copilot Studio's telemetry (C1) in the workbook?** Copilot Studio can't send to a
private, Entra-only Application Insights. Allowing it would mean public, key-based ingestion, an
exception the demo declined. Chargeback doesn't need it: the gateway already has the user, and
Foundry's traces have the tokens.

**What about conversation state?** Follow-ups pass Foundry's response ID, so Foundry keeps the
conversation. There are still two orchestrators (Copilot Studio and Foundry).

**Why classic orchestration in Copilot Studio?** With generative orchestration, plain questions
were sometimes answered from the model's general knowledge and never reached the gateway: no
limits and no chargeback for those answers. Classic orchestration plus the Conversational
boosting redirect sends every question through the connector.

**What does it cost?** No prices in the repo. The drivers are APIM, Copilot Studio capacity and
the premium connector, VNet peering traffic and Log Analytics ingestion. Reuse avoids a second
Foundry account, workspace and jump box.

**Can we use our existing APIM?** Yes. Discovery picks a path: an internal-mode APIM is already
private (path A); a v2 APIM with outbound VNet integration gets an inbound private endpoint and
public access turned off, after a check lists anything still calling it (path B).

## If something goes wrong live

| What happens | What to do |
|---|---|
| The agent answers, but no gateway row appears | Wait a few minutes for ingestion. If it never appears, the answer came from the model's general knowledge: check classic orchestration and the Conversational boosting redirect |
| The first question fails with an error | A 503 after a quiet period; ask again |
| "This app cannot be found" in Teams | The agent isn't shared: **Availability options > Show to my teammates and shared users** |
| The token limit never trips | Lower `TOKENS_PER_MINUTE_PER_USER` and `azd provision`, or ask for longer answers |
| User A is still blocked when you want to show them again | Wait for the one-minute window to reset |
| The **Method 2 vs 6B** tab is missing | The companion's `fn_Chargeback` wasn't found; skip it |

## After the demo

- Set `TOKENS_PER_MINUTE_PER_USER` back to the value you noted, and `azd provision`.
- Deallocate the jump box if you started it.
- Leave the environment in place, or follow the runbook's
  [teardown](demo-runbook.md#10-teardown-build-spec-14-anywhere-the-created-agent-step-inside-the-vnet)
  (this repo first, then the companion).
