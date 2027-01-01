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
    qa            = "docker.io/synthetic/qa@sha256:cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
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
  ba_api_key          = "synthetic-ba-key-0123456789abcdef"
  ba_mongodb_uri      = "mongodb://example.test/ecommerce_store_ba"
  ba_jira_api_token   = "synthetic-jira-token"
  qa_api_key          = "synthetic-qa"
  qa_e2e_github_token = "synthetic-e2e"
  qa_hosted_agent = {
    project_endpoint      = "https://synthetic.services.ai.azure.com/api/projects/store-dev/"
    project_resource_id   = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/sample/providers/Microsoft.CognitiveServices/accounts/synthetic/projects/store-dev"
    image_uri             = "docker.io/synthetic/qa-agent@sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    model_deployment_name = "synthetic-chat"
    rai_policy_id         = "/subscriptions/00000000-0000-0000-0000-000000000001/resourceGroups/sample/providers/Microsoft.CognitiveServices/accounts/synthetic/raiPolicies/sample"
  }
}

run "candidate_without_api_promotion" {
  command = plan
  assert {
    condition = (
      one(azurerm_container_app.app["qa"].identity).type == "SystemAssigned" &&
      azapi_data_plane_resource.qa_hosted_agent[0].name == "ecommerce-quality-assurance-hosted" &&
      azapi_data_plane_resource.qa_hosted_agent[0].body.definition.container_configuration.image == var.qa_hosted_agent.image_uri &&
      azurerm_role_assignment.qa_hosted_agent_consumer[0].role_definition_name == "Foundry Agent Consumer" &&
      azurerm_role_assignment.qa_hosted_agent_consumer[0].scope == var.qa_hosted_agent.project_resource_id &&
      alltrue([for env in azurerm_container_app.app["qa"].template[0].container[0].env : !startswith(env.name, "QA_FOUNDRY_")])
    )
    error_message = "Candidate deployment must provision identity and project access without switching the API."
  }
  assert {
    condition     = alltrue([for env in azurerm_container_app.app["qa"].template[0].container[0].env : env.name != "QA_PLANNING_V2_AGENT_VERSION"])
    error_message = "Do not emit a v2 version unless explicitly enabled."
  }
}

run "promote_tested_qa_version" {
  command = plan
  variables {
    qa_runtime = {
      foundry_project_endpoint = "https://synthetic.services.ai.azure.com/api/projects/store-dev"
      foundry_agent_version    = "7"
    }
  }
  assert {
    condition = alltrue([for name, value in {
      QA_FOUNDRY_PROJECT_ENDPOINT = var.qa_runtime.foundry_project_endpoint
      QA_FOUNDRY_AGENT_NAME       = "ecommerce-quality-assurance-hosted"
      QA_FOUNDRY_AGENT_VERSION    = "7"
    } : anytrue([for env in azurerm_container_app.app["qa"].template[0].container[0].env : env.name == name && env.value == value])])
    error_message = "Pin the tested QA version and project."
  }
  assert {
    condition     = alltrue([for env in azurerm_container_app.app["qa"].template[0].container[0].env : env.name != "QA_PLANNING_V2_AGENT_VERSION"])
    error_message = "Do not emit a v2 version unless explicitly enabled."
  }
}

run "reject_other_project" {
  command = plan
  variables {
    qa_runtime = {
      foundry_project_endpoint = "https://synthetic.services.ai.azure.com/api/projects/other"
      foundry_agent_version    = "1"
    }
  }
  expect_failures = [var.qa_runtime]
}

run "enable_v2_for_explicitly_tested_version" {
  command = plan
  variables {
    qa_runtime = {
      foundry_project_endpoint  = "https://synthetic.services.ai.azure.com/api/projects/store-dev"
      foundry_agent_version     = "7"
      planning_v2_agent_version = "7"
    }
  }
  assert {
    condition = alltrue([
      for name in ["QA_FOUNDRY_AGENT_VERSION", "QA_PLANNING_V2_AGENT_VERSION"] :
      one([for env in azurerm_container_app.app["qa"].template[0].container[0].env : env.value if env.name == name]) == "7"
    ])
    error_message = "Both QA version settings must use the exact tested Foundry version."
  }
  assert {
    condition = alltrue([
      for key in ["ba", "knowledge_api"] :
      alltrue([for env in azurerm_container_app.app[key].template[0].container[0].env : env.name != "QA_PLANNING_V2_AGENT_VERSION"])
    ])
    error_message = "The planning v2 version belongs only to QA."
  }
}

run "disable_v2_with_explicit_null" {
  command = plan
  variables {
    qa_runtime = {
      foundry_project_endpoint  = "https://synthetic.services.ai.azure.com/api/projects/store-dev"
      foundry_agent_version     = "7"
      planning_v2_agent_version = null
    }
  }
  assert {
    condition     = alltrue([for env in azurerm_container_app.app["qa"].template[0].container[0].env : env.name != "QA_PLANNING_V2_AGENT_VERSION"])
    error_message = "Do not emit a v2 version unless explicitly enabled."
  }
}

run "reject_mismatched_v2_version" {
  command = plan
  variables {
    qa_runtime = {
      foundry_project_endpoint  = "https://synthetic.services.ai.azure.com/api/projects/store-dev"
      foundry_agent_version     = "7"
      planning_v2_agent_version = "8"
    }
  }
  expect_failures = [var.qa_runtime]
}

run "reject_empty_v2_version" {
  command = plan
  variables {
    qa_runtime = {
      foundry_project_endpoint  = "https://synthetic.services.ai.azure.com/api/projects/store-dev"
      foundry_agent_version     = "7"
      planning_v2_agent_version = ""
    }
  }
  expect_failures = [var.qa_runtime]
}

run "reject_invalid_matching_versions" {
  command = plan
  variables {
    qa_runtime = {
      foundry_project_endpoint  = "https://synthetic.services.ai.azure.com/api/projects/store-dev"
      foundry_agent_version     = "0"
      planning_v2_agent_version = "0"
    }
  }
  expect_failures = [var.qa_runtime]
}
