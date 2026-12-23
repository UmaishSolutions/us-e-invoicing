# Security

## Report a problem

Please do not open a public issue. Use [Report a vulnerability](https://github.com/UmaishSolutions/us-e-invoicing/security/advisories/new) on GitHub, which only the maintainers can read. Describe:

- what somebody could do, and which role or access they need for it
- the steps to repeat it on a test site
- the versions of this app, ERPNext and Frappe

Leave out real tokens, certificates and customer data.

## Supported versions

Only the newest release gets security fixes. It runs on Frappe and ERPNext 16 and newer.

## What is worth protecting

| What | Where | Who gets it |
| --- | --- | --- |
| Tokens for FBR | Password fields on the Company, encrypted | Nobody. The server uses them. |
| Password of the signing certificate | Password field on the Company, encrypted | Nobody. The server uses it. |
| Signing certificate with its private key | Private file on the Company | Who may change the Company |
| Requests to FBR and its answers | `FBR Logs`, encrypted | Who may read `FBR Logs` |

If a token or the certificate gets into the wrong hands, renew it: a token in FBR's IRIS portal, the certificate where it was issued. Then enter the new one on the Company.
