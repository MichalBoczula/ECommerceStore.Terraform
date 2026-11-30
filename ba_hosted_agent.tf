variable "ba_hosted_agent" {
  description = "Optional Hosted Agent deployment using an existing Foundry project, model, guardrail and digest-pinned image. BA API promotion is configured separately in ba_runtime."
  type = object({
    project_endpoint       = string
    project_resource_id    = string
    image_uri              = string
    model_deployment_name  = string
    rai_policy_id          = string
    registry_connection_id = optional(string)
  })
  default = null

  validation {
    condition = var.ba_hosted_agent == null ? true : (
      can(regex("^https://[a-z0-9-]+\\.services\\.ai\\.azure\\.com/api/projects/[A-Za-z0-9_-]+/?$", var.ba_hosted_agent.project_endpoint)) &&
      can(regex("(?i)^/subscriptions/[^/]+/resourcegroups/[^/]+/providers/Microsoft\\.CognitiveServices/accounts/[^/]+/projects/[^/]+$", var.ba_hosted_agent.project_resource_id)) &&
      can(regex("^(docker\\.io/[a-z0-9._-]+/[a-z0-9._-]+|[a-z0-9][a-z0-9-]*\\.azurecr\\.io/[a-z0-9._/-]+)@sha256:[0-9a-f]{64}$", var.ba_hosted_agent.image_uri)) &&
      try(length(trimspace(var.ba_hosted_agent.model_deployment_name)) > 0, false) &&
      can(regex("(?i)^/subscriptions/[^/]+/resourcegroups/[^/]+/providers/Microsoft\\.CognitiveServices/accounts/[^/]+/raiPolicies/[^/]+$", var.ba_hosted_agent.rai_policy_id)) &&
      (var.ba_hosted_agent.registry_connection_id == null ? true : try(length(trimspace(var.ba_hosted_agent.registry_connection_id)) > 0, false))
    )
    error_message = "Provide a Foundry project endpoint and ARM ID, a Docker Hub or ACR image pinned by digest, a model deployment and the full ARM ID of an existing RAI policy."
  }
}

locals {
  ba_hosted_agent_name       = "ecommerce-business-analyst-hosted"
  ba_hosted_project_endpoint = var.ba_hosted_agent == null ? null : trimsuffix(var.ba_hosted_agent.project_endpoint, "/")
  ba_hosted_project_names    = try(regex("/accounts/(?P<account>[^/]+)/projects/(?P<project>[^/]+)$", lower(var.ba_hosted_agent.project_resource_id)), null)
}

resource "azapi_data_plane_resource" "ba_hosted_agent" {
  count = var.ba_hosted_agent == null ? 0 : 1

  type      = "Microsoft.Foundry/agents@v1"
  name      = local.ba_hosted_agent_name
  parent_id = trimprefix(local.ba_hosted_project_endpoint, "https://")

  body = {
    name = local.ba_hosted_agent_name
    definition = {
      kind   = "hosted"
      cpu    = "0.5"
      memory = "1Gi"
      container_configuration = merge({
        image = var.ba_hosted_agent.image_uri
        }, var.ba_hosted_agent.registry_connection_id == null ? {} : {
        registry_connection_id = var.ba_hosted_agent.registry_connection_id
      })
      protocol_versions = [{
        protocol = "responses"
        version  = "2.0.0"
      }]
      environment_variables = {
        MODEL_DEPLOYMENT_NAME = var.ba_hosted_agent.model_deployment_name
        PYTHONNOUSERSITE      = "1"
      }
      rai_config = {
        rai_policy_name = var.ba_hosted_agent.rai_policy_id
      }
    }
  }
  response_export_values = ["versions.latest.version"]

  lifecycle {
    prevent_destroy = true

    precondition {
      condition = try(
        lower(local.ba_hosted_project_endpoint) == "https://${local.ba_hosted_project_names.account}.services.ai.azure.com/api/projects/${local.ba_hosted_project_names.project}" &&
        split("/projects/", lower(var.ba_hosted_agent.project_resource_id))[0] == split("/raipolicies/", lower(var.ba_hosted_agent.rai_policy_id))[0],
        false
      )
      error_message = "The endpoint and ARM ID must refer to the same Foundry project. The RAI policy must belong to its account."
    }
  }
}

resource "azurerm_role_assignment" "ba_hosted_agent_consumer" {
  count = var.ba_hosted_agent != null && contains(keys(var.app_images), "ba") ? 1 : 0

  scope                = var.ba_hosted_agent.project_resource_id
  role_definition_name = "Foundry Agent Consumer"
  principal_id         = azurerm_container_app.app["ba"].identity[0].principal_id
  principal_type       = "ServicePrincipal"
}

output "ba_hosted_agent_candidate_version" {
  description = "Latest version reported by Foundry for the managed agent. Check the version and image before promoting it through ba_runtime."
  value       = try(tostring(azapi_data_plane_resource.ba_hosted_agent[0].output.versions.latest.version), null)
}
