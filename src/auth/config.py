import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    clientes_table: str
    jwt_private_key_pem: str
    admin_client_id: str
    admin_client_secret_sha256: str
    jwt_issuer: str
    jwt_audience: str
    jwt_ttl_seconds: int

    @classmethod
    def from_env(cls):
        env = os.environ.get
        return cls(
            clientes_table=env("CLIENTES_TABLE", ""),
            jwt_private_key_pem=env("JWT_PRIVATE_KEY_PEM", ""),
            admin_client_id=env("ADMIN_CLIENT_ID", ""),
            admin_client_secret_sha256=env("ADMIN_CLIENT_SECRET_SHA256", ""),
            jwt_issuer=env("JWT_ISSUER", "g52-lambda-auth"),
            jwt_audience=env("JWT_AUDIENCE", "tech-challenge-api"),
            jwt_ttl_seconds=int(env("JWT_TTL_SECONDS", "3600")),
        )
