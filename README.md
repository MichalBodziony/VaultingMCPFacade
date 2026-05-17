# VaultingMCPFacade

A **facade MCP server** written in Python that sits in front of any other MCP server and replaces secret arguments with *vault references*.

Instead of passing raw credentials (passwords, API keys, tokens) to an MCP tool, callers supply a **secret ID** and a **secret path** that point to the credential inside a vault.  The facade resolves the references at call-time and forwards the real values to the underlying (subject) MCP server — keeping secrets out of logs, prompts, and conversation history.

---

## How it works

```
Caller  ──►  VaultingMCPFacade  ──►  Vault (IBM Cloud Secrets Manager, …)
                    │
                    └──►  Subject MCP Server  (the real tool)
```

### Argument transformation example

Subject MCP tool signature:

```
getData(host, port, db, table, user, password)
```

Facade-exposed tool signature:

```
getData(host, port, db, table,
        UserSecretId, UserSecretPath,
        PasswordSecretId, PasswordSecretPath)
```

At call-time the facade:
1. Reads `UserSecretId` + `UserSecretPath` → fetches `user` from the vault.
2. Reads `PasswordSecretId` + `PasswordSecretPath` → fetches `password` from the vault.
3. Calls `getData(host, port, db, table, user=<resolved>, password=<resolved>)` on the subject MCP server.
4. Returns the result to the caller.

---

## Requirements

- Python **3.11+**
- Access to an **IBM Cloud Secrets Manager** instance (or another supported vault provider)

---

## Installation

```bash
# Clone the repository
git clone https://github.com/your-org/VaultingMCPFacade.git
cd VaultingMCPFacade

# Create a virtual environment and install
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e .
```

---

## Configuration

Copy the example configuration and edit it:

```bash
cp config.example.yaml config.yaml
```

### Full configuration reference

```yaml
# Facade server identity
server_name: "vaulting-mcp-facade"
server_version: "0.1.0"

# Subject (facaded) MCP server – stdio transport
subject_mcp:
  transport: stdio
  command: python
  args: ["-m", "my_subject_mcp.server"]
  env: {}                        # optional extra env vars for the subject process

# Subject MCP server – SSE transport (alternative)
# subject_mcp:
#   transport: sse
#   url: "http://localhost:8080/sse"
#   headers:
#     Authorization: "Bearer <token>"

# Vault provider - IBM Cloud Secrets Manager
vault:
  provider_type: ibm_cloud_secrets_manager
  endpoint: "https://<instance-id>.<region>.secrets-manager.appdomain.cloud"
  api_key_env_var: IBM_CLOUD_API_KEY
  iam_token_url: "https://iam.cloud.ibm.com/identity/token"

# Vault provider - Doppler (alternative)
# vault:
#   provider_type: doppler
#   project: "my-project"
#   config: "dev"
#   service_token_env_var: DOPPLER_TOKEN
#   api_url: "https://api.doppler.com"

# Vault provider - HashiCorp Vault (alternative)
# vault:
#   provider_type: hashicorp_vault
#   address: "https://vault.example.com:8200"
#   token_env_var: VAULT_TOKEN
#   mount_path: "secret"
#   kv_version: "v2"
#   tls_verify: true

# Per-tool secret argument declarations
tool_secrets:
  - tool_name: getData
    secret_args:
      - original_arg: user
        description: "Database user credential"
      - original_arg: password
        description: "Database password credential"
```

### Environment variables

| Variable | Required | Description |
|---|---|---|
| `VAULTING_MCP_CONFIG` | No | Path to the YAML config file (default: `config.yaml`) |
| `IBM_CLOUD_API_KEY` | Yes* | IBM Cloud API key for Secrets Manager access |
| `DOPPLER_TOKEN` | Yes** | Doppler service token for secret access |
| `VAULT_TOKEN` | Yes*** | HashiCorp Vault authentication token |
| `VAULTING_MCP_LOG_LEVEL` | No | Log level: `DEBUG`, `INFO`, `WARNING` (default), `ERROR` |

\* Required when using the `ibm_cloud_secrets_manager` vault provider.  The variable name is configurable via `api_key_env_var` in the config.

\*\* Required when using the `doppler` vault provider.  The variable name is configurable via `service_token_env_var` in the config.

\*\*\* Required when using the `hashicorp_vault` vault provider.  The variable name is configurable via `token_env_var` in the config.

---

## Running the server

```bash
# Set required environment variables
export IBM_CLOUD_API_KEY="your-ibm-cloud-api-key"
export VAULTING_MCP_CONFIG="config.yaml"

# Run
source .venv/bin/activate
vaulting-mcp-facade
```

Or directly with Python:

```bash
python -m vaulting_mcp_facade.server
```

---

## MCP client configuration

Add the facade to your MCP client settings (e.g. `mcp_settings.json`):

```json
{
  "mcpServers": {
    "vaulting-mcp-facade": {
      "command": "/path/to/.venv/bin/vaulting-mcp-facade",
      "args": [],
      "env": {
        "VAULTING_MCP_CONFIG": "/path/to/config.yaml",
        "IBM_CLOUD_API_KEY": "your-ibm-cloud-api-key"
      },
      "disabled": false,
      "alwaysAllow": [],
      "disabledTools": []
    }
  }
}
```

---

## Vault Provider Secret Path Reference

### IBM Cloud Secrets Manager

The `secret_path` argument uses dot-notation to navigate the JSON response from
`GET /api/v2/secrets/{id}`.

| Secret type | Typical `secret_path` |
|---|---|
| `arbitrary` | `payload` |
| `username_password` (username) | `credentials.username` |
| `username_password` (password) | `credentials.password` |
| `iam_credentials` | `api_key` |
| `imported_cert` (private key) | `private_key` |

### Doppler

The `secret_path` argument navigates the JSON response from
`GET /v3/configs/config/secrets/{name}`.

| Field | Typical `secret_path` |
|---|---|
| Computed value (with fallbacks applied) | `computed` |
| Raw value (without fallbacks) | `raw` |
| Secret name | `name` |

**Example usage:**
- `secret_id`: `DATABASE_PASSWORD` (the secret name in Doppler)
- `secret_path`: `computed` (to get the computed value)

### HashiCorp Vault

The `secret_path` argument navigates the secret data returned from the KV secrets engine.

**For KV v2** (`GET /v1/{mount}/data/{path}`):
- Secret data is nested under `data.data`
- Supports versioning and metadata

**For KV v1** (`GET /v1/{mount}/{path}`):
- Secret data is directly under `data`
- No versioning support

| Secret structure | Typical `secret_path` |
|---|---|
| Simple key-value | `password`, `api_key`, `token` |
| Nested structure | `credentials.password`, `db.username` |

**Example usage:**
- `secret_id`: `database/prod` (path to the secret in Vault)
- `secret_path`: `password` (field name in the secret)

**Configuration notes:**
- `mount_path`: The mount point of your KV secrets engine (default: `"secret"`)
- `kv_version`: Use `"v2"` for KV v2 (recommended) or `"v1"` for KV v1
- `tls_verify`: Set to `false` for development/testing with self-signed certs
- `namespace`: Required for Vault Enterprise with namespaces

---
