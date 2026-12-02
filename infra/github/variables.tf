# Values are set in terraform.tfvars (gitignored; copy terraform.tfvars.example).

variable "github_owner" {
  description = "GitHub user or organization that owns the repository."
  type        = string
  default     = "JanithDisanayake"
}

variable "repository" {
  description = "Repository whose GitHub Actions builds sign the macOS app."
  type        = string
  default     = "local_rag"
}

# --- Developer ID Application certificate (personal team 9MY84A3975) ---

variable "certificate_p12_path" {
  description = "Path to the Developer ID Application certificate and private key exported from Keychain Access as .p12."
  type        = string

  validation {
    condition     = fileexists(pathexpand(var.certificate_p12_path))
    error_message = "certificate_p12_path must point to the exported .p12 file."
  }
}

variable "certificate_p12_password" {
  description = "Password given to the .p12 export."
  type        = string
  sensitive   = true
}

# --- App Store Connect API key used by notarytool (optional) ---
# Leave these unset to manage only the certificate: CI then signs builds but
# can't notarize them, and tagged releases fail until the key is added.

variable "notary_key_p8_path" {
  description = "Path to the App Store Connect API key file (AuthKey_XXXXXXXXXX.p8)."
  type        = string
  default     = null

  validation {
    condition     = var.notary_key_p8_path == null || fileexists(pathexpand(coalesce(var.notary_key_p8_path, "/nonexistent")))
    error_message = "notary_key_p8_path must point to the downloaded .p8 file."
  }
}

variable "notary_key_id" {
  description = "Key ID of the App Store Connect API key."
  type        = string
  default     = null
}

variable "notary_issuer_id" {
  description = "Issuer ID shown above the App Store Connect API keys list."
  type        = string
  default     = null

  validation {
    condition = (
      (var.notary_key_p8_path == null) == (var.notary_key_id == null)
      && (var.notary_key_id == null) == (var.notary_issuer_id == null)
    )
    error_message = "Set all three notary_* values, or none of them."
  }
}
