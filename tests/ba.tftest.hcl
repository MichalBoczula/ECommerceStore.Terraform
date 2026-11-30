mock_provider "azurerm" {}
mock_provider "azapi" {}

variables {
  subscription_id          = "00000000-0000-0000-0000-000000000001"
  sql_admin_password       = "Synthetic-Only-Sql-Password123!"
  mongo_admin_password     = "Synthetic-Only-Mongo-Password123!"
  knowledge_search_enabled = true
  knowledge_runtime_mode   = "azure"
  knowledge_api_key        = "synthetic-test-key-0123456789abcdef"
  knowledge_openai_api_key = "synthetic-test-key"
  knowledge_models = {
    endpoint             = "https://synthetic.openai.azure.com/openai/v1"
    chat_deployment      = "synthetic-chat"
    embedding_deployment = "synthetic-embedding"
    embedding_dimensions = 1536
  }
  app_images = {
    knowledge_api = "docker.io/synthetic/knowledge-api@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    ba            = "docker.io/synthetic/ba@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
  ba_runtime = {
    foundry_project_endpoint = "https://synthetic.services.ai.azure.com/api/projects/store-dev"
    foundry_agent_version    = "2"
    jira_site_url            = "https://synthetic.atlassian.net"
    jira_email               = "ba@example.test"
    jira_project_key         = "STORE"
    jira_issue_type_id       = "10001"
  }
  ba_api_key        = "synthetic-ba-key-0123456789abcdef"
  ba_mongodb_uri    = "mongodb://example.test/ecommerce_store_ba"
  ba_jira_api_token = "synthetic-jira-token"
}

run "ba_uses_a_pinned_agent_and_runtime_secrets" {
  command = plan

  assert {
    condition = (
      one(azurerm_container_app.app["ba"].identity).type == "SystemAssigned" &&
      one(azurerm_container_app.app["ba"].ingress).target_port == 8080 &&
      toset(keys(output.app_urls)) == toset(["knowledge_api", "ba"])
    )
    error_message = "BA must expose its API in the existing environment with a managed identity."
  }

  assert {
    condition = alltrue([
      for required in [
        { name = "BA_KNOWLEDGE_API_URL", value = "http://ca-ecommercestore-ka-api-dev" },
        { name = "BA_FOUNDRY_AGENT_NAME", value = "ecommerce-business-analyst" },
        { name = "BA_FOUNDRY_AGENT_VERSION", value = "2" },
        ] : anytrue([
          for env in azurerm_container_app.app["ba"].template[0].container[0].env :
          env.name == required.name && env.value == required.value
      ])
    ])
    error_message = "BA must use the selected Foundry version and the environment's Knowledge API."
  }

  assert {
    condition = alltrue([
      for name, secret in {
        BA_API_KEY           = "ba-api-key"
        BA_MONGODB_URI       = "ba-database-uri"
        BA_JIRA_API_TOKEN    = "ba-jira-token"
        BA_KNOWLEDGE_API_KEY = "knowledge-api-key"
        } : anytrue([
          for env in azurerm_container_app.app["ba"].template[0].container[0].env :
          env.name == name && env.secret_name == secret
      ])
    ])
    error_message = "All BA credentials must use Container App secret references."
  }

  assert {
    condition = (
      length(azapi_data_plane_resource.ba_hosted_agent) == 0 &&
      length(azurerm_role_assignment.ba_hosted_agent_consumer) == 0 &&
      alltrue([
        for env in azurerm_container_app.app["ba"].template[0].container[0].env :
        !contains(["BA_FOUNDRY_AGENT_MODE", "APPLICATIONINSIGHTS_CONNECTION_STRING"], env.name)
      ])
    )
    error_message = "Existing prompt-agent deployments must not require hosted-agent resources or settings."
  }
}

run "deploy_internal_agent_with_prompt_api" {
  command = plan

  variables {
    app_images = {
      knowledge_api = "docker.io/synthetic/knowledge-api@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      ba            = "docker.io/synthetic/ba@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
      ba_agent      = "docker.io/synthetic/ba-agent@sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
    }
    ba_agent_runtime = {
      project_resource_id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/sample/providers/Microsoft.CognitiveServices/accounts/synthetic/projects/store-dev"
    }
  }

  assert {
    condition = (
      length(azapi_data_plane_resource.ba_hosted_agent) == 0 &&
      one(azurerm_container_app.app["ba_agent"].identity).type == "SystemAssigned" &&
      !one(azurerm_container_app.app["ba_agent"].ingress).external_enabled &&
      one(azurerm_container_app.app["ba_agent"].ingress).target_port == 8088 &&
      one(azurerm_container_app.app["ba_agent"].template[0].container[0].readiness_probe).path == "/readiness" &&
      azurerm_container_app.app["ba_agent"].template[0].container[0].image == var.app_images.ba_agent &&
      azurerm_role_assignment.ba_agent_responses[0].scope == var.ba_agent_runtime.project_resource_id &&
      endswith(azurerm_role_assignment.ba_agent_responses[0].role_definition_id, "/142bfaed-a13f-4c2d-bed2-6db62c4a1009")
    )
    error_message = "The internal agent must use the Docker Hub digest, expose readiness on port 8088 and receive project-level inference permissions."
  }

  assert {
    condition = (
      alltrue([
        for name, value in {
          FOUNDRY_PROJECT_ENDPOINT = "https://synthetic.services.ai.azure.com/api/projects/store-dev"
          MODEL_DEPLOYMENT_NAME    = "gpt-6-luna"
          FOUNDRY_AGENT_VERSION    = split("@sha256:", var.app_images.ba_agent)[1]
          } : anytrue([
            for env in azurerm_container_app.app["ba_agent"].template[0].container[0].env :
            env.name == name && env.value == value
        ])
      ]) &&
      anytrue([
        for env in azurerm_container_app.app["ba_agent"].template[0].container[0].env :
        env.name == "APPLICATIONINSIGHTS_CONNECTION_STRING" && env.secret_name == "application-insights"
      ]) &&
      alltrue([
        for env in azurerm_container_app.app["ba"].template[0].container[0].env :
        !contains(["BA_FOUNDRY_AGENT_MODE", "BA_PROCESS_AGENT_URL"], env.name)
      ])
    )
    error_message = "The agent must receive the model, release and telemetry settings without switching the API."
  }
}

run "switch_api_to_internal_agent" {
  command = plan

  variables {
    app_images = {
      knowledge_api = "docker.io/synthetic/knowledge-api@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      ba            = "docker.io/synthetic/ba@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
      ba_agent      = "docker.io/synthetic/ba-agent@sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
    }
    ba_agent_runtime = {
      project_resource_id = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/sample/providers/Microsoft.CognitiveServices/accounts/synthetic/projects/store-dev"
    }
    ba_runtime = {
      foundry_project_endpoint = "https://synthetic.services.ai.azure.com/api/projects/store-dev"
      foundry_agent_version    = "2"
      foundry_agent_mode       = "container_app"
      jira_site_url            = "https://synthetic.atlassian.net"
      jira_email               = "ba@example.test"
      jira_project_key         = "STORE"
      jira_issue_type_id       = "10001"
    }
  }

  assert {
    condition = (
      alltrue([
        for name, value in {
          BA_PROCESS_AGENT_URL     = "http://ca-ecommercestore-ba-agent-dev"
          BA_FOUNDRY_AGENT_MODE    = "container_app"
          BA_FOUNDRY_AGENT_NAME    = "ca-ecommercestore-ba-agent-dev"
          BA_FOUNDRY_AGENT_VERSION = split("@sha256:", var.app_images.ba_agent)[1]
          } : anytrue([
            for env in azurerm_container_app.app["ba"].template[0].container[0].env :
            env.name == name && env.value == value
        ])
      ]) &&
      anytrue([
        for env in azurerm_container_app.app["ba"].template[0].container[0].env :
        env.name == "APPLICATIONINSIGHTS_CONNECTION_STRING" && env.secret_name == "application-insights"
      ])
    )
    error_message = "The API must use the internal agent address and OCI digest with DEV telemetry enabled."
  }
}

run "deploy_hosted_candidate_from_public_docker_hub_before_switching_api" {
  command = plan

  variables {
    ba_hosted_agent = {
      project_endpoint      = "https://synthetic.services.ai.azure.com/api/projects/store-dev/"
      project_resource_id   = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/sample/providers/Microsoft.CognitiveServices/accounts/synthetic/projects/store-dev"
      image_uri             = "docker.io/synthetic/ba-agent@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      model_deployment_name = "synthetic-chat"
      rai_policy_id         = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/sample/providers/Microsoft.CognitiveServices/accounts/synthetic/raiPolicies/sample"
    }
  }

  assert {
    condition = (
      azapi_data_plane_resource.ba_hosted_agent[0].parent_id == "synthetic.services.ai.azure.com/api/projects/store-dev" &&
      azapi_data_plane_resource.ba_hosted_agent[0].body.definition.kind == "hosted" &&
      azapi_data_plane_resource.ba_hosted_agent[0].body.definition.container_configuration.image == var.ba_hosted_agent.image_uri &&
      !contains(keys(azapi_data_plane_resource.ba_hosted_agent[0].body.definition.container_configuration), "registry_connection_id") &&
      azapi_data_plane_resource.ba_hosted_agent[0].body.definition.rai_config.rai_policy_name == var.ba_hosted_agent.rai_policy_id &&
      azapi_data_plane_resource.ba_hosted_agent[0].body.definition.environment_variables.MODEL_DEPLOYMENT_NAME == var.ba_hosted_agent.model_deployment_name &&
      azurerm_role_assignment.ba_hosted_agent_consumer[0].scope == var.ba_hosted_agent.project_resource_id &&
      azurerm_role_assignment.ba_hosted_agent_consumer[0].role_definition_name == "Foundry Agent Consumer"
    )
    error_message = "The hosted candidate must use the pinned public Docker Hub image, Foundry project, guardrail and model without a registry connection."
  }

  assert {
    condition = (
      azurerm_container_app.app["ba"].template[0].container[0].image == var.app_images.ba &&
      anytrue([
        for env in azurerm_container_app.app["ba"].template[0].container[0].env :
        env.name == "BA_FOUNDRY_AGENT_NAME" && env.value == "ecommerce-business-analyst"
      ]) &&
      alltrue([
        for env in azurerm_container_app.app["ba"].template[0].container[0].env :
        !contains(["BA_FOUNDRY_AGENT_MODE", "APPLICATIONINSIGHTS_CONNECTION_STRING"], env.name)
      ])
    )
    error_message = "Creating the candidate must not switch the existing BA API."
  }
}

run "promote_a_pinned_hosted_agent_version" {
  command = plan

  variables {
    ba_hosted_agent = {
      project_endpoint      = "https://synthetic.services.ai.azure.com/api/projects/store-dev"
      project_resource_id   = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/sample/providers/Microsoft.CognitiveServices/accounts/synthetic/projects/store-dev"
      image_uri             = "synthetic.azurecr.io/ba-agent@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      model_deployment_name = "synthetic-chat"
      rai_policy_id         = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/sample/providers/Microsoft.CognitiveServices/accounts/synthetic/raiPolicies/sample"
    }
    ba_runtime = {
      foundry_project_endpoint = "https://synthetic.services.ai.azure.com/api/projects/store-dev/"
      foundry_agent_name       = "ecommerce-business-analyst-hosted"
      foundry_agent_mode       = "hosted"
      foundry_agent_version    = "3"
      jira_site_url            = "https://synthetic.atlassian.net"
      jira_email               = "ba@example.test"
      jira_project_key         = "STORE"
      jira_issue_type_id       = "10001"
    }
  }

  assert {
    condition = (
      alltrue([
        for name, value in {
          BA_FOUNDRY_AGENT_MODE    = "hosted"
          BA_FOUNDRY_AGENT_NAME    = "ecommerce-business-analyst-hosted"
          BA_FOUNDRY_AGENT_VERSION = "3"
          } : anytrue([
            for env in azurerm_container_app.app["ba"].template[0].container[0].env :
            env.name == name && env.value == value
        ])
      ]) &&
      anytrue([
        for env in azurerm_container_app.app["ba"].template[0].container[0].env :
        env.name == "APPLICATIONINSIGHTS_CONNECTION_STRING" && env.secret_name == "application-insights"
      ])
    )
    error_message = "The promoted API must use the tested version and export its traces to the DEV workspace."
  }
}
