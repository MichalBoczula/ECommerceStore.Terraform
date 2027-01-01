"""DEV only. Run from ECommerceStore.Terraform. Keep the saved plan private."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

SUB = "fcbf086b-8ce4-4ca5-a3d7-0c56489e25f6"
GROUP = "rg-ecommercestore-dev"
PLAN = "qa-candidate.tfplan"
PUBLISHERS = "payments-ci invoice-ci web-ci products-ci users-ci bff-ci".split()
INPUTS = {
    "ba": {"ba-api-key": "ba_api_key", "ba-database-uri": "ba_mongodb_uri",
           "ba-jira-token": "ba_jira_api_token"},
    "qa": {"qa-api-key": "qa_api_key", "qa-e2e-github-token": "qa_e2e_github_token",
           "qa-mongodb-uri": "qa_mongodb_uri"},
    "ka-api": {"knowledge-api-key": "knowledge_api_key", "knowledge-openai-key": "knowledge_openai_api_key"},
    "payments": {"stripe-api-key": "payments_stripe_secret_key",
                 "stripe-webhook-secret": "payments_stripe_webhook_secret"},
    "mcp": {"mcp-checkout-identity-key": "mcp_checkout_identity_key"},
    "ao-api": {"ao-mongodb-uri": "agent_orchestrator_mongodb_uri"},
    "ao-worker": {"github-read-token": "agent_orchestrator_github_read_token",
                  "langsmith-api-key": "agent_orchestrator_langsmith_api_key"},
}
OPTIONAL = {"dockerhub-token", "github-read-token", "langsmith-api-key"}


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def azure(*args):
    # All arguments are fixed locally. Never pass secret values to the command line.
    result = subprocess.run([shutil.which("az"), *args, "--only-show-errors", "-o", "json"],
                            capture_output=True, timeout=100,
                            env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    require(result.returncode == 0, "Azure CLI failed. Check az login, containerapp extension and permissions.")
    return json.loads(result.stdout)


def read_app(app, names):
    print("Reading DEV configuration:", app, flush=True)
    query = "[?" + " || ".join("name=='" + n + "'" for n in names) + "].{name:name,value:value}"
    rows = azure("containerapp", "secret", "list", "--name", "ca-ecommercestore-" + app + "-dev",
                 "--resource-group", GROUP, "--subscription", SUB, "--show-values", "--query", query)
    require(isinstance(rows, list), "Unexpected Azure CLI response.")
    data = {}
    for row in rows:
        key = row["name"]
        if key in names:
            value = row.get("value")
            require(isinstance(value, str) and value.strip(), f"Unreadable secret: {app}/{key}")
            data[key] = value
    for key in names:
        require(key in data or key in OPTIONAL, f"Missing secret: {app}/{key}")
    return data


def inputs():
    products = read_app("products", ["database-connection", "dockerhub-token"])
    # sql.tf doubles embedded quotes inside a quoted ADO.NET password.
    sql = re.search(r'(?:^|;)\s*Password\s*=\s*"((?:[^"]|"")*)"\s*(?:;|$)',
                    products["database-connection"], re.I)
    require(sql and sql[1].strip(), "Unexpected Products SQL connection format.")
    mongo = read_app("users", ["database-connection"])["database-connection"]
    match = re.match(r"^mongodb(?:\+srv)?://[^:@/]+:([^@]+)@", mongo)
    require(match, "Unexpected Users MongoDB connection format.")
    values = {"sql_admin_password": sql[1].replace('""', '"'),
              "mongo_admin_password": unquote(match[1], errors="strict")}
    if "dockerhub-token" in products:
        values["dockerhub_token"] = products["dockerhub-token"]
    for app, mapping in INPUTS.items():
        for key, value in read_app(app, mapping).items():
            values[mapping[key]] = value
    hashes = read_app("pact", ["pact-publisher-" + name for name in PUBLISHERS])
    pact = {name: hashes["pact-publisher-" + name] for name in PUBLISHERS}
    require(all(re.fullmatch("[0-9a-fA-F]{64}", v) for v in pact.values()), "Invalid Pact hash.")
    values["pact_publisher_token_sha256"] = json.dumps(pact, separators=(",", ":"))
    return values


def main():
    require(Path("qa_hosted_agent.tf").is_file() and Path("terraform.tfvars").is_file(),
            "Run from the DEV ECommerceStore.Terraform folder.")
    require(not Path(PLAN).exists(), "Move the existing saved plan to a secure location first.")
    require(shutil.which("az") and shutil.which("terraform"), "Azure CLI and Terraform must be on PATH.")
    require(not any(os.environ.get(k) for k in ("TF_LOG", "TF_LOG_PROVIDER", "TF_LOG_CORE",
                                                "TF_CLI_ARGS", "TF_CLI_ARGS_plan")),
            "Use a shell without Terraform tracing or extra CLI arguments.")
    require(azure("account", "show", "--query", "id") == SUB, "Select DEV: az account set --subscription " + SUB)
    values = inputs()
    env = os.environ.copy()
    for key in OPTIONAL:
        env.pop("TF_VAR_" + {"dockerhub-token": "dockerhub_token", **INPUTS["ao-worker"]}[key], None)
    env.update({"TF_VAR_" + key: value for key, value in values.items()})
    print(f"Loaded {len(values)} DEV inputs. Planning only. Keep the plan private.", flush=True)
    return subprocess.run([shutil.which("terraform"), "plan", "-input=false", "-out=" + PLAN], env=env).returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("Cancelled.")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        sys.exit("Command failed or invalid response. Check CLI tools and the last app shown.")

