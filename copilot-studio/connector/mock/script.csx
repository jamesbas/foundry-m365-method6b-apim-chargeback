// Mock gateway for the Foundry Gateway 6B Mock connector: custom code that answers the
// InvokeAgent operation itself, with the same contract as the private APIM gateway
// (apim/policies/foundry-agent.xml), and never calls a backend. Lets you build and test the
// Copilot Studio agent and topic without Azure, a VNet link or an Entra app.
// Test only. scripts/30-build-connector.ps1 -Mock deploys it; the real connector has no code.
//
// Behavior:
// - 200: { id, status, output_text, usage } like the gateway's reduced Foundry response. The reply
//   says whether previous_response_id arrived, so multi-turn wiring can be checked. It never
//   echoes the user's message.
// - 429 with Retry-After: 45 when the message contains #throttle (the gateway's llm-token-limit
//   result when a user is over the limit).
// - 400 when the body asks for stream: true (the gateway rejects streaming).
// Learn: "Use custom code in a custom connector" (Script : ScriptBase, Context.Request,
// CreateJsonContent, supported namespaces only).

public class Script : ScriptBase
{
    private const string ThrottleTrigger = "#throttle";

    public override async Task<HttpResponseMessage> ExecuteAsync()
    {
        var text = this.Context.Request.Content == null
            ? string.Empty
            : await this.Context.Request.Content.ReadAsStringAsync().ConfigureAwait(false);
        JObject body;
        try
        {
            body = string.IsNullOrWhiteSpace(text) ? new JObject() : JObject.Parse(text);
        }
        catch (JsonReaderException)
        {
            return Json(HttpStatusCode.BadRequest, Error("invalid_request", "Send a JSON body."));
        }

        var input = (string)body["input"] ?? string.Empty;
        var previous = (string)body["previous_response_id"] ?? string.Empty;

        if (body["stream"] != null && body["stream"].Type == JTokenType.Boolean && (bool)body["stream"])
        {
            return Json(HttpStatusCode.BadRequest, Error("invalid_request", "Send a JSON body without stream: true. The gateway doesn't support streaming."));
        }

        if (input.IndexOf(ThrottleTrigger, StringComparison.OrdinalIgnoreCase) >= 0)
        {
            // Learn (llm-token-limit) documents the 429 and the Retry-After header, not the body.
            // Copilot Studio puts the body after "Inner Error:" in System.Error.Message, and the On
            // Error branch (topics/on-error.yaml) matches only the status, so the body text is free.
            var throttled = Json((HttpStatusCode)429, new JObject
            {
                ["statusCode"] = 429,
                ["message"] = "Token limit is exceeded. Try again in 45 seconds. (mock)",
            });
            throttled.Headers.TryAddWithoutValidation("Retry-After", "45");
            return throttled;
        }

        var inputTokens = Math.Max(1, input.Length / 4);
        var reply = string.IsNullOrEmpty(previous)
            ? "Mock reply from the Method 6B gateway stand-in. First turn: no previous response id."
            : "Mock reply from the Method 6B gateway stand-in. Follow-up turn: previous response id " + previous + " received.";
        var outputTokens = Math.Max(1, reply.Length / 4);

        return Json(HttpStatusCode.OK, new JObject
        {
            ["id"] = "resp_mock_" + Guid.NewGuid().ToString("N"),
            ["status"] = "completed",
            ["output_text"] = reply,
            ["usage"] = new JObject
            {
                ["input_tokens"] = inputTokens,
                ["output_tokens"] = outputTokens,
                ["total_tokens"] = inputTokens + outputTokens,
            },
        });
    }

    private static JObject Error(string code, string message)
    {
        return new JObject { ["error"] = new JObject { ["code"] = code, ["message"] = message } };
    }

    private static HttpResponseMessage Json(HttpStatusCode status, JObject content)
    {
        return new HttpResponseMessage(status) { Content = CreateJsonContent(content.ToString()) };
    }
}
