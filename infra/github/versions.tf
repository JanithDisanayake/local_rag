terraform {
  required_version = ">= 1.5.0"

  required_providers {
    github = {
      source  = "integrations/github"
      version = "~> 6.6"
    }
  }

  # Local state on purpose: the GitHub provider keeps secret values in state
  # (it has no write-only attribute), so the state file must never be
  # committed or shared. It is gitignored; back it up like a password.
}

# Authenticates with GITHUB_TOKEN, e.g. `export GITHUB_TOKEN=$(gh auth token)`.
provider "github" {
  owner = var.github_owner
}
