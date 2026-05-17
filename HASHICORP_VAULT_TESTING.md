# Testing VaultingMCPFacade with HashiCorp Vault and OAuth 2.1

This guide walks you through setting up and testing the VaultingMCPFacade with HashiCorp Vault, Keycloak OAuth 2.1 authentication, and the MCP Weather server.

## Prerequisites

- Python 3.11+
- Node.js (for MCP Inspector)
- Windows PowerShell (or equivalent terminal on other platforms)

---

## 1. Setting up Keycloak

Follow the MCP security tutorial to set up Keycloak with OAuth 2.1:

**Tutorial:** https://modelcontextprotocol.io/docs/tutorials/security/authorization

**Important:** Complete all steps up to (but not including) the "MCP Server" section. You'll need:
- Keycloak running on `http://localhost:8080`
- A realm (typically `master`)
- A custom client created with:
  - Client ID (e.g., `mcp-server`)
  - Client authentication enabled
  - Service accounts enabled
  - A custom scope (e.g., `mcp:tools`)

**Save these values:**
- Client ID: `_________________`
- Client Secret: `_________________` (found in Client → Credentials tab)
- Scope name: `_________________` (e.g., `mcp:tools`)

Make sure the Keycloak is running for testing
---

## 2. Setting up HashiCorp Vault

### Installation

**Download HashiCorp Vault:**
- Visit: https://developer.hashicorp.com/vault/install
- Download the appropriate version for your OS

**Windows Setup:**
1. Extract the downloaded ZIP file
2. Add the Vault executable to your system's PATH:
   - Right-click "This PC" → Properties → Advanced system settings
   - Click "Environment Variables"
   - Under "System variables", find and edit "Path"
   - Add the directory containing `vault.exe`
   - Click OK to save

**Verify Installation:**
```powershell
vault --version
```

---

## 3. Setting up the MCP Weather Server

The MCP Weather server is included in this repository under `mcp_server_example/` for easy testing.

### Setup

```powershell
# Navigate to the example MCP server directory
cd path\to\VaultingMCPFacade\mcp_server_example

# The dependencies will be automatically installed when you run the server
# No manual installation needed if using uv
```

**Note:** The weather server uses `uv` for dependency management. When you run it for the first time, `uv` will automatically create a virtual environment and install all required dependencies.

---

## 4. Configuring VaultingMCPFacade

### Create Configuration File

1. Copy the example configuration:
   ```powershell
   cd path\to\VaultingMCPFacade
   copy config.example.yaml config.yaml
   ```

2. Edit `config.yaml` with your credentials:

```yaml
# Facade server identity
server_name: "vaulting-mcp-facade"
server_version: "0.1.0"

# Transport type
transport: http

# HTTP Server with OAuth 2.1
http_server:
  host: "localhost"
  port: 3000
  
  # Keycloak configuration
  auth_host: "localhost"
  auth_port: 8080
  auth_realm: "master"
  
  # OAuth client credentials (from Step 1)
  oauth_client_id: "mcp-server"              # Your client ID
  oauth_client_secret: "your-client-secret"  # Your client secret
  
  # Required scope (from Step 1)
  mcp_scope: "mcp:tools"                     # Your scope name

  # Transport type
  transport: "streamable-http"

# Subject MCP server configuration
subject_mcp:
  transport: sse
  url: "http://localhost:8001/sse"
  headers: {}

# HashiCorp Vault configuration
vault:
  provider_type: hashicorp_vault
  address: "http://127.0.0.1:8200"
  token_env_var: VAULT_TOKEN
  mount_path: "secret"
  kv_version: "v2"
  tls_verify: false

# Tool secret mappings
tool_secrets:
  - tool_name: get_forecast
    secret_args:
      - original_arg: latitude
        description: "Latitude from Vault"
      - original_arg: longitude
        description: "Longitude from Vault"
```

---

## 5. Running the Complete Setup

### Terminal 1: HashiCorp Vault Server

```powershell
# Start Vault in development mode
vault server -dev
```

**Important:** Save the output! You'll see:
```
Root Token: hvs.xxxxxxxxxxxxxxxxxxxx
```

**Copy and save this Root Token** - you'll need it in Terminal 4.

**Keep this terminal running.**

---

### Terminal 2: Create Vault Secrets

```powershell
# Set the Vault address
$env:VAULT_ADDR = "http://127.0.0.1:8200"

# Set the root token (from Terminal 1)
$env:VAULT_TOKEN = "hvs.xxxxxxxxxxxxxxxxxxxx"

# Create a secret with latitude and longitude
# Example: New York City coordinates
vault kv put secret/weather latitude=40.7128 longitude=-74.0060

# Verify the secret was created
vault kv get secret/weather
```

**Expected output:**
```
====== Data ======
Key         Value
---         -----
latitude    40.7128
longitude   -74.0060
```

**You can close this terminal after creating the secret.**

---

### Terminal 3: MCP Weather Server

```powershell
# Navigate to the example MCP server directory
cd path\to\VaultingMCPFacade\mcp_server_example

# Run the server
uv run server.py
```

**Expected output:**
```
Server running on http://localhost:8001
```

**Keep this terminal running.**

---

### Terminal 4: VaultingMCPFacade Server

```powershell
# Navigate to VaultingMCPFacade directory
cd path\to\VaultingMCPFacade

# Activate virtual environment
.\.venv\Scripts\Activate.ps1

# Set configuration path
$env:VAULTING_MCP_CONFIG = "path\to\VaultingMCPFacade\config.yaml"

# Set Vault token (from Terminal 1)
$env:VAULT_TOKEN = "hvs.xxxxxxxxxxxxxxxxxxxx"

# Optional: Enable debug logging
$env:VAULTING_MCP_LOG_LEVEL = "INFO"

# Run the facade server
python -m vaulting_mcp_facade.server
```

**Expected output:**
```
INFO:     Started server process [xxxxx]
INFO:     Waiting for application startup.
INFO:     Application startup complete.
INFO:     Uvicorn running on http://localhost:3000 (Press CTRL+C to quit)
```

**Keep this terminal running.**

---

## 6. Testing with MCP Inspector

### Launch MCP Inspector

```powershell
# In a new terminal (Terminal 5)
npx @modelcontextprotocol/inspector http://localhost:3000
```

This will open a web browser with the MCP Inspector interface.

---

### Configure Inspector

1. **Set Transport Type:**
   - Select "Streamable HTTP" from the transport dropdown

2. **Set URL:**
   - Enter: `http://localhost:3000`

3. **Connect:**
   - Click "Connect"
   - You'll be redirected to Keycloak login page

4. **Authenticate:**
   - Enter your Keycloak credentials
   - Grant access to the `mcp:tools` scope when prompted
   - You'll be redirected back to the Inspector

---

### Test the Tools

1. **Navigate to Tools Section:**
   - Click on the "Tools" tab in the Inspector

2. **Verify Tools are Listed:**
   - You should see `get_forecast` and `get_alerts` tools
   - Notice the transformed parameters:
     - `LatitudeSecretId`
     - `LatitudeSecretPath`
     - `LongitudeSecretId`
     - `LongitudeSecretPath`

3. **Call the get_forecast Tool:**
   - Click on `get_forecast`
   - Fill in the parameters:
     ```
     LatitudeSecretId: weather
     LatitudeSecretPath: latitude
     LongitudeSecretId: weather
     LongitudeSecretPath: longitude
     ```
   - Click "Run Tool"

4. **Expected Result:**
   - You should receive a 5-day weather forecast
   - The forecast will be for the coordinates stored in Vault (New York City in our example)
   - Example output:
     ```
     Today:
     Temperature: 77°F
     Wind: 13 to 21 mph SW
     Forecast: Mostly sunny, with a high near 77...
     
     Tonight:
     Temperature: 63°F
     ...
     ```

---

## Troubleshooting

### Common Issues

#### 1. "Failed to retrieve secret: HTTP 404"

**Problem:** Vault secret not found.

**Solutions:**
- Verify the secret exists: `vault kv get secret/weather`
- Check the secret path in your tool call matches the Vault path
- Ensure `VAULT_TOKEN` environment variable is set correctly

#### 2. "Unauthorized" or "Invalid token"

**Problem:** OAuth authentication failed.

**Solutions:**
- Verify client ID and secret in `config.yaml`
- Check that the scope name matches in both Keycloak and config
- Ensure Keycloak is running on `http://localhost:8080`
- Try regenerating the client secret in Keycloak

#### 3. "Connection refused" to MCP Weather Server

**Problem:** Weather server not running or wrong port.

**Solutions:**
- Verify the weather server is running in Terminal 3
- Check the URL in `config.yaml` matches the server's address
- Default should be: `http://localhost:8001/sse`

#### 4. Vault token expired

**Problem:** Dev mode tokens expire after a period.

**Solution:**
- Restart the Vault server (Terminal 1)
- Get the new root token
- Update `$env:VAULT_TOKEN` in Terminal 4
- Restart the facade server

---

## Security Notes

**This setup is for DEVELOPMENT/TESTING only!**

**Do NOT use in production:**
- Vault dev mode stores data in memory (lost on restart)
- Root tokens have unlimited access
- TLS verification is disabled
- Keycloak is using default credentials

**For production:**
- Use Vault in production mode with proper storage backend
- Enable TLS/SSL for all services
- Use proper authentication methods (not root tokens)
- Implement proper secret rotation
- Use dedicated service accounts with minimal permissions
- Enable audit logging

---