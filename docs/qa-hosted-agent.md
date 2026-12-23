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

## Promotion

Keep qa_hosted_agent. Set app_images.qa to the separately published Foundry-capable QA API digest. Add the tested version explicitly.

```hcl
qa_runtime = {
  foundry_project_endpoint = "https://example.services.ai.azure.com/api/projects/store-dev"
  foundry_agent_version    = "<tested positive version>"
}
```

Review a fresh saved plan. After promotion, verify the revision, traffic and authenticated QA plan generation and retrieval. To roll back, restore the previous API image and runtime settings while preserving the candidate resource.
