# Security Policy

## Supported versions

Security fixes are made against the latest version on the default branch.
Please update to the latest release before reporting an issue.

## Reporting a vulnerability

Do not open a public issue for a suspected vulnerability. Contact the
maintainer privately through the security contact configured on the GitHub
repository and include a description, affected files or versions, reproduction
steps, and potential impact.

Never send API keys, private source code, or customer data in a report.

## Credential and data handling

- Keep Bedrock credentials in `.env`; never commit them.
- Rotate a credential immediately if it is exposed.
- Review indexed files before sending questions to Bedrock.
- Treat generated answers as untrusted output and verify important results.
- Use IAM, Bedrock quotas, and AWS budgets to limit account exposure.
