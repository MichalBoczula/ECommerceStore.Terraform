variable "ba_agent_runtime" {
  description = "Foundry inference project and model for the internal BA Agent Container App."
  type = object({
    project_resource_id   = string
    model_deployment_name = optional(string, "gpt-6-luna")
  })
  default = null

  validation {
    condition = var.ba_agent_runtime == null ? true : (
      can(regex(
        "(?i)^/subscriptions/[0-9a-f-]{36}/resourcegroups/[^/]+/providers/Microsoft\\.CognitiveServices/accounts/[a-z0-9-]+/projects/[a-z0-9_-]+$",
        var.ba_agent_runtime.project_resource_id,
      )) &&
      length(trimspace(var.ba_agent_runtime.model_deployment_name)) > 0
    )
    error_message = "Provide the Azure Resource Manager ID of the Foundry project and a nonblank model deployment name."
  }
}

locals {
  ba_container_agent_version = try(split("@sha256:", var.app_images.ba_agent)[1], "")
  ba_agent_project_parts     = var.ba_agent_runtime == null ? [] : split("/", var.ba_agent_runtime.project_resource_id)
  ba_container_agent_env = var.ba_agent_runtime == null ? {} : {
    FOUNDRY_PROJECT_ENDPOINT = try("https://${local.ba_agent_project_parts[8]}.services.ai.azure.com/api/projects/${local.ba_agent_project_parts[10]}", "")
    MODEL_DEPLOYMENT_NAME    = var.ba_agent_runtime.model_deployment_name
    FOUNDRY_AGENT_NAME       = local.app_names.ba_agent
    FOUNDRY_AGENT_VERSION    = local.ba_container_agent_version
  }
}

resource "azurerm_role_assignment" "ba_agent_responses" {
  count = var.ba_agent_runtime != null && contains(keys(var.app_images), "ba_agent") ? 1 : 0

  scope = var.ba_agent_runtime.project_resource_id
  # Foundry Project Runtime User permits Responses API operations at project scope.
  role_definition_id = "/subscriptions/${local.ba_agent_project_parts[2]}/providers/Microsoft.Authorization/roleDefinitions/142bfaed-a13f-4c2d-bed2-6db62c4a1009"
  principal_id       = azurerm_container_app.app["ba_agent"].identity[0].principal_id
  principal_type     = "ServicePrincipal"
}
