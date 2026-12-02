output "secret_names" {
  description = "GitHub Actions secrets managed here."
  value       = sort(keys(github_actions_secret.macos_signing))
}
