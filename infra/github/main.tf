# GitHub Actions secrets read by .github/workflows/build-release.yml to sign
# and notarize the macOS build (see "Signing and notarizing the macOS build"
# in the README).

locals {
  certificate_secrets = {
    MACOS_CERTIFICATE_P12_BASE64 = filebase64(pathexpand(var.certificate_p12_path))
    MACOS_CERTIFICATE_PASSWORD   = var.certificate_p12_password
  }
  notary_secrets = var.notary_key_p8_path == null ? {} : {
    APPLE_API_KEY_P8    = file(pathexpand(var.notary_key_p8_path))
    APPLE_API_KEY_ID    = var.notary_key_id
    APPLE_API_ISSUER_ID = var.notary_issuer_id
  }
  macos_signing_secrets = merge(local.certificate_secrets, local.notary_secrets)
}

resource "github_actions_secret" "macos_signing" {
  # Iterate over the names only: for_each can't take a map of sensitive values.
  for_each = toset(nonsensitive(keys(local.macos_signing_secrets)))

  repository  = var.repository
  secret_name = each.key
  value       = local.macos_signing_secrets[each.key]
}
