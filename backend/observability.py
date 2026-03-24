"""
Observability - CloudWatch custom metrics + DynamoDB audit trail.
Every agent execution, tool call, and user action flows through here.
"""
import os
import boto3
from datetime import datetime

cloudwatch = boto3.client("cloudwatch")
dynamodb = boto3.resource("dynamodb")
audit_table = dynamodb.Table(os.environ.get("AUDIT_TABLE", "agent-studio-dev-audit"))


def emit_metric(name, value, tool=None):
    """Publish custom metric to CloudWatch for the dashboard."""
    dimensions = [{"Name": "Stage", "Value": os.environ.get("STAGE", "dev")}]
    if tool:
        dimensions.append({"Name": "Tool", "Value": tool})

    try:
        cloudwatch.put_metric_data(
            Namespace="AgentStudio",
            MetricData=[{
                "MetricName": name,
                "Value": value,
                "Unit": "Count" if name != "Latency" else "Seconds",
                "Dimensions": dimensions,
            }],
        )
    except Exception as e:
        print(f"[METRIC ERROR] {name}: {e}")


def write_audit_log(user_id, user_email, action, agent_id="", **kwargs):
    """Write structured audit log entry to DynamoDB."""
    now = datetime.utcnow()
    item = {
        "pk": f"user#{user_id}",
        "sk": f"{now.isoformat()}#{action}",
        "user_email": user_email,
        "action": action,
        "agent_id": agent_id,
        "timestamp": now.isoformat(),
        "ttl": int(now.timestamp()) + (90 * 86400),  # 90 day retention
    }
    item.update(kwargs)

    try:
        audit_table.put_item(Item=item)
    except Exception as e:
        print(f"[AUDIT ERROR] {action}: {e}")