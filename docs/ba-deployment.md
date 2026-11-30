# Business Analyst on DEV

## Deploy the BA Agent on Azure Container Apps

The internal BA Agent app pulls its published image from Docker Hub and uses the existing Foundry project for model inference. Terraform assigns its managed identity **Foundry Project Runtime User** on that project. The API calls the agent over Container Apps service discovery. The DEV Container Apps environment is the network boundary for this endpoint.

### 1. Deploy the agent

Add the agent image to the existing `app_images` map. Keep the current BA API image and its prompt-agent settings for this deployment.

```hcl
ba_agent = "docker.io/mb0101/ecommerce-store-ba-agent@sha256:cc9dff4916711b5ea6a24f0776f5993d2924deb4619dc3453e297ac58de02fad"
```

Look up the ARM ID of the project used by the model. For the existing DEV project:

```powershell
$account = 'oai-ai-meeting-assistant-dev'
$project = 'ai-meeting-assistant-mb'
$accountId = az cognitiveservices account list --query "[?name=='$account'].id | [0]" -o tsv
if ($LASTEXITCODE -ne 0 -or !$accountId) { throw 'Foundry account not found.' }
$group = ($accountId -split '/')[4]
az cognitiveservices account project list --name $account --resource-group $group --query "[?name=='$project'].id | [0]" -o tsv
```

Add the runtime configuration to the top level of `terraform.tfvars`:

```hcl
ba_agent_runtime = {
  project_resource_id   = "<Foundry project ARM ID from the command>"
  model_deployment_name = "gpt-6-luna"
}
```

If you prepared a `ba_hosted_agent` template for a Foundry-hosted deployment and never applied it, remove that block and its auto-loaded file before proceeding.

Load the existing environment's credentials and run `terraform plan -input=false "-out=ba-agent-dev.tfplan"`. The agent plan adds `azurerm_container_app.app["ba_agent"]` and `azurerm_role_assignment.ba_agent_responses[0]`. Apply the reviewed plan. Confirm the new revision is healthy before switching the API:

```powershell
az containerapp revision list -g rg-ecommercestore-dev -n ca-ecommercestore-ba-agent-dev -o table
```

The API will reach the agent at `http://ca-ecommercestore-ba-agent-dev` from the same environment. You can also use `az containerapp exec` on the agent and check `http://127.0.0.1:8088/readiness` from its shell. Readiness checks the server. A BA run in the next step checks Foundry inference and the output contract.

### 2. Switch BA API

Set `app_images.ba` to the immutable image from the BA API CI release that adds `container_app` mode. Set `foundry_agent_mode = "container_app"` inside the existing `ba_runtime` block. Terraform supplies the internal URL and uses the deployed agent image's digest as the draft's agent version.

Make and review a new saved plan, then apply it. Run the existing `POST /mobile-phones` modeling scenario through BA API. Verify the draft and LiveDocs sources, then look for the matching `ba.container_app_agent` and `ba.generate_draft` spans in `appi-ecommercestore-dev`. To roll back, restore the previous API image and `foundry_agent_mode = "prompt"`, then plan and apply.

## Legacy prompt agent

Keep every current `app_images` entry and add `ba` using the immutable Docker Hub reference from the BA workflow's `image-reference` artifact. The Knowledge API uses its Azure runtime and pinned LiveDocs index.

Configure the BA Foundry agent version and Jira project in your local `terraform.tfvars`.

```hcl
ba_runtime = {
  foundry_project_endpoint = "https://example.services.ai.azure.com/api/projects/example"
  foundry_agent_name       = "ecommerce-business-analyst"
  foundry_agent_version    = "1"
  jira_site_url            = "https://example.atlassian.net"
  jira_email               = "integration@example.com"
  jira_project_key         = "STORE"
  jira_issue_type_id       = "10001"
  # Jira scoped tokens use jira_api_url = "https://api.atlassian.com/ex/jira/<cloud-id>".
}
```

Set `TF_VAR_ba_api_key`, `TF_VAR_ba_mongodb_uri` and `TF_VAR_ba_jira_api_token` in the shell. The MongoDB credential needs read/write access to `ecommerce_store_ba`. Continue to supply `TF_VAR_knowledge_api_key` and the existing store configuration.

Review the saved Terraform plan before apply. After apply, grant the `ba_principal_id` output **Azure AI User** on the Foundry project that contains the saved BA prompt agent. Retrieve the HTTPS URL from `app_urls.ba`. Set the same BA caller key for the CLI or supported MCP client. The BA repository's workflow guide covers the `CreateMobilePhone` acceptance run and the published QA handoff.

## Release a Hosted Agent in Foundry

### 1. Prepare the Foundry project and ACR

Use an existing Foundry project that supports Hosted Agents and has a Responses API model deployment, an account-scoped content safety policy, and access to an Azure Container Registry (ACR). Your deployment identity needs Foundry Project Manager permissions and permission to assign roles on the project. Give the project's managed identity image pull access on ACR. Use **Container Registry Repository Reader** for an ABAC-enabled registry or **AcrPull** for a registry in RBAC-only mode.

In the Foundry project's tracing settings, connect `appi-ecommercestore-dev` or verify it is already connected. It sends telemetry to `law-ecommercestore-dev`. Use a separate Foundry project if a shared project already sends traces to a different Application Insights resource. See [Foundry trace ingestion](https://learn.microsoft.com/en-us/azure/foundry/observability/how-to/trace-ingestion-entra-authentication) for the roles required when the connection uses Entra authentication.

Copy the agent's `linux/amd64` Docker Hub digest from its `image-reference` artifact or publish job. In the PowerShell session you use for deployment, import that exact image and use the ACR reference Terraform will deploy.

```powershell
$registry = '<ACR resource name>'
$digest = '<sha256 digest from BA Agent image-reference>'
$tag = "ecommerce-store-ba-agent:$($digest.Substring(7))"
$source = "docker.io/mb0101/ecommerce-store-ba-agent@$digest"
az acr import --name $registry --source $source --image $tag
if ($LASTEXITCODE -ne 0) { throw 'ACR import failed.' }
$acrDigest = az acr repository show --name $registry --image $tag --query digest -o tsv
if ($LASTEXITCODE -ne 0 -or $acrDigest -cne $digest) { throw 'ACR digest does not match the release.' }
$loginServer = az acr show --name $registry --query loginServer -o tsv
if ($LASTEXITCODE -ne 0) { throw 'Could not resolve the ACR login server.' }
"${loginServer}/ecommerce-store-ba-agent@$acrDigest"
```

### 2. Deploy and verify the agent

Add this block to your local `terraform.tfvars`. Keep your current `app_images.ba` and `ba_runtime` settings while deploying the candidate.

```hcl
ba_hosted_agent = {
  project_endpoint      = "https://example.services.ai.azure.com/api/projects/store-dev"
  project_resource_id   = "/subscriptions/<id>/resourceGroups/<group>/providers/Microsoft.CognitiveServices/accounts/example/projects/store-dev"
  image_uri             = "<ACR digest reference printed above>"
  model_deployment_name = "gpt-6-luna"
  rai_policy_id         = "/subscriptions/<id>/resourceGroups/<group>/providers/Microsoft.CognitiveServices/accounts/example/raiPolicies/<policy>"
  # registry_connection_id = "<Foundry connection name or ID, if required by the registry>"
}
```

Get the endpoint and resource ID from the Foundry project and the full policy ID from the Foundry account. For example, with `$accountId` set to the Foundry account's ARM ID, list the available policies with:

```powershell
az rest --method get --url "https://management.azure.com$accountId/raiPolicies?api-version=2025-06-01" --query "value[].{Name:name,Id:id}" -o table
```

Run `terraform plan "-out=ba-agent-dev.tfplan"` with the usual DEV variables. Review the saved plan for the new hosted agent and the BA API identity's **Foundry Agent Consumer** assignment. Apply that reviewed plan with `terraform apply "ba-agent-dev.tfplan"`.

Read the candidate version once and check that it is `active` and references the imported image.

```powershell
$project = '<Foundry project endpoint>'
$version = terraform output -raw ba_hosted_agent_candidate_version
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^[1-9][0-9]*$') { throw 'No candidate version was returned.' }
$versionUrl = "$($project.TrimEnd('/'))/agents/ecommerce-business-analyst-hosted/versions/${version}?api-version=v1"
az rest --method get --url $versionUrl --resource https://ai.azure.com --query '{status:status,image:definition.container_configuration.image}' -o table
```

Use the [candidate testing procedure](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/deploy-hosted-agent-terraform) and submit a representative BA request from `tests/fixtures/create-mobile-phone-evidence.json` in the BA Agent repository. Verify that the response contains the expected structured draft and LiveDocs sources.

### 3. Point BA API at the tested version

Replace `app_images.ba` with the hosted-capable **BA API** release digest from its own publish job. Update these fields inside the existing `ba_runtime` block and keep the Jira settings:

```hcl
  foundry_project_endpoint = "<same endpoint as ba_hosted_agent>"
  foundry_agent_name       = "ecommerce-business-analyst-hosted"
  foundry_agent_mode       = "hosted"
  foundry_agent_version    = "<tested candidate version>"
```

Make a fresh saved plan and apply it after review. Run BA's `POST /mobile-phones` modeling scenario and check the draft, FigJam link, Jira publication and Application Insights traces in the DEV workspace. To roll back, restore the previous `app_images.ba` and `ba_runtime` values and apply a new plan. Keep the Hosted Agent configuration to retain its versions.
