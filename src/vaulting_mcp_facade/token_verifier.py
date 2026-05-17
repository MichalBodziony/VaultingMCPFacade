"""Token verifier implementation using OAuth 2.1 Token Introspection (RFC 7662)."""

import logging
from typing import Any

from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.shared.auth_utils import check_resource_allowed, resource_url_from_server_url

logger = logging.getLogger(__name__)


class IntrospectionTokenVerifier(TokenVerifier):
    """Token verifier that uses OAuth 2.1 Token Introspection (RFC 7662).
    
    This verifier validates access tokens by calling the authorization server's
    introspection endpoint and checking that the token is active and issued for
    this resource server.
    """

    def __init__(
        self,
        introspection_endpoint: str,
        server_url: str,
        client_id: str,
        client_secret: str,
    ):
        """Initialize the token verifier.
        
        Parameters
        ----------
        introspection_endpoint:
            URL of the OAuth 2.1 token introspection endpoint
        server_url:
            Base URL of this resource server (used for audience validation)
        client_id:
            OAuth client ID for authenticating to the introspection endpoint
        client_secret:
            OAuth client secret for authenticating to the introspection endpoint
        """
        self.introspection_endpoint = introspection_endpoint
        self.server_url = server_url
        self.client_id = client_id
        self.client_secret = client_secret
        self.resource_url = resource_url_from_server_url(server_url)

    async def verify_token(self, token: str) -> AccessToken | None:
        """Verify token via introspection endpoint.
        
        Parameters
        ----------
        token:
            The access token to verify
            
        Returns
        -------
        AccessToken | None:
            AccessToken object if valid, None if invalid or verification fails
        """
        import httpx

        # Security: only allow HTTPS or localhost HTTP
        if not self.introspection_endpoint.startswith(("https://", "http://localhost", "http://127.0.0.1")):
            logger.warning("Introspection endpoint must use HTTPS or localhost: %s", self.introspection_endpoint)
            return None

        timeout = httpx.Timeout(10.0, connect=5.0)
        limits = httpx.Limits(max_connections=10, max_keepalive_connections=5)

        async with httpx.AsyncClient(
            timeout=timeout,
            limits=limits,
            verify=True,
        ) as client:
            try:
                # RFC 7662: Token introspection request
                form_data = {
                    "token": token,
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                }
                headers = {"Content-Type": "application/x-www-form-urlencoded"}

                response = await client.post(
                    self.introspection_endpoint,
                    data=form_data,
                    headers=headers,
                )

                if response.status_code != 200:
                    logger.warning("Introspection endpoint returned status %d", response.status_code)
                    return None

                data = response.json()
                
                # RFC 7662: Check if token is active
                if not data.get("active", False):
                    logger.debug("Token is not active")
                    return None

                # Validate that token was issued for this resource server
                if not self._validate_resource(data):
                    logger.warning("Token audience validation failed")
                    return None

                logger.debug("Token verified successfully for client: %s", data.get("client_id", "unknown"))
                
                # Handle audience (aud) - can be string or list per JWT spec (RFC 7519)
                aud = data.get("aud")
                if isinstance(aud, list):
                    # Use the first matching audience or the resource URL
                    resource = next(
                        (a for a in aud if self._is_valid_resource(a)),
                        self.resource_url
                    )
                elif isinstance(aud, str):
                    resource = aud
                else:
                    resource = self.resource_url
                
                return AccessToken(
                    token=token,
                    client_id=data.get("client_id", "unknown"),
                    scopes=data.get("scope", "").split() if data.get("scope") else [],
                    expires_at=data.get("exp"),
                    resource=resource,
                )

            except Exception as e:
                logger.error("Token verification failed: %s", e)
                return None

    def _validate_resource(self, token_data: dict[str, Any]) -> bool:
        """Validate token was issued for this resource server.

        Rules:
        - Reject if 'aud' (audience) is missing.
        - Accept if any audience entry matches the derived resource URL.
        - Supports string or list forms per JWT spec (RFC 7519).
        
        Parameters
        ----------
        token_data:
            The introspection response data
            
        Returns
        -------
        bool:
            True if the token is valid for this resource server
        """
        if not self.server_url or not self.resource_url:
            logger.warning("Server URL or resource URL not configured")
            return False

        aud: list[str] | str | None = token_data.get("aud")
        if isinstance(aud, list):
            return any(self._is_valid_resource(a) for a in aud)
        if isinstance(aud, str):
            return self._is_valid_resource(aud)
        
        logger.warning("Token missing 'aud' claim")
        return False

    def _is_valid_resource(self, resource: str) -> bool:
        """Check if the given resource matches our server.
        
        Parameters
        ----------
        resource:
            The resource identifier from the token
            
        Returns
        -------
        bool:
            True if the resource matches this server
        """
        return check_resource_allowed(self.resource_url, resource)
