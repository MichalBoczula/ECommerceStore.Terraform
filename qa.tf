variable "qa_api_key" {
  description = "Shared server-side key for the managed QA API."
  type        = string
  sensitive   = true
  default     = null

  validation {
    condition     = var.qa_api_key == null ? true : length(trimspace(var.qa_api_key)) > 0
    error_message = "Supply a nonblank QA API key or leave the input unset."
  }
}

variable "qa_mongodb_uri" {
  description = "Optional QA MongoDB connection URI. Defaults to the shared DEV DocumentDB cluster."
  type        = string
  sensitive   = true
  default     = null

  validation {
    condition     = var.qa_mongodb_uri == null ? true : can(regex("^mongodb(\\+srv)?://[^[:space:]]+$", var.qa_mongodb_uri))
    error_message = "Supply a MongoDB connection URI for QA."
  }
}

variable "qa_e2e_github_token" {
  description = "GitHub token for QA to publish reviewed changes to the Storefront E2E repository."
  type        = string
  sensitive   = true
  default     = null

  validation {
    condition     = var.qa_e2e_github_token == null ? true : length(trimspace(var.qa_e2e_github_token)) > 0
    error_message = "Supply a nonblank GitHub token for QA or leave the input unset."
  }
}

variable "qa_runtime" {
  description = "Pin a tested Foundry version for QA. Set planning_v2_agent_version to the same version only after v2 smoke tests."
  type = object({
    foundry_project_endpoint  = string
    foundry_agent_name        = optional(string, "ecommerce-quality-assurance-hosted")
    foundry_agent_version     = string
    planning_v2_agent_version = optional(string)
  })
  default = null

  validation {
    condition = var.qa_runtime == null ? true : try(
      contains(keys(var.app_images), "qa") &&
      var.qa_runtime.foundry_agent_name == local.qa_hosted_agent_name &&
      trimsuffix(var.qa_runtime.foundry_project_endpoint, "/") == local.qa_hosted_project_endpoint &&
      can(regex("^[1-9][0-9]*$", var.qa_runtime.foundry_agent_version)),
      false
    )
    error_message = "Use app_images.qa, the managed QA Hosted Agent project and name, and a tested positive version."
  }

  validation {
    condition = var.qa_runtime == null ? true : (
      var.qa_runtime.planning_v2_agent_version == null ||
      var.qa_runtime.planning_v2_agent_version == var.qa_runtime.foundry_agent_version
    )
    error_message = "Omit planning_v2_agent_version to disable v2 generation or set it to the tested foundry_agent_version."
  }
}

locals {
  qa_foundry_env = var.qa_runtime == null ? {} : merge({
    QA_FOUNDRY_PROJECT_ENDPOINT = trimsuffix(var.qa_runtime.foundry_project_endpoint, "/")
    QA_FOUNDRY_AGENT_NAME       = var.qa_runtime.foundry_agent_name
    QA_FOUNDRY_AGENT_VERSION    = var.qa_runtime.foundry_agent_version
    }, var.qa_runtime.planning_v2_agent_version == null ? {} : {
    QA_PLANNING_V2_AGENT_VERSION = var.qa_runtime.planning_v2_agent_version
  })
}
