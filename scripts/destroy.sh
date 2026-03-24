#!/usr/bin/env bash
# HireNova infrastructure teardown script
# Usage:
#   ./scripts/destroy.sh            — full teardown with confirmation prompt
#   ./scripts/destroy.sh --dry-run  — list everything that would be deleted, no changes made
set -euo pipefail

# ── Configuration ──────────────────────────────────────────────────────────────
STACK_NAME="hirenova-dev"
REGION="us-east-1"
ACCOUNT_ID="571721032840"

FRONTEND_BUCKET="hirenova-dev-frontend-${ACCOUNT_ID}"

DYNAMODB_TABLES=(
  "hirenova-dev-users"
  "hirenova-dev-agents"
  "hirenova-dev-activity"
  "hirenova-dev-drafts"
  "hirenova-dev-contacts"
  "hirenova-dev-agent-memory"
)

# Known Lambda function names (aligned with deploy.sh FUNC_MAP)
LAMBDA_FUNCTIONS=(
  "hirenova-dev-auth"
  "hirenova-dev-inbox-manager"
  "hirenova-dev-lead-researcher"
  "hirenova-dev-follow-up"
  "hirenova-dev-meeting-prep"
  "hirenova-dev-weekly-digest"
  "hirenova-dev-billing"
  "hirenova-dev-onboarding"
  "hirenova-dev-invoice-watcher"
  "hirenova-dev-dashboard"
  "hirenova-dev-agents"
  "hirenova-dev-drafts"
  "hirenova-dev-contacts"
)

COGNITO_USER_POOL_ID="us-east-1_7L8EBxk9g"

# EventBridge schedule group (SAM deploys schedules into this group)
SCHEDULE_GROUP="hirenova-dev"

# ── Parse flags ────────────────────────────────────────────────────────────────
DRY_RUN=false
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=true ;;
    *) echo "Unknown flag: $arg"; echo "Usage: $0 [--dry-run]"; exit 1 ;;
  esac
done

# ── Colour helpers ─────────────────────────────────────────────────────────────
RED='\033[0;31m'
YELLOW='\033[1;33m'
GREEN='\033[0;32m'
CYAN='\033[0;36m'
BOLD='\033[1m'
RESET='\033[0m'

log()     { echo -e "${CYAN}▶${RESET} $*"; }
ok()      { echo -e "${GREEN}✓${RESET} $*"; }
warn()    { echo -e "${YELLOW}⚠${RESET}  $*"; }
dryrun()  { echo -e "${YELLOW}[DRY-RUN]${RESET} Would delete: $*"; }
header()  { echo -e "\n${BOLD}$*${RESET}"; }

# ── aws wrapper: no-ops in dry-run mode ───────────────────────────────────────
aws_exec() {
  if $DRY_RUN; then
    echo -e "${YELLOW}[DRY-RUN]${RESET} aws $*"
  else
    aws "$@"
  fi
}

# ── Confirmation prompt ────────────────────────────────────────────────────────
if ! $DRY_RUN; then
  echo -e "\n${RED}${BOLD}╔══════════════════════════════════════════════════════════════╗${RESET}"
  echo -e "${RED}${BOLD}║  WARNING: This will permanently destroy all HireNova          ║${RESET}"
  echo -e "${RED}${BOLD}║  infrastructure and data. This action is IRREVERSIBLE.         ║${RESET}"
  echo -e "${RED}${BOLD}╚══════════════════════════════════════════════════════════════╝${RESET}\n"
  read -rp "Type DESTROY to confirm: " CONFIRM
  if [[ "$CONFIRM" != "DESTROY" ]]; then
    echo "Aborted — nothing was deleted."
    exit 0
  fi
  echo ""
fi

if $DRY_RUN; then
  echo -e "\n${YELLOW}${BOLD}════ DRY-RUN MODE — no resources will be deleted ════${RESET}\n"
fi

# ── Helper: check if a resource exists ────────────────────────────────────────
table_exists() {
  aws dynamodb describe-table --table-name "$1" --region "$REGION" \
    --query "Table.TableName" --output text 2>/dev/null | grep -q "$1"
}

lambda_exists() {
  aws lambda get-function --function-name "$1" --region "$REGION" \
    --query "Configuration.FunctionName" --output text 2>/dev/null | grep -q "$1"
}

log_group_exists() {
  aws logs describe-log-groups --log-group-name-prefix "$1" --region "$REGION" \
    --query "logGroups[?logGroupName=='$1'].logGroupName" --output text 2>/dev/null | grep -q "$1"
}

secret_exists() {
  aws secretsmanager describe-secret --secret-id "$1" --region "$REGION" \
    --query "Name" --output text 2>/dev/null | grep -q "."
}

bucket_exists() {
  aws s3api head-bucket --bucket "$1" --region "$REGION" 2>/dev/null
}

schedule_group_exists() {
  aws scheduler list-schedule-groups --region "$REGION" \
    --query "ScheduleGroups[?Name=='$1'].Name" --output text 2>/dev/null | grep -q "$1"
}

cf_stack_exists() {
  aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$REGION" \
    --query "Stacks[0].StackStatus" --output text 2>/dev/null | grep -qv "DELETE_COMPLETE"
}

# ── 1. CloudFront distribution ─────────────────────────────────────────────────
header "1. CloudFront Distribution"

CF_DIST_ID=$(aws cloudformation describe-stacks \
  --stack-name "$STACK_NAME" --region "$REGION" \
  --query "Stacks[0].Outputs[?OutputKey=='CloudFrontDistributionId'].OutputValue" \
  --output text 2>/dev/null || echo "")

if [[ -n "$CF_DIST_ID" && "$CF_DIST_ID" != "None" ]]; then
  log "Found CloudFront distribution: $CF_DIST_ID"
  if $DRY_RUN; then
    dryrun "CloudFront distribution $CF_DIST_ID (disable then delete)"
  else
    # CloudFront must be disabled before it can be deleted
    ETAG=$(aws cloudfront get-distribution-config \
      --id "$CF_DIST_ID" \
      --query "ETag" --output text)
    DIST_CONFIG=$(aws cloudfront get-distribution-config \
      --id "$CF_DIST_ID" \
      --query "DistributionConfig")
    # Patch Enabled → false
    DISABLED_CONFIG=$(echo "$DIST_CONFIG" | python3 -c \
      "import json,sys; c=json.load(sys.stdin); c['Enabled']=False; print(json.dumps(c))")
    log "Disabling CloudFront distribution $CF_DIST_ID..."
    aws cloudfront update-distribution \
      --id "$CF_DIST_ID" \
      --distribution-config "$DISABLED_CONFIG" \
      --if-match "$ETAG" \
      --region "$REGION" > /dev/null
    warn "CloudFront distribution disabled. CloudFormation delete-stack will remove it."
    warn "(Full deletion takes 10-15 min; the stack delete step below handles it.)"
  fi
else
  warn "No CloudFront distribution found in stack outputs — skipping."
fi

# ── 2. S3 Frontend Bucket ─────────────────────────────────────────────────────
header "2. S3 Frontend Bucket"

if bucket_exists "$FRONTEND_BUCKET" 2>/dev/null; then
  log "Bucket: s3://$FRONTEND_BUCKET"
  if $DRY_RUN; then
    OBJECT_COUNT=$(aws s3api list-objects-v2 \
      --bucket "$FRONTEND_BUCKET" --region "$REGION" \
      --query "length(Contents)" --output text 2>/dev/null || echo "0")
    dryrun "Empty and delete s3://$FRONTEND_BUCKET (~${OBJECT_COUNT} objects)"
  else
    log "Removing all objects from s3://$FRONTEND_BUCKET..."
    # Delete all versioned objects and delete markers
    aws s3api delete-objects \
      --bucket "$FRONTEND_BUCKET" \
      --delete "$(aws s3api list-object-versions \
        --bucket "$FRONTEND_BUCKET" --region "$REGION" \
        --query '{Objects: Versions[].{Key:Key,VersionId:VersionId}}' \
        --output json 2>/dev/null)" \
      --region "$REGION" > /dev/null 2>&1 || true
    aws s3api delete-objects \
      --bucket "$FRONTEND_BUCKET" \
      --delete "$(aws s3api list-object-versions \
        --bucket "$FRONTEND_BUCKET" --region "$REGION" \
        --query '{Objects: DeleteMarkers[].{Key:Key,VersionId:VersionId}}' \
        --output json 2>/dev/null)" \
      --region "$REGION" > /dev/null 2>&1 || true
    # Sync-delete non-versioned objects
    aws s3 rm "s3://${FRONTEND_BUCKET}" --recursive --region "$REGION" 2>/dev/null || true
    ok "Bucket emptied: s3://$FRONTEND_BUCKET"
    # CloudFormation will delete the bucket itself; we just needed to empty it first
  fi
else
  warn "Bucket s3://$FRONTEND_BUCKET does not exist — skipping."
fi

# ── 3. DynamoDB Tables ────────────────────────────────────────────────────────
header "3. DynamoDB Tables"

for TABLE in "${DYNAMODB_TABLES[@]}"; do
  if table_exists "$TABLE"; then
    if $DRY_RUN; then
      ITEM_COUNT=$(aws dynamodb describe-table \
        --table-name "$TABLE" --region "$REGION" \
        --query "Table.ItemCount" --output text 2>/dev/null || echo "?")
      dryrun "DynamoDB table: $TABLE (~${ITEM_COUNT} items)"
    else
      log "Deleting DynamoDB table: $TABLE"
      aws dynamodb delete-table \
        --table-name "$TABLE" \
        --region "$REGION" > /dev/null
      ok "Deleted: $TABLE"
    fi
  else
    warn "Table $TABLE not found — skipping."
  fi
done

# ── 4. EventBridge Schedules ──────────────────────────────────────────────────
header "4. EventBridge Schedules"

if schedule_group_exists "$SCHEDULE_GROUP"; then
  SCHEDULES=$(aws scheduler list-schedules \
    --group-name "$SCHEDULE_GROUP" \
    --region "$REGION" \
    --query "Schedules[].Name" \
    --output text 2>/dev/null || echo "")

  if [[ -n "$SCHEDULES" ]]; then
    for SCHED in $SCHEDULES; do
      if $DRY_RUN; then
        dryrun "EventBridge schedule: $SCHED (group: $SCHEDULE_GROUP)"
      else
        log "Deleting EventBridge schedule: $SCHED"
        aws scheduler delete-schedule \
          --name "$SCHED" \
          --group-name "$SCHEDULE_GROUP" \
          --region "$REGION" > /dev/null
        ok "Deleted schedule: $SCHED"
      fi
    done
  else
    warn "No schedules found in group $SCHEDULE_GROUP."
  fi

  if $DRY_RUN; then
    dryrun "EventBridge schedule group: $SCHEDULE_GROUP"
  else
    log "Deleting EventBridge schedule group: $SCHEDULE_GROUP"
    aws scheduler delete-schedule-group \
      --name "$SCHEDULE_GROUP" \
      --region "$REGION" > /dev/null 2>&1 || true
    ok "Deleted schedule group: $SCHEDULE_GROUP"
  fi
else
  # Also scan the default group for any hirenova schedules
  ORPHAN_SCHEDS=$(aws scheduler list-schedules \
    --region "$REGION" \
    --query "Schedules[?contains(Name, 'hirenova')].Name" \
    --output text 2>/dev/null || echo "")
  if [[ -n "$ORPHAN_SCHEDS" ]]; then
    for SCHED in $ORPHAN_SCHEDS; do
      if $DRY_RUN; then
        dryrun "Orphan EventBridge schedule (default group): $SCHED"
      else
        log "Deleting orphan schedule: $SCHED"
        aws scheduler delete-schedule \
          --name "$SCHED" \
          --region "$REGION" > /dev/null 2>&1 || true
        ok "Deleted: $SCHED"
      fi
    done
  else
    warn "Schedule group $SCHEDULE_GROUP not found and no orphan schedules — skipping."
  fi
fi

# ── 5. Lambda Functions + CloudWatch Log Groups ───────────────────────────────
header "5. Lambda Functions & CloudWatch Log Groups"

# Discover any extra Lambda functions the stack created (beyond the known list)
DISCOVERED_LAMBDAS=$(aws lambda list-functions \
  --region "$REGION" \
  --query "Functions[?contains(FunctionName, 'hirenova-dev')].FunctionName" \
  --output text 2>/dev/null || echo "")

# Merge known + discovered into a deduped set
declare -A SEEN_FUNCS
ALL_LAMBDAS=()
for F in "${LAMBDA_FUNCTIONS[@]}" $DISCOVERED_LAMBDAS; do
  if [[ -z "${SEEN_FUNCS[$F]+_}" ]]; then
    SEEN_FUNCS[$F]=1
    ALL_LAMBDAS+=("$F")
  fi
done

for FUNC in "${ALL_LAMBDAS[@]}"; do
  LOG_GROUP="/aws/lambda/${FUNC}"

  if lambda_exists "$FUNC"; then
    if $DRY_RUN; then
      dryrun "Lambda function: $FUNC"
    else
      log "Deleting Lambda function: $FUNC"
      aws lambda delete-function \
        --function-name "$FUNC" \
        --region "$REGION" > /dev/null
      ok "Deleted Lambda: $FUNC"
    fi
  else
    warn "Lambda $FUNC not found — skipping."
  fi

  if log_group_exists "$LOG_GROUP"; then
    if $DRY_RUN; then
      dryrun "CloudWatch log group: $LOG_GROUP"
    else
      log "Deleting log group: $LOG_GROUP"
      aws logs delete-log-group \
        --log-group-name "$LOG_GROUP" \
        --region "$REGION" > /dev/null
      ok "Deleted log group: $LOG_GROUP"
    fi
  else
    warn "Log group $LOG_GROUP not found — skipping."
  fi
done

# Also clean up any API Gateway access log groups
for LG in $(aws logs describe-log-groups \
    --log-group-name-prefix "/aws/apigateway/hirenova" \
    --region "$REGION" \
    --query "logGroups[].logGroupName" \
    --output text 2>/dev/null || echo ""); do
  if $DRY_RUN; then
    dryrun "API Gateway log group: $LG"
  else
    log "Deleting API Gateway log group: $LG"
    aws logs delete-log-group \
      --log-group-name "$LG" \
      --region "$REGION" > /dev/null 2>&1 || true
    ok "Deleted: $LG"
  fi
done

# ── 6. Cognito User Pool ──────────────────────────────────────────────────────
header "6. Cognito User Pool"

POOL_STATUS=$(aws cognito-idp describe-user-pool \
  --user-pool-id "$COGNITO_USER_POOL_ID" \
  --region "$REGION" \
  --query "UserPool.Id" --output text 2>/dev/null || echo "")

if [[ -n "$POOL_STATUS" ]]; then
  if $DRY_RUN; then
    USER_COUNT=$(aws cognito-idp list-users \
      --user-pool-id "$COGNITO_USER_POOL_ID" \
      --region "$REGION" \
      --query "length(Users)" --output text 2>/dev/null || echo "?")
    dryrun "Cognito User Pool: $COGNITO_USER_POOL_ID (~${USER_COUNT} users)"

    # List app clients too
    CLIENTS=$(aws cognito-idp list-user-pool-clients \
      --user-pool-id "$COGNITO_USER_POOL_ID" \
      --region "$REGION" \
      --query "UserPoolClients[].ClientId" --output text 2>/dev/null || echo "")
    for C in $CLIENTS; do
      dryrun "  Cognito App Client: $C"
    done
  else
    # Delete all app clients first
    CLIENTS=$(aws cognito-idp list-user-pool-clients \
      --user-pool-id "$COGNITO_USER_POOL_ID" \
      --region "$REGION" \
      --query "UserPoolClients[].ClientId" --output text 2>/dev/null || echo "")
    for C in $CLIENTS; do
      log "Deleting Cognito app client: $C"
      aws cognito-idp delete-user-pool-client \
        --user-pool-id "$COGNITO_USER_POOL_ID" \
        --client-id "$C" \
        --region "$REGION" > /dev/null
    done

    log "Deleting Cognito User Pool: $COGNITO_USER_POOL_ID"
    aws cognito-idp delete-user-pool \
      --user-pool-id "$COGNITO_USER_POOL_ID" \
      --region "$REGION" > /dev/null
    ok "Deleted Cognito User Pool: $COGNITO_USER_POOL_ID"
  fi
else
  warn "Cognito User Pool $COGNITO_USER_POOL_ID not found — skipping."
fi

# ── 7. Secrets Manager Secrets ────────────────────────────────────────────────
header "7. Secrets Manager Secrets"

SECRETS=$(aws secretsmanager list-secrets \
  --region "$REGION" \
  --query "SecretList[?contains(Name, 'hirenova')].Name" \
  --output text 2>/dev/null || echo "")

if [[ -n "$SECRETS" ]]; then
  for SECRET in $SECRETS; do
    if $DRY_RUN; then
      dryrun "Secrets Manager secret: $SECRET"
    else
      log "Deleting secret: $SECRET"
      aws secretsmanager delete-secret \
        --secret-id "$SECRET" \
        --force-delete-without-recovery \
        --region "$REGION" > /dev/null
      ok "Deleted secret: $SECRET"
    fi
  done
else
  warn "No hirenova secrets found in Secrets Manager — skipping."
fi

# ── 8. CloudFormation Stack ───────────────────────────────────────────────────
header "8. CloudFormation Stack"

if cf_stack_exists; then
  if $DRY_RUN; then
    RESOURCE_COUNT=$(aws cloudformation list-stack-resources \
      --stack-name "$STACK_NAME" --region "$REGION" \
      --query "length(StackResourceSummaries)" --output text 2>/dev/null || echo "?")
    dryrun "CloudFormation stack: $STACK_NAME (~${RESOURCE_COUNT} resources)"
  else
    log "Initiating CloudFormation stack delete: $STACK_NAME"
    aws cloudformation delete-stack \
      --stack-name "$STACK_NAME" \
      --region "$REGION"

    log "Waiting for stack deletion to complete (this can take several minutes)..."
    aws cloudformation wait stack-delete-complete \
      --stack-name "$STACK_NAME" \
      --region "$REGION" && ok "CloudFormation stack $STACK_NAME deleted." \
      || warn "Stack delete timed out or failed — check the AWS Console for remaining resources."
  fi
else
  warn "CloudFormation stack $STACK_NAME not found — skipping."
fi

# ── 9. Orphaned Resource Sweep ────────────────────────────────────────────────
header "9. Orphaned Resource Sweep"

# SAM deployment S3 bucket (managed-by-SAM, named samconfig.toml's s3_bucket)
SAM_BUCKETS=$(aws s3api list-buckets \
  --query "Buckets[?contains(Name, 'hirenova') || contains(Name, 'aws-sam-cli')].Name" \
  --output text 2>/dev/null || echo "")

for B in $SAM_BUCKETS; do
  if $DRY_RUN; then
    dryrun "Possibly orphaned S3 bucket: $B"
  else
    warn "Found bucket $B — not auto-deleting (may be a shared SAM bucket). Delete manually if needed."
  fi
done

# Any remaining CloudWatch log groups with hirenova prefix
REMAINING_LGS=$(aws logs describe-log-groups \
  --log-group-name-prefix "/hirenova" \
  --region "$REGION" \
  --query "logGroups[].logGroupName" \
  --output text 2>/dev/null || echo "")

for LG in $REMAINING_LGS; do
  if $DRY_RUN; then
    dryrun "Orphan log group: $LG"
  else
    log "Deleting orphan log group: $LG"
    aws logs delete-log-group \
      --log-group-name "$LG" \
      --region "$REGION" > /dev/null 2>&1 || true
    ok "Deleted: $LG"
  fi
done

# ── Done ───────────────────────────────────────────────────────────────────────
echo ""
if $DRY_RUN; then
  echo -e "${YELLOW}${BOLD}Dry-run complete — no resources were deleted.${RESET}"
  echo "Run without --dry-run to perform the actual teardown."
else
  echo -e "${GREEN}${BOLD}HireNova infrastructure teardown complete.${RESET}"
fi
echo ""
