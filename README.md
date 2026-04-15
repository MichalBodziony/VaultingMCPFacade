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

# Vault provider
vault:
  provider_type: ibm_cloud_secrets_manager
  endpoint: "https://<instance-id>.<region>.secrets-manager.appdomain.cloud"
  api_key_env_var: IBM_CLOUD_API_KEY   # env var that holds the IBM Cloud API key
  iam_token_url: "https://iam.cloud.ibm.com/identity/token"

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
| `VAULTING_MCP_LOG_LEVEL` | No | Log level: `DEBUG`, `INFO`, `WARNING` (default), `ERROR` |

\* Required when using the `ibm_cloud_secrets_manager` vault provider.  The variable name is configurable via `api_key_env_var` in the config.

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

## IBM Cloud Secrets Manager – secret path reference

The `secret_path` argument uses dot-notation to navigate the JSON response from
`GET /api/v2/secrets/{id}`.

| Secret type | Typical `secret_path` |
|---|---|
| `arbitrary` | `payload` |
| `username_password` (username) | `credentials.username` |
| `username_password` (password) | `credentials.password` |
| `iam_credentials` | `api_key` |
| `imported_cert` (private key) | `private_key` |

---

## Adding a new vault provider

1. Create a new module under [`src/vaulting_mcp_facade/vault/`](src/vaulting_mcp_facade/vault/) (e.g. `hashicorp.py`).
2. Implement the [`VaultProvider`](src/vaulting_mcp_facade/vault/base.py) abstract base class:
   ```python
   class HashiCorpVaultProvider(VaultProvider):
       async def get_secret(self, secret_id: str, secret_path: str) -> SecretValue: ...
       async def close(self) -> None: ...
   ```
3. Add a new config model (subclass of `pydantic.BaseModel`) in [`src/vaulting_mcp_facade/config.py`](src/vaulting_mcp_facade/config.py).
4. Register the new provider in [`src/vaulting_mcp_facade/vault/factory.py`](src/vaulting_mcp_facade/vault/factory.py).

---

## Project structure

```
VaultingMCPFacade/
├── config.example.yaml          # Example configuration
├── pyproject.toml               # Package metadata & dependencies
└── src/
    └── vaulting_mcp_facade/
        ├── __init__.py
        ├── config.py            # Pydantic configuration schema + YAML loader
        ├── facade.py            # Core facade logic (schema transform + arg resolution)
        ├── server.py            # MCP server entry point
        ├── subject_client.py    # Async client for the subject MCP server
        └── vault/
            ├── __init__.py
            ├── base.py          # VaultProvider ABC + SecretValue + VaultProviderError
            ├── factory.py       # Provider factory function
            └── ibm_cloud.py     # IBM Cloud Secrets Manager implementation
```

---

## License

MIT
