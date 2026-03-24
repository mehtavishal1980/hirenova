"""
Agent Runtime - The core agentic loop.

This is where the magic happens:
1. User sends a message
2. We send it to Claude along with available tool definitions
3. Claude decides whether to use tools or respond directly
4. If Claude wants to use a tool, we execute it and feed the result back
5. Repeat until Claude gives a final text response

This pattern is called "tool use" or "function calling" - Claude acts as
the reasoning engine and decides WHEN and HOW to use each tool.
"""
import json
import anthropic


class AgentRuntime:
    """Orchestrates Claude with MCP tool servers."""

    def __init__(self, api_key, model, system_prompt, mcp_tools):
        """
        Args:
            api_key: Anthropic API key from Secrets Manager
            model: e.g. "claude-sonnet-4-20250514"
            system_prompt: The agent's personality and instructions
            mcp_tools: Dict of MCP servers, e.g.
                       {"gmail": GmailMCP(), "web_research": WebResearchMCP()}
        """
        self.client = anthropic.Anthropic(api_key=api_key)
        self.model = model
        self.system_prompt = system_prompt
        self.mcp_tools = mcp_tools

    def _build_tools(self):
        """
        Collect tool definitions from all connected MCP servers.

        Each MCP server returns a list of tool definitions in Claude's
        format. We combine them all into one list so Claude knows
        everything it can do.

        Example output: [
            {"name": "search_emails", "description": "...", "input_schema": {...}},
            {"name": "search_web", "description": "...", "input_schema": {...}},
            ... etc
        ]
        """
        tools = []
        for mcp_name, mcp in self.mcp_tools.items():
            for tool_def in mcp.get_tool_definitions():
                tools.append(tool_def)
        return tools

    def _execute_tool(self, tool_name, tool_input):
        """
        Route a tool call to the correct MCP server.

        When Claude says "I want to use search_emails with these params",
        this method figures out that search_emails belongs to the Gmail
        MCP server and calls it there.
        """
        # Which tools belong to which MCP server
        gmail_tools = {
            "search_emails", "read_email", "send_email", "create_draft"
        }
        web_tools = {
            "search_web", "fetch_page", "search_arxiv", "extract_content"
        }
        flights_tools = {
            "flights_search_offers", "flights_confirm_price",
            "flights_search_airports", "flights_nearest_airports"
        }
        powerpoint_tools = {
            "create_presentation", "add_slide",
            "add_image_slide", "save_presentation"
        }

        if tool_name in gmail_tools and "gmail" in self.mcp_tools:
            return self.mcp_tools["gmail"].execute(tool_name, tool_input)
        elif tool_name in web_tools and "web_research" in self.mcp_tools:
            return self.mcp_tools["web_research"].execute(tool_name, tool_input)
        elif tool_name in flights_tools and "flights" in self.mcp_tools:
            return self.mcp_tools["flights"].execute(tool_name, tool_input)
        elif tool_name in powerpoint_tools and "powerpoint" in self.mcp_tools:
            return self.mcp_tools["powerpoint"].execute(tool_name, tool_input)
        else:
            return {"error": f"Unknown tool: {tool_name}"}
            
    def execute(self, user_message, history=None, max_iterations=50):
        """
        Run the full agentic loop.

        This is the core method. Here's what happens step by step:

        Iteration 1:
            Send: "Check my inbox for J&J emails" + tool definitions
            Claude responds: "I'll search your inbox" + tool_use(search_emails)
            We execute search_emails, get results

        Iteration 2:
            Send: search results back to Claude
            Claude responds: "Found 2 emails, let me read the first one" + tool_use(read_email)
            We execute read_email, get email content

        Iteration 3:
            Send: email content back to Claude
            Claude responds: "Here's what Sarah Chen from J&J said: ..."
            No more tool calls = we're done, return this to the user

        Args:
            user_message: What the user typed
            history: Previous messages in this conversation
            max_iterations: Safety limit to prevent infinite loops

        Returns:
            {
                "response": "Claude's final text answer",
                "tool_calls": [{tool, input, output}, ...],
                "tokens_used": total token count
            }
        """
        messages = []

        # Add conversation history (keep last 20 messages for context)
        if history:
            for msg in history[-20:]:
                messages.append({
                    "role": msg["role"],
                    "content": msg["content"],
                })

        # Add the new user message
        messages.append({"role": "user", "content": user_message})

        # Get all available tools from connected MCP servers
        tools = self._build_tools()
        tool_calls_log = []
        total_tokens = 0

        # === THE AGENTIC LOOP ===
        for iteration in range(max_iterations):

            # Call Claude
            # Call Claude
            system_with_instructions = self.system_prompt + (
                "\n\nCRITICAL EFFICIENCY RULES: "
                "1. Use at most 2 search queries total. "
                "2. Read at most 1 page with fetch_page. "
                "3. After your first search returns results, immediately "
                "synthesize what you have into a response. "
                "4. Do NOT search again if you already have useful snippets. "
                "5. Prefer using search result snippets over fetching full pages. "
                "You MUST respond within 3 tool calls total."
            )
            response = self.client.messages.create(
                model=self.model,
                max_tokens=4096,
                system=system_with_instructions,
                tools=tools if tools else None,
                messages=messages,
            )

            # Track token usage for billing/observability
            total_tokens += (
                response.usage.input_tokens + response.usage.output_tokens
            )

            # Check what Claude returned
            tool_use_blocks = [
                b for b in response.content if b.type == "tool_use"
            ]
            text_blocks = [
                b for b in response.content if b.type == "text"
            ]

            # If NO tool calls, Claude is done - return the text response
            if not tool_use_blocks:
                final_text = "\n".join(b.text for b in text_blocks)
                return {
                    "response": final_text,
                    "tool_calls": tool_calls_log,
                    "tokens_used": total_tokens,
                }

            # Claude wants to use tools - build the assistant message
            # and execute each tool
            assistant_content = []
            tool_results = []

            for block in response.content:
                if block.type == "text":
                    assistant_content.append({
                        "type": "text",
                        "text": block.text,
                    })
                elif block.type == "tool_use":
                    # Add Claude's tool request to the conversation
                    assistant_content.append({
                        "type": "tool_use",
                        "id": block.id,
                        "name": block.name,
                        "input": block.input,
                    })

                    # Actually execute the tool against the MCP server
                    result = self._execute_tool(block.name, block.input)
                    print(f"[TOOL] {block.name} -> {str(result)[:300]}")

                    # Convert result to string for Claude
                    if isinstance(result, dict):
                        result_str = json.dumps(result, default=str)
                    else:
                        result_str = str(result)

                    # Log for observability
                    tool_calls_log.append({
                        "tool": block.name,
                        "input": block.input,
                        "output": result_str[:500],  # Truncate for logging
                        "iteration": iteration,
                    })

                    # Build the tool result to send back to Claude
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": result_str,
                    })

            # Add assistant response + tool results to conversation
            # This is how Claude "sees" the tool output
            messages.append({
                "role": "assistant",
                "content": assistant_content,
            })
            messages.append({
                "role": "user",
                "content": tool_results,
            })

            # Loop continues - Claude will process the tool results
            # and either call more tools or give a final response

        # Safety: if we hit max iterations, return what we have
        return {
            "response": (
                "I completed several steps but reached the processing limit. "
                "Here's what I found so far based on the tools I used."
            ),
            "tool_calls": tool_calls_log,
            "tokens_used": total_tokens,
        }
