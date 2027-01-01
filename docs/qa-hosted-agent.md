# Release the functional QA Hosted Agent

Use an existing project with Hosted Agents, a Responses model with structured outputs and an account RAI policy. The deployer needs Foundry Project Manager permissions and access to assign roles on that project. Verify project tracing separately. Preserve all existing DEV inputs, including the BA hosted resource and secrets, in both plans.

## Candidate

Copy the public linux/amd64 imageReference from the [QA.Agent CI artifact](https://github.com/MichalBoczula/ECommerceStore.QA.Agent/actions). Replace the placeholders below in your private variables or set the equivalent TF_VAR_qa_hosted_agent JSON. Keep app_images.qa unchanged. Leave qa_runtime unset on the first candidate, or preserve the previous tested version on upgrades.

```hcl
qa_hosted_agent = {
  project_endpoint      = "https://example.services.ai.azure.com/api/projects/store-dev"
  project_resource_id   = "/subscriptions/<id>/resourceGroups/<group>/providers/Microsoft.CognitiveServices/accounts/example/projects/store-dev"
  image_uri             = "docker.io/mb0101/ecommerce-store-qa-agent@sha256:<digest>"
  model_deployment_name = "gpt-6-luna"
  rai_policy_id         = "/subscriptions/<id>/resourceGroups/<group>/providers/Microsoft.CognitiveServices/accounts/example/raiPolicies/Microsoft.DefaultV2"
}
```

Save and review `terraform plan -out=qa-candidate.tfplan`. Expect the agent plus a system identity and project-scoped Foundry Agent Consumer role for the existing QA API on first deployment. Investigate unrelated changes or destruction before applying the reviewed plan. Keep the protected agent input on future runs.

Read the candidate once and verify active status and the exact digest.

```powershell
$project = '<project endpoint without trailing slash>'
$version = terraform output -raw qa_hosted_agent_candidate_version
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^[1-9][0-9]*$') { throw 'Missing candidate' }
$url = "$project/agents/ecommerce-quality-assurance-hosted/versions/${version}?api-version=v1"
az rest --method get --url $url --resource https://ai.azure.com --query '{status:status,image:definition.container_configuration.image}' -o table
```

Smoke-test the pinned version using the [synthetic QA request](https://github.com/MichalBoczula/ECommerceStore.QA.Agent/blob/main/tests/fixtures/request.json). POST to the project's `agents/ecommerce-quality-assurance-hosted/endpoint/protocols/openai/responses?api-version=v1` with an Azure AI bearer token and `x-agent-version-override` set to the candidate. Send the JSON file as a string in `input`, with `store` and `stream` false. Require completed status, a matching input digest and exactly one entry per criterion. Review gaps and assertions.

Before enabling planning v2, repeat the smoke test with the [synthetic v2 request](https://github.com/MichalBoczula/ECommerceStore.QA.Agent/blob/main/tests/fixtures/request-v2.json) from the same agent release. Pin both fixtures to the commit behind the image. Verify `planningVersion: 2`, the input digest and a partial criterion with separate evidence for amounts 0 and -1. Each scenario must require a fixture and include the supported 400 problem checks. Each smoke test invokes the model.

## Promotion

Keep `qa_hosted_agent` and pin `app_images.qa` to a QA API digest supporting [v2 validation and replay](https://github.com/MichalBoczula/ECommerceStore.QA/pull/9). Configure the tested version explicitly in private DEV inputs. The example assumes Foundry version 7 passed both smoke tests.

```hcl
qa_runtime = {
  foundry_project_endpoint  = "https://example.services.ai.azure.com/api/projects/store-dev"
  foundry_agent_version     = "7"
  planning_v2_agent_version = "7"
}
```

`planning_v2_agent_version` is an optional nonsecret Foundry version. Set it to the same positive integer string as `foundry_agent_version`. Terraform rejects mismatches during planning. The document version remains the integer `2` regardless of the Foundry version.

Review a fresh saved plan. Verify the QA API image and the two settings `QA_FOUNDRY_AGENT_VERSION` and `QA_PLANNING_V2_AGENT_VERSION` on the intended revision. Check readiness and traffic before sending requests. Keep unrelated applications and the hosted resource unchanged.

Use a new plan UUID in the author session. Send the original BA pins plus `"planningVersion": 2` to `PUT /api/v1/sessions/{sessionId}/test-plans/{planId}/input`. Review the technical evidence before authorizing a separate generation PUT with the same body at the path without `/input`. After a timeout, GET the plan before considering another paid invocation.

## Disable new v2 generation

Remove `planning_v2_agent_version` or set it to `null`. Keep the compatible QA API image and the tested Foundry pin. Review the plan before applying. Terraform omits the v2 environment variable entirely. V1 generation remains available. The compatible API can still prepare v2 input, validate candidates and replay saved plans. A new v2 generation request with valid input and no saved result returns 503 without calling Foundry.

For a separate agent rollback, restore the previous tested Foundry version with v2 disabled. Keep the hosted agent resource. Reverting to a pre-v2 API image also removes support for reading v2 plans.
