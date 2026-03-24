"""
Agent Studio - Lambda Handler (Main API Router)

Every request from the frontend hits API Gateway, which triggers
this Lambda function. This file:
1. Figures out what the request is (create agent? run agent? list users?)
2. Extracts the authenticated user from the Cognito JWT token
3. Routes to the right handler
4. Returns a JSON response with CORS headers

Routes:
  GET    /api/agents          - List user's agents
  POST   /api/agents          - Create new agent
  DELETE /api/agents/{id}     - Delete an agent
  POST   /api/execute         - Run an agent (the main event)
  POST   /api/oauth/google    - Save Gmail OAuth tokens
  GET    /api/audit           - Get audit logs
  GET    /api/users           - List users (admin only)
  GET    /api/health          - Health check
"""
import json
import os
import uuid
import time
import traceback
import boto3
from datetime import datetime, timezone, timedelta
from decimal import Decimal

from agent_runtime import AgentRuntime
from mcp_gmail import GmailMCP
from mcp_web_research import WebResearchMCP
from mcp_powerpoint import PowerPointMCP
from observability import emit_metric, write_audit_log


# ============================================
# AWS CLIENTS
# ============================================
dynamodb = boto3.resource("dynamodb")
agents_table = dynamodb.Table(os.environ.get("AGENTS_TABLE", "hirenova-dev-agents"))
conversations_table = dynamodb.Table(os.environ.get("CONVERSATIONS_TABLE", "agent-studio-dev-conversations"))
tokens_table = dynamodb.Table(os.environ.get("USER_TOKENS_TABLE", "hirenova-dev-tokens"))
users_table = dynamodb.Table(os.environ.get("USERS_TABLE", "hirenova-dev-users"))
activity_table = dynamodb.Table(os.environ.get("ACTIVITY_TABLE", "hirenova-dev-activity"))
drafts_table = dynamodb.Table(os.environ.get("DRAFTS_TABLE", "hirenova-dev-drafts"))
contacts_table = dynamodb.Table(os.environ.get("CONTACTS_TABLE", "hirenova-dev-contacts"))
agent_memory_table = dynamodb.Table(os.environ.get("AGENT_MEMORY_TABLE", "hirenova-dev-agent-memory"))
secrets_client = boto3.client("secretsmanager")

# Cache secrets in memory (Lambda reuses containers)
_secrets_cache = {}


def _dec(obj):
    """Recursively convert DynamoDB Decimal types to int/float for JSON."""
    if isinstance(obj, Decimal):
        return int(obj) if obj % 1 == 0 else float(obj)
    if isinstance(obj, dict):
        return {k: _dec(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_dec(i) for i in obj]
    return obj


def get_secrets():
    """Load API keys from Secrets Manager (cached for performance)."""
    if not _secrets_cache:
        resp = secrets_client.get_secret_value(
            SecretId=os.environ.get("SECRETS_ARN", "agent-studio-dev-api-keys")
        )
        _secrets_cache.update(json.loads(resp["SecretString"]))
    return _secrets_cache


# ============================================
# HELPERS
# ============================================
def get_user_id(event):
    """Extract user ID from Cognito JWT claims in the request."""
    claims = (
        event.get("requestContext", {})
        .get("authorizer", {})
        .get("claims", {})
    )
    return claims.get("sub", "anonymous")


def get_user_email(event):
    """Extract user email from Cognito JWT claims."""
    claims = (
        event.get("requestContext", {})
        .get("authorizer", {})
        .get("claims", {})
    )
    return claims.get("email", "unknown")


def cors_response(status, body):
    """Wrap every response with CORS headers so the frontend can call us."""
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "Content-Type,Authorization",
            "Access-Control-Allow-Methods": "GET,POST,PUT,DELETE,OPTIONS",
        },
        "body": json.dumps(body, default=str),
    }


# ============================================
# MAIN HANDLER
# ============================================
def handler(event, context):
    """
    Lambda entry point. API Gateway sends every request here.

    The 'event' contains:
    - path: which endpoint was called (e.g. /api/agents)
    - httpMethod: GET, POST, DELETE, etc.
    - body: JSON payload for POST requests
    - requestContext.authorizer.claims: user info from Cognito JWT
    """
    path = event.get("path", "")
    method = event.get("httpMethod", "GET")

    # Handle CORS preflight requests (browsers send these automatically)
    if method == "OPTIONS":
        return cors_response(200, {"message": "ok"})

    try:
        user_id = get_user_id(event)
        user_email = get_user_email(event)
        body = json.loads(event.get("body") or "{}")

        # ──────────────────────────────────────────
        # HEALTH CHECK
        # ──────────────────────────────────────────
        if path == "/api/health":
            return cors_response(200, {
                "status": "healthy",
                "stage": os.environ.get("STAGE", "dev"),
                "timestamp": datetime.utcnow().isoformat(),
            })

        # ──────────────────────────────────────────
        # LIST AGENTS - GET /api/agents
        # ──────────────────────────────────────────
        elif path == "/api/agents" and method == "GET":
            result = agents_table.query(
                KeyConditionExpression=boto3.dynamodb.conditions.Key(
                    "user_id"
                ).eq(user_id)
            )
            return cors_response(200, {"agents": result["Items"]})

        # ──────────────────────────────────────────
        # CREATE AGENT - POST /api/agents
        # ──────────────────────────────────────────
        elif path == "/api/agents" and method == "POST":
            agent_id = f"agt_{uuid.uuid4().hex[:8]}"
            item = {
                "user_id": user_id,
                "agent_id": agent_id,
                "name": body["name"],
                "description": body.get("description", ""),
                "tools": body.get("tools", []),
                "system_prompt": body.get("system_prompt", ""),
                "model": body.get("model", "claude-sonnet-4-20250514"),
                "status": "active",
                "created_at": datetime.utcnow().isoformat(),
                "executions": 0,
            }
            agents_table.put_item(Item=item)

            write_audit_log(
                user_id, user_email, "agent.create", agent_id
            )
            return cors_response(201, item)

        # ──────────────────────────────────────────
        # DELETE AGENT - DELETE /api/agents/{id}
        # ──────────────────────────────────────────
        elif path.startswith("/api/agents/") and method == "DELETE":
            agent_id = path.split("/")[-1]
            agents_table.delete_item(
                Key={"user_id": user_id, "agent_id": agent_id}
            )

            write_audit_log(
                user_id, user_email, "agent.delete", agent_id
            )
            return cors_response(200, {"deleted": agent_id})

        # ──────────────────────────────────────────
        # EXECUTE AGENT - POST /api/execute
        # This is the main event - runs the agentic loop
        # ──────────────────────────────────────────
        elif path == "/api/execute" and method == "POST":
            agent_id = body["agent_id"]
            user_message = body["message"]
            conversation_id = body.get("conversation_id") or f"conv_{uuid.uuid4().hex[:8]}"

            # 1. Fetch agent configuration from DynamoDB
            agent_resp = agents_table.get_item(
                Key={"user_id": user_id, "agent_id": agent_id}
            )
            if "Item" not in agent_resp:
                return cors_response(404, {"error": "Agent not found"})
            agent = agent_resp["Item"]

            # 2. Load conversation history
            conv_result = conversations_table.query(
                KeyConditionExpression=(
                    boto3.dynamodb.conditions.Key("agent_id").eq(agent_id)
                    & boto3.dynamodb.conditions.Key(
                        "conversation_id"
                    ).eq(conversation_id)
                )
            )
            history = (
                conv_result["Items"][0]["messages"]
                if conv_result["Items"]
                else []
            )

            # 3. Initialize MCP tool servers based on agent config
            secrets = get_secrets()
            mcp_tools = {}

            if "gmail" in agent.get("tools", []):
                # Load user's Gmail OAuth tokens from DynamoDB
                token_resp = tokens_table.get_item(
                    Key={"user_id": user_id, "provider": "google"}
                )
                gmail_tokens = token_resp.get("Item", {}).get("tokens", {})

                mcp_tools["gmail"] = GmailMCP(
                    client_id=secrets["GOOGLE_CLIENT_ID"],
                    client_secret=secrets["GOOGLE_CLIENT_SECRET"],
                    tokens=gmail_tokens,
                )

            if "web_research" in agent.get("tools", []):
                mcp_tools["web_research"] = WebResearchMCP()

            if "powerpoint" in agent.get("tools", []):
                mcp_tools["powerpoint"] = PowerPointMCP()

            # 4. Run the agentic loop
            start_time = time.time()
            runtime = AgentRuntime(
                api_key=secrets["ANTHROPIC_API_KEY"],
                model=agent.get("model", "claude-sonnet-4-20250514"),
                system_prompt=agent.get("system_prompt", ""),
                mcp_tools=mcp_tools,
            )
            result = runtime.execute(user_message, history)
            latency = time.time() - start_time

            # 5. Save conversation history
            # 5. Return response FIRST, then try to save
            response_data = {
                "conversation_id": conversation_id,
                "response": result["response"],
                "tool_calls": result.get("tool_calls", []),
                "tokens_used": result.get("tokens_used", 0),
                "latency_ms": int(latency * 1000),
            }

            # 6. Try saving conversation (non-blocking)
            try:
                import json as _json
                clean_history = _json.loads(_json.dumps(
                    history + [
                        {"role": "user", "content": user_message},
                        {"role": "assistant", "content": result["response"]},
                    ],
                    default=str
                ))
                conversations_table.put_item(Item={
                    "agent_id": agent_id,
                    "conversation_id": conversation_id,
                    "messages": clean_history,
                    "updated_at": datetime.utcnow().isoformat(),
                })
            except Exception as e:
                print(f"[SAVE ERROR] {e}")

            # 7. Try updating execution count (non-blocking)
            try:
                agents_table.update_item(
                    Key={"user_id": user_id, "agent_id": agent_id},
                    UpdateExpression="SET executions = executions + :inc, last_run = :now",
                    ExpressionAttributeValues={
                        ":inc": 1,
                        ":now": datetime.utcnow().isoformat(),
                    },
                )
            except Exception as e:
                print(f"[UPDATE ERROR] {e}")

            # 8. Try metrics and audit (non-blocking)
            try:
                emit_metric("AgentExecution", 1)
                emit_metric("TokensUsed", result.get("tokens_used", 0))
                emit_metric("Latency", int(latency))
                for tc in result.get("tool_calls", []):
                    emit_metric("MCPToolCall", 1, tool=tc["tool"])
                write_audit_log(
                    user_id, user_email, "agent.execute", agent_id,
                    tools=",".join(tc["tool"] for tc in result.get("tool_calls", [])),
                    tokens=str(result.get("tokens_used", 0)),
                    latency=str(round(latency, 2)),
                )
            except Exception as e:
                print(f"[METRICS ERROR] {e}")

            # 9. Return response to frontend
            # 9. Return response to frontend
            print(f"[RESPONSE] length={len(result['response'])}, tokens={result.get('tokens_used', 0)}")
            print(f"[RESPONSE TEXT] {result['response'][:500]}")
            return cors_response(200, response_data)
        # ──────────────────────────────────────────
        # OAUTH - Save Google tokens after user connects Gmail
        # POST /api/oauth/google
        # ──────────────────────────────────────────
        elif path == "/api/oauth/google" and method == "POST":
            # Frontend handles the OAuth redirect flow and sends us
            # the authorization code. We exchange it for tokens.
            from google_auth_oauthlib.flow import Flow

            secrets = get_secrets()
            flow = Flow.from_client_config(
                {
                    "web": {
                        "client_id": secrets["GOOGLE_CLIENT_ID"],
                        "client_secret": secrets["GOOGLE_CLIENT_SECRET"],
                        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                        "token_uri": "https://oauth2.googleapis.com/token",
                    }
                },
                scopes=[
                    "https://www.googleapis.com/auth/gmail.readonly",
                    "https://www.googleapis.com/auth/gmail.compose",
                    "https://www.googleapis.com/auth/gmail.modify",
                ],
            )
            flow.redirect_uri = body["redirect_uri"]
            flow.fetch_token(code=body["code"])
            creds = flow.credentials

            # Save tokens encrypted in DynamoDB
            tokens_table.put_item(Item={
                "user_id": user_id,
                "provider": "google",
                "tokens": {
                    "token": creds.token,
                    "refresh_token": creds.refresh_token,
                    "token_uri": creds.token_uri,
                    "client_id": creds.client_id,
                    "client_secret": creds.client_secret,
                    "scopes": list(creds.scopes),
                },
                "updated_at": datetime.utcnow().isoformat(),
            })

            write_audit_log(
                user_id, user_email, "oauth.connect", "google"
            )
            return cors_response(200, {"connected": True})

        # ──────────────────────────────────────────
        # AUDIT LOGS - GET /api/audit
        # ──────────────────────────────────────────
        elif path == "/api/audit" and method == "GET":
            audit_table = dynamodb.Table(
                os.environ.get("AUDIT_TABLE", "agent-studio-dev-audit")
            )
            result = audit_table.query(
                KeyConditionExpression=boto3.dynamodb.conditions.Key(
                    "pk"
                ).eq(f"user#{user_id}"),
                ScanIndexForward=False,  # Newest first
                Limit=50,
            )
            return cors_response(200, {"logs": result["Items"]})

        # ──────────────────────────────────────────
        # LIST USERS - GET /api/users (admin only)
        # ──────────────────────────────────────────
        elif path == "/api/users" and method == "GET":
            cognito = boto3.client("cognito-idp")
            users = cognito.list_users(
                UserPoolId=os.environ.get("COGNITO_USER_POOL_ID", ""),
                Limit=20,
            )
            return cors_response(200, {
                "users": [
                    {
                        "email": next(
                            (
                                a["Value"]
                                for a in u["Attributes"]
                                if a["Name"] == "email"
                            ),
                            "",
                        ),
                        "status": u["UserStatus"],
                        "created": u["UserCreateDate"],
                        "enabled": u["Enabled"],
                    }
                    for u in users["Users"]
                ]
            })

        # ──────────────────────────────────────────
        # RUN AGENT - POST /agents/{agent_id}/run
        # Manually trigger a HireNova agent Lambda.
        # user_id is taken from the Cognito JWT sub claim (UUID), never from
        # the request body, so it always matches what's stored in DynamoDB.
        # ──────────────────────────────────────────
        elif (
            path.startswith("/agents/")
            and path.endswith("/run")
            and method == "POST"
        ):
            # path is /agents/{agent_id}/run
            parts = path.split("/")  # ['', 'agents', '{agent_id}', 'run']
            agent_id = parts[2] if len(parts) == 4 else None
            if not agent_id:
                return cors_response(400, {"error": "agent_id required"})

            # Look up the agent to get its agent_type, then map to Lambda function name.
            # agent_id in DynamoDB is like "inbox-manager-abc12345"; function names
            # are like "hirenova-dev-inbox-manager" — we can't simply concat.
            agent_resp = agents_table.query(
                KeyConditionExpression=(
                    boto3.dynamodb.conditions.Key("PK").eq(f"USER#{user_id}")
                    & boto3.dynamodb.conditions.Key("SK").begins_with(f"AGENT#{agent_id}")
                )
            )
            agent_items = agent_resp.get("Items", [])
            if not agent_items:
                return cors_response(404, {"error": f"Agent not found: {agent_id}"})

            agent_type = agent_items[0].get("agent_type", "")

            # agent_type → Lambda function suffix mapping
            _AGENT_FUNCTION_MAP = {
                "inbox_manager":   "inbox-manager",
                "lead_researcher": "lead-researcher",
                "follow_up":       "follow-up",
                "meeting_prep":    "meeting-prep",
                "weekly_digest":   "weekly-digest",
                "invoice_watcher": "invoice-watcher",
            }
            func_suffix = _AGENT_FUNCTION_MAP.get(agent_type)
            if not func_suffix:
                return cors_response(400, {"error": f"Unknown agent type: {agent_type}"})

            project = os.environ.get("PROJECT_NAME", "hirenova")
            stage = os.environ.get("STAGE", "dev")
            function_name = f"{project}-{stage}-{func_suffix}"

            invoke_payload = json.dumps({
                "user_id": user_id,   # Cognito sub UUID — correct identity
                "agent_id": agent_id,
            })

            # Long-running agents (lead_researcher, meeting_prep) exceed API
            # Gateway's 29-second hard limit. All agents are invoked async so
            # the dashboard gets an instant 202 and polls the activity feed for
            # results.
            _ASYNC_AGENTS = {
                "lead-researcher", "meeting-prep", "weekly-digest",
                "follow-up", "invoice-watcher", "inbox-manager",
            }

            # For invoice_watcher invoked from dashboard: default to
            # overdue_scan mode since no email_id is available.
            if func_suffix == "invoice-watcher":
                body_extra = json.loads(invoke_payload)
                if not body_extra.get("email_id"):
                    body_extra["mode"] = "overdue_scan"
                    invoke_payload = json.dumps(body_extra)

            try:
                lambda_client = boto3.client("lambda")

                if func_suffix in _ASYNC_AGENTS:
                    # Fire-and-forget: Lambda runs in background, activity
                    # feed will reflect the result when complete.
                    lambda_client.invoke(
                        FunctionName=function_name,
                        InvocationType="Event",
                        Payload=invoke_payload,
                    )
                    print(f"[RUN] async agent={function_name} triggered")
                    return cors_response(202, {
                        "message": "Agent triggered — check the activity feed for results.",
                        "agent_id": agent_id,
                        "function": function_name,
                    })

                # Synchronous path kept for fast agents only (fallback)
                response = lambda_client.invoke(
                    FunctionName=function_name,
                    InvocationType="RequestResponse",
                    Payload=invoke_payload,
                )
                raw_payload = response["Payload"].read()
                agent_result = json.loads(raw_payload) if raw_payload else {}

                if response.get("FunctionError"):
                    return cors_response(500, {
                        "error": f"Agent error: {response['FunctionError']}",
                        "detail": agent_result,
                    })

                body = agent_result.get("body", agent_result)
                print(f"[RUN] sync agent={function_name} result={json.dumps(body, default=str)[:400]}")
                return cors_response(200, body)
            except Exception as exc:
                return cors_response(500, {"error": str(exc)})

        # ──────────────────────────────────────────
        # GET /dashboard/summary
        # Returns user profile (incl. onboarding_completed) + quick stats
        # ──────────────────────────────────────────
        elif path == "/dashboard/summary" and method == "GET":
            profile_resp = users_table.get_item(
                Key={"PK": f"USER#{user_id}", "SK": "PROFILE"}
            )
            profile = profile_resp.get("Item", {})
            onboarding_completed = bool(profile.get("onboarding_completed", False))

            # Count pending drafts
            drafts_resp = drafts_table.query(
                KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq(f"USER#{user_id}"),
                FilterExpression=boto3.dynamodb.conditions.Attr("status").eq("pending"),
            )
            pending_count = drafts_resp.get("Count", 0)

            # Quick stats from activity (last 200 items)
            act_resp = activity_table.query(
                KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq(f"USER#{user_id}"),
                ScanIndexForward=False,
                Limit=200,
            )
            emails_handled = 0
            leads_found = 0
            for item in act_resp.get("Items", []):
                if item.get("action_type") == "email_classified":
                    details = item.get("details", {})
                    emails_handled += int(details.get("total", 0))
                elif item.get("action_type") == "lead_researched":
                    leads_found += 1
            hours_saved = round((emails_handled * 2 + leads_found * 15) / 60, 1)

            return cors_response(200, {
                "onboarding_completed": onboarding_completed,
                "pending_drafts_count": pending_count,
                "stats": {
                    "hours_saved": hours_saved,
                    "emails_handled": emails_handled,
                    "leads_found": leads_found,
                },
            })

        # ──────────────────────────────────────────
        # GET /agents — list user's HireNova agents
        # ──────────────────────────────────────────
        elif path == "/agents" and method == "GET":
            result = agents_table.query(
                KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq(f"USER#{user_id}")
            )
            items = result.get("Items", [])
            print(f"[AGENTS] user_id={user_id} count={len(items)}")
            return cors_response(200, {"agents": _dec(items)})

        # ──────────────────────────────────────────
        # PUT /agents/{agent_id} — update agent (status, config, etc.)
        # ──────────────────────────────────────────
        elif (
            path.startswith("/agents/")
            and len(path.split("/")) == 3
            and method == "PUT"
        ):
            agent_id = path.split("/")[2]
            new_status = body.get("status")
            if not new_status:
                return cors_response(400, {"error": "status is required"})

            # Find the agent SK
            result = agents_table.query(
                KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq(f"USER#{user_id}")
                & boto3.dynamodb.conditions.Key("SK").begins_with(f"AGENT#{agent_id}")
            )
            items = result.get("Items", [])
            if not items:
                return cors_response(404, {"error": "Agent not found"})

            sk = items[0]["SK"]
            agents_table.update_item(
                Key={"PK": f"USER#{user_id}", "SK": sk},
                UpdateExpression="SET #s = :s",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":s": new_status},
            )
            return cors_response(200, {"agent_id": agent_id, "status": new_status})

        # ──────────────────────────────────────────
        # GET /activity/stats — compute stats from activity log
        # (must be before /activity to avoid prefix match)
        # ──────────────────────────────────────────
        elif path == "/activity/stats" and method == "GET":
            act_resp = activity_table.query(
                KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq(f"USER#{user_id}"),
                ScanIndexForward=False,
                Limit=500,
            )
            emails_handled = 0
            leads_found = 0
            for item in act_resp.get("Items", []):
                if item.get("action_type") == "email_classified":
                    details = item.get("details", {})
                    emails_handled += int(details.get("total", 0))
                elif item.get("action_type") == "lead_researched":
                    leads_found += 1
            hours_saved = round((emails_handled * 2 + leads_found * 15) / 60, 1)
            return cors_response(200, {
                "hours_saved": hours_saved,
                "emails_handled": emails_handled,
                "leads_found": leads_found,
            })

        # ──────────────────────────────────────────
        # GET /activity — paginated activity feed
        # ──────────────────────────────────────────
        elif path == "/activity" and method == "GET":
            qs = event.get("queryStringParameters") or {}
            limit = min(int(qs.get("limit", 20)), 100)
            result = activity_table.query(
                KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq(f"USER#{user_id}"),
                ScanIndexForward=False,
                Limit=limit,
            )
            items = result.get("Items", [])
            print(f"[ACTIVITY] user_id={user_id} count={len(items)}")
            return cors_response(200, {"activities": _dec(items)})

        # ──────────────────────────────────────────
        # GET /drafts — list drafts, optionally filtered by status
        # ──────────────────────────────────────────
        elif path == "/drafts" and method == "GET":
            qs = event.get("queryStringParameters") or {}
            status_filter = qs.get("status")
            if status_filter:
                result = drafts_table.query(
                    KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq(f"USER#{user_id}"),
                    FilterExpression=boto3.dynamodb.conditions.Attr("status").eq(status_filter),
                )
            else:
                result = drafts_table.query(
                    KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq(f"USER#{user_id}"),
                )
            # Ensure every draft has a URL-safe draft_id.
            # Old items have no draft_id attribute; their SK is
            # DRAFT#{timestamp}#{uuid} which contains '#' and breaks URLs.
            # Extract the UUID portion from the SK and persist it so future
            # GETs return the stable id without a write.
            drafts = _dec(result.get("Items", []))
            for d in drafts:
                if not d.get("draft_id"):
                    sk_parts = d.get("SK", "").split("#")
                    uuid_part = sk_parts[-1] if sk_parts else uuid.uuid4().hex[:12]
                    new_id = f"drft_{uuid_part}"
                    d["draft_id"] = new_id
                    try:
                        drafts_table.update_item(
                            Key={"PK": d["PK"], "SK": d["SK"]},
                            UpdateExpression="SET draft_id = :id",
                            ExpressionAttributeValues={":id": new_id},
                        )
                    except Exception as _e:
                        print(f"[WARN] Could not persist draft_id for SK={d.get('SK')}: {_e}")
            return cors_response(200, {"drafts": drafts})

        # ──────────────────────────────────────────
        # POST /drafts/{draft_id}/approve|reject|edit
        # ──────────────────────────────────────────
        elif (
            path.startswith("/drafts/")
            and method == "POST"
            and path.split("/")[-1] in ("approve", "reject", "edit")
        ):
            parts = path.split("/")  # ['', 'drafts', '{draft_id}', 'action']
            draft_id = parts[2]
            action = parts[3]

            # Find the draft: first try draft_id attribute (new drafts),
            # then fall back to treating draft_id as the SK directly (old drafts).
            result = drafts_table.query(
                KeyConditionExpression=boto3.dynamodb.conditions.Key("PK").eq(f"USER#{user_id}"),
                FilterExpression=boto3.dynamodb.conditions.Attr("draft_id").eq(draft_id),
            )
            items = result.get("Items", [])
            if not items:
                # Old drafts have no draft_id attribute — draft_id IS the SK
                direct = drafts_table.get_item(
                    Key={"PK": f"USER#{user_id}", "SK": draft_id}
                )
                if "Item" not in direct:
                    return cors_response(404, {"error": "Draft not found"})
                items = [direct["Item"]]

            sk = items[0]["SK"]
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

            if action == "approve":
                draft_item = items[0]
                recipient = draft_item.get("recipient", "")
                subject = draft_item.get("subject", "")
                draft_body_text = draft_item.get("body", "")
                agent_id_for_draft = draft_item.get("agent_id", "")

                # 1. Mark as approved in DynamoDB first
                drafts_table.update_item(
                    Key={"PK": f"USER#{user_id}", "SK": sk},
                    UpdateExpression="SET #s = :s, approved_at = :now",
                    ExpressionAttributeNames={"#s": "status"},
                    ExpressionAttributeValues={":s": "approved", ":now": now},
                )

                # 2. Try to send via Gmail (non-blocking — don't fail approval if send fails)
                email_sent = False
                send_error = None
                try:
                    token_resp = tokens_table.get_item(
                        Key={"user_id": user_id, "provider": "google"}
                    )
                    gmail_tokens = token_resp.get("Item", {}).get("tokens", {})
                    if gmail_tokens and gmail_tokens.get("token"):
                        secrets = get_secrets()
                        gmail = GmailMCP(
                            client_id=secrets["GOOGLE_CLIENT_ID"],
                            client_secret=secrets["GOOGLE_CLIENT_SECRET"],
                            tokens=gmail_tokens,
                        )
                        if gmail.service:
                            gmail._send_email({
                                "to": recipient,
                                "subject": subject,
                                "body": draft_body_text,
                            })
                            email_sent = True
                except Exception as exc:
                    send_error = str(exc)
                    print(f"[APPROVE] Gmail send failed for draft {draft_id}: {exc}")

                # 3. Log activity
                try:
                    act_sk = f"ACTIVITY#{now}#{uuid.uuid4().hex[:12]}"
                    activity_table.put_item(Item={
                        "PK": f"USER#{user_id}",
                        "SK": act_sk,
                        "agent_id": agent_id_for_draft,
                        "agent_type": draft_item.get("agent_type", ""),
                        "action_type": "email_sent" if email_sent else "draft_approved",
                        "summary": f"Email sent to {recipient}" if email_sent else f"Draft approved for {recipient} (email not sent — Gmail not connected)",
                        "details": {
                            "draft_id": draft_id,
                            "recipient": recipient,
                            "subject": subject,
                            "email_sent": email_sent,
                        },
                        "status": "completed",
                        "user_status": f"USER#{user_id}#STATUS#completed",
                        "created_at": now,
                    })
                except Exception as exc:
                    print(f"[APPROVE] Activity log failed: {exc}")

                response_payload = {"draft_id": draft_id, "status": "approved", "email_sent": email_sent}
                if send_error and not email_sent:
                    response_payload["send_error"] = send_error
                return cors_response(200, response_payload)

            elif action == "reject":
                drafts_table.update_item(
                    Key={"PK": f"USER#{user_id}", "SK": sk},
                    UpdateExpression="SET #s = :s",
                    ExpressionAttributeNames={"#s": "status"},
                    ExpressionAttributeValues={":s": "rejected"},
                )
                return cors_response(200, {"draft_id": draft_id, "status": "rejected"})

            elif action == "edit":
                new_body = body.get("body", "")
                drafts_table.update_item(
                    Key={"PK": f"USER#{user_id}", "SK": sk},
                    UpdateExpression="SET #b = :b, #s = :s",
                    ExpressionAttributeNames={"#b": "body", "#s": "status"},
                    ExpressionAttributeValues={":b": new_body, ":s": "edited"},
                )
                return cors_response(200, {"draft_id": draft_id, "status": "edited"})

        # ──────────────────────────────────────────
        # POST /reset — clear all agent data and recreate 6 default agents
        # User profile in hirenova-users is preserved.
        # ──────────────────────────────────────────
        elif path == "/reset" and method == "POST":
            pk = f"USER#{user_id}"

            def _delete_all_for_user(table):
                """Query and delete every item with PK = USER#{user_id}."""
                deleted = 0
                last_key = None
                while True:
                    kwargs = {
                        "KeyConditionExpression": boto3.dynamodb.conditions.Key("PK").eq(pk),
                        "ProjectionExpression": "PK, SK",
                    }
                    if last_key:
                        kwargs["ExclusiveStartKey"] = last_key
                    resp = table.query(**kwargs)
                    for item in resp.get("Items", []):
                        table.delete_item(Key={"PK": item["PK"], "SK": item["SK"]})
                        deleted += 1
                    last_key = resp.get("LastEvaluatedKey")
                    if not last_key:
                        break
                return deleted

            _delete_all_for_user(agents_table)
            _delete_all_for_user(activity_table)
            _delete_all_for_user(drafts_table)
            _delete_all_for_user(contacts_table)
            _delete_all_for_user(agent_memory_table)

            # Recreate 6 default agents
            now_str = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
            _DEFAULT_AGENTS = [
                {
                    "agent_type": "inbox_manager",
                    "display_name": "Inbox Manager",
                    "schedule": "rate(5 minutes)",
                    "config": {
                        "categories_to_draft": ["lead", "support"],
                        "ignore_categories": ["newsletter", "spam"],
                        "max_emails_per_run": 5,
                    },
                },
                {
                    "agent_type": "lead_researcher",
                    "display_name": "Lead Scout",
                    "schedule": "event_driven",
                    "config": {"max_research_iterations": 6},
                },
                {
                    "agent_type": "follow_up",
                    "display_name": "Follow-Up Agent",
                    "schedule": "event_driven",
                    "config": {
                        "first_follow_up_days": 3,
                        "second_follow_up_days": 7,
                        "max_follow_ups": 3,
                        "tone": "friendly",
                        "fresh_contacts_only_days": 7,
                    },
                },
                {
                    "agent_type": "meeting_prep",
                    "display_name": "Meeting Prep",
                    "schedule": "event_driven",
                    "config": {"brief_window_minutes": 60, "lookahead_hours": 24},
                },
                {
                    "agent_type": "weekly_digest",
                    "display_name": "Weekly Digest",
                    "schedule": "event_driven",
                    "config": {"lookback_days": 7},
                },
                {
                    "agent_type": "invoice_watcher",
                    "display_name": "Invoice Watcher",
                    "schedule": "event_driven",
                    "config": {"overdue_threshold_days": 30},
                },
            ]

            created_agents = []
            for defn in _DEFAULT_AGENTS:
                agent_id = f"{defn['agent_type'].replace('_', '-')}-{uuid.uuid4().hex[:8]}"
                item = {
                    "PK": pk,
                    "SK": f"AGENT#{agent_id}",
                    "agent_id": agent_id,
                    "agent_type": defn["agent_type"],
                    "display_name": defn["display_name"],
                    "status": "active",
                    "autonomy_mode": "draft",
                    "schedule": defn["schedule"],
                    "config": defn["config"],
                    "total_runs": 0,
                    "created_at": now_str,
                }
                agents_table.put_item(Item=item)
                created_agents.append({
                    "agent_id": agent_id,
                    "agent_type": defn["agent_type"],
                    "display_name": defn["display_name"],
                })

            return cors_response(200, {
                "message": "Reset complete. All agent data cleared and 6 default agents recreated.",
                "agents_created": created_agents,
            })

        # ──────────────────────────────────────────
        # 404 - Unknown route
        # ──────────────────────────────────────────
        else:
            return cors_response(404, {
                "error": f"Not found: {method} {path}"
            })

    except Exception as e:
        traceback.print_exc()
        return cors_response(500, {"error": str(e)})
